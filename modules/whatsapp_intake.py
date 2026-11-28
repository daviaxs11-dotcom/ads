"""Entrada de produtos pelo chat pessoal do WhatsApp via webhook WAHA."""
import json
import hmac
import logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import re
import threading
from datetime import datetime
from contextlib import closing
from urllib.parse import urlparse

import requests

from modules.db import (
    BASE, conn, execute, init_db, product, save_platform_drafts,
    save_product, secret, setting, approve_publication,
    reject_publication, publication_for_approval,
)
from modules.images import IMG_DIR, join_images, split_images
from modules.mercadolivre import fetch_product
from modules import whatsapp_batch as batch

logger = logging.getLogger('fashion_ads_whatsapp_intake')

FIELD_LABELS = {
    'title': 'título/nome do produto',
    'price': 'preço (ex.: R$ 89,90)',
    'description': 'descrição do produto',
    'color': 'cor (opcional)',
    'sizes': 'tamanhos, modelos ou variações (opcional)',
    'images': 'foto do produto (envie uma imagem como anexo)',
}


def _env_file_value(name):
    p = BASE / '.env.waha'
    if not p.is_file():
        return ''
    for line in p.read_text('utf-8', errors='ignore').splitlines():
        line = line.strip()
        if line and not line.startswith('#') and '=' in line:
            k, v = line.split('=', 1)
            if k.strip() == name:
                return v.strip().strip('"').strip("'")
    return ''


def webhook_token():
    return secret('WAHA_WEBHOOK_TOKEN') or os.environ.get('WAHA_WEBHOOK_TOKEN') or _env_file_value('WAHA_WEBHOOK_TOKEN')


def owner_number():
    return (secret('WAHA_OWNER_NUMBER') or setting('waha_owner_number') or '').strip()


def _digits(value):
    return re.sub(r'\D', '', str(value or '').split('@')[0])


def _same_owner(jid, owner):
    a, b = _digits(jid), _digits(owner)
    return bool(a and b and (a == b or a.endswith(b) or b.endswith(a)))


_OWN_LID = {'value': '', 'owner': '', 'at': 0.0}


def _own_lid(owner):
    import time
    now = time.time()
    if _OWN_LID['owner'] == owner and _OWN_LID['value'] and now - _OWN_LID['at'] < 3600:
        return _OWN_LID['value']
    try:
        base = (secret('WAHA_BASE_URL') or setting('waha_base_url', 'http://127.0.0.1:3000')).rstrip('/')
        session = setting('waha_session', 'default') or 'default'
        r = requests.get(f'{base}/api/sessions/{session}', headers=_waha_headers(), timeout=10)
        r.raise_for_status()
        me = r.json().get('me') or {}
        if not _same_owner(me.get('id'), owner):
            return ''
        lid = _digits(me.get('lid'))
    except Exception:
        return ''
    _OWN_LID.update(value=lid, owner=owner, at=now)
    return lid


def _is_owner_jid(jid, owner):
    jid = str(jid or '')
    if jid.endswith('@lid'):
        lid = _own_lid(owner)
        return bool(lid) and _digits(jid) == lid
    return _same_owner(jid, owner)


def _batch_mode():
    """Modo lote ligado por padrão. Desligue em Configurações para voltar ao fluxo link a link."""
    return setting('waha_batch_mode', '1') != '0'


def _waha_headers():
    key = secret('WAHA_API_KEY') or setting('waha_api_key') or _env_file_value('WAHA_API_KEY')
    h = {}
    if key:
        h['X-Api-Key'] = key
    return h


def _send(chat_id, text):
    base = (secret('WAHA_BASE_URL') or setting('waha_base_url', 'http://127.0.0.1:3000')).rstrip('/')
    session = setting('waha_session', 'default') or 'default'
    r = requests.post(base + '/api/sendText', headers={**_waha_headers(), 'Content-Type': 'application/json'},
                      json={'session': session, 'chatId': chat_id, 'text': text}, timeout=30)
    if not r.ok:
        raise RuntimeError(f'WAHA sendText HTTP {r.status_code}: {r.text[:250]}')


def _get_pending(chat_id):
    with closing(conn()) as c:
        row = c.execute('SELECT * FROM whatsapp_intake WHERE chat_id=?', (chat_id,)).fetchone()
    return dict(row) if row else None


def _save_pending(chat_id, data, missing, image_paths=None):
    now = datetime.now().isoformat(timespec='seconds')
    images = list(image_paths or [])
    with closing(conn()) as c, c:
        c.execute('''INSERT INTO whatsapp_intake(chat_id,data_json,missing_json,image_paths,updated_at)
                     VALUES(?,?,?,?,?) ON CONFLICT(chat_id) DO UPDATE SET
                     data_json=excluded.data_json,missing_json=excluded.missing_json,
                     image_paths=excluded.image_paths,updated_at=excluded.updated_at''',
                  (chat_id, json.dumps(data, ensure_ascii=False), json.dumps(missing, ensure_ascii=False),
                   join_images(images), now))


def _clear_pending(chat_id):
    with closing(conn()) as c, c:
        c.execute('DELETE FROM whatsapp_intake WHERE chat_id=?', (chat_id,))


def _claim_event(event_id):
    if not event_id:
        return True
    try:
        execute('INSERT INTO whatsapp_events(event_id,created_at) VALUES(?,?)',
                (event_id, datetime.now().isoformat(timespec='seconds')))
        return True
    except Exception:
        return False


def _download_incoming_image(payload):
    media = payload.get('media') or {}
    url = media.get('url')
    if not url:
        raise RuntimeError('O WAHA recebeu a imagem, mas não forneceu uma URL de mídia para baixar.')
    base = (secret('WAHA_BASE_URL') or setting('waha_base_url', 'http://127.0.0.1:3000')).rstrip('/')
    parsed = urlparse(url)
    # Evita buscar URLs externas arbitrárias: mídia deve vir do host WAHA configurado.
    if parsed.hostname not in ('localhost', '127.0.0.1', 'waha', 'host.docker.internal'):
        raise RuntimeError('A URL da imagem recebida não pertence ao servidor WAHA configurado.')
    target = url if parsed.scheme else base + '/' + url.lstrip('/')
    r = requests.get(target, headers=_waha_headers(), timeout=45)
    r.raise_for_status()
    mime = r.headers.get('Content-Type', media.get('mimetype', 'image/jpeg')).split(';')[0].lower()
    ext = {'image/jpeg': '.jpg', 'image/png': '.png', 'image/webp': '.webp'}.get(mime)
    if not ext:
        raise RuntimeError('Envie uma foto JPG, PNG ou WEBP.')
    if len(r.content) > 12 * 1024 * 1024:
        raise RuntimeError('A foto excede o limite de 12 MB.')
    IMG_DIR.mkdir(parents=True, exist_ok=True)
    path = IMG_DIR / (datetime.now().strftime('%Y%m%d%H%M%S') + '_' + os.urandom(4).hex() + ext)
    path.write_bytes(r.content)
    return str(path)


def _missing(data):
    missing = [k for k in ('title', 'price', 'description') if not str(data.get(k) or '').strip()]
    if not data.get('images'):
        missing.append('images')
    return missing


def _ask_next(chat_id, data, missing, image_paths):
    if not missing:
        _finish_product(chat_id, data, image_paths)
        return
    key = missing[0]
    label = FIELD_LABELS[key]
    _save_pending(chat_id, data, missing, image_paths)
    if key == 'images':
        message = ('Não encontrei uma foto válida do produto. Envie agora uma foto JPG, PNG ou WEBP como anexo. '
                   'Depois disso vou montar o cadastro e devolver o resumo do anúncio.')
    else:
        message = f'Para completar o cadastro, não encontrei o campo *{label}*.\n\nResponda somente com essa informação.\n\nFaltam: ' + ', '.join(FIELD_LABELS[x] for x in missing)
    _send(chat_id, message)



def _finish_product(chat_id, data, image_paths):
    data['images'] = join_images(image_paths)
    pid = save_product({
        'title': data.get('title') or 'Produto importado pelo WhatsApp',
        'ml_url': data.get('ml_url', ''), 'price': data.get('price', ''),
        'description': data.get('description', ''), 'category': data.get('category', 'Outros'),
        'sizes': data.get('sizes', ''), 'color': data.get('color', ''), 'images': data['images'],
    })

    data['_campaign'] = {
        'step': 'when',
        'product_id': pid,
        'scheduled_at': None,
        'channels': [],
    }
    _save_pending(chat_id, data, [], image_paths)

    summary = (
        '✅ *Cadastro concluído!*\n\n'
        f'*Produto:* {data.get("title", "Produto")}\n'
        f'*Preço:* {data.get("price") or "Não informado"}\n'
        f'*Categoria:* {data.get("category") or "Não informada"}\n'
        + (f'*Cor:* {data["color"]}\n' if data.get('color') else '')
        + (f'*Tamanhos/variações:* {data["sizes"]}\n' if data.get('sizes') else '')
        + (
        f'*Descrição:* {(data.get("description") or "")[:450]}\n'
        f'*Fotos:* {len(image_paths)}\n'
        f'*Link:* {data.get("ml_url", "")}\n\n'
        f'Produto salvo com ID #{pid}.\n\n'
        '*Quando deseja preparar esta campanha?*\n'
        '1 - Enviar as prévias para aprovação agora\n'
        '2 - Agendar para uma data e horário\n\n'
        'Responda 1 ou 2. Nenhuma publicação será feita sem sua aprovação.'
        )
    )
    _send(chat_id, summary)


def _handle_campaign_reply(chat_id, data, body, image_paths):
    campaign = data.get('_campaign') or {}
    step = campaign.get('step')
    answer = body.strip()

    if step == 'when':
        choice = answer.lower()
        if choice in ('1', 'agora', 'publicar agora', 'hoje'):
            campaign['scheduled_at'] = None
            campaign['step'] = 'channels'
            _save_pending(chat_id, data, [], image_paths)
            _send(chat_id, '📣 *Onde deseja publicar?*\n\n1 - Facebook\n2 - Instagram\n3 - TikTok\n4 - WhatsApp (oferta por mensagem, não Status)\n5 - YouTube\n\nEnvie os números separados por vírgula. Exemplo: 1, 2, 4')
            return
        elif choice in ('2', 'agendar', 'agendado'):
            campaign['step'] = 'date_time'
            _save_pending(chat_id, data, [], image_paths)
            _send(chat_id, '📅 Envie a data e o horário desejados neste formato:\n*DD/MM/AAAA HH:MM*\nExemplo: 25/11/2026 14:30')
            return
        else:
            _send(chat_id, 'Responda *1* para preparar agora ou *2* para agendar.')
            return

    elif step == 'date_time':
        try:
            scheduled = datetime.strptime(answer, '%d/%m/%Y %H:%M')
        except ValueError:
            _send(chat_id, 'Formato inválido. Envie a data e o horário como *DD/MM/AAAA HH:MM*.\nExemplo: 25/11/2026 14:30')
            return
        if scheduled <= datetime.now():
            _send(chat_id, 'Esse horário já passou. Envie uma data e um horário futuros.')
            return
        campaign['scheduled_at'] = scheduled.isoformat(timespec='minutes')
        campaign['step'] = 'channels'
        _save_pending(chat_id, data, [], image_paths)
        _send(chat_id, '📣 *Onde deseja publicar?*\n\n1 - Facebook\n2 - Instagram\n3 - TikTok\n4 - WhatsApp (oferta por mensagem, não Status)\n5 - YouTube\n\nEnvie os números separados por vírgula. Exemplo: 1, 2, 4')
        return

    elif step == 'channels':
        available = {
            '1': 'Facebook',
            '2': 'Instagram',
            '3': 'TikTok',
            '4': 'stores',
            '5': 'YouTube',
            'facebook': 'Facebook',
            'instagram': 'Instagram',
            'tiktok': 'TikTok',
            'whatsapp': 'stores',
            'stores': 'stores',
            'youtube': 'YouTube',
        }
        choices = [x.strip().lower() for x in re.split(r'[,;\n]+', answer) if x.strip()]
        selected = []
        invalid = []
        for choice in choices:
            channel = available.get(choice)
            if channel and channel not in selected:
                selected.append(channel)
            elif not channel:
                invalid.append(choice)
        if invalid or not selected:
            _send(chat_id, 'Não reconheci a seleção. Responda com os números dos canais separados por vírgula:\n\n1 - Facebook\n2 - Instagram\n3 - TikTok\n4 - WhatsApp (oferta por mensagem, não Status)\n5 - YouTube\n\nExemplo: 1, 2, 4')
            return
        campaign['channels'] = selected
        campaign['step'] = 'confirm'
        date_label = campaign.get('scheduled_at')
        date_label = datetime.fromisoformat(date_label).strftime('%d/%m/%Y às %H:%M') if date_label else 'Agora (envio das prévias para aprovação)'
        names = {'stores': 'WhatsApp (oferta por mensagem)'}
        channel_labels = ', '.join(names.get(c, c) for c in selected)
        _save_pending(chat_id, data, [], image_paths)
        _send(
            chat_id,
            '📝 *Confirme sua campanha*\n\n'
            f'*Produto:* {data.get("title", "Produto")}\n'
            f'*Quando:* {date_label}\n'
            f'*Canais:* {channel_labels}\n\n'
            'Responda *SIM* para gerar os anúncios e enviar cada um para sua aprovação.\n'
            'Responda *NÃO* para escolher os canais novamente.'
        )
        return

    elif step == 'confirm':
        choice = answer.lower()
        if choice in ('não', 'nao', 'não quero', 'nao quero'):
            campaign['step'] = 'channels'
            _save_pending(chat_id, data, [], image_paths)
            _send(chat_id, 'Escolha os canais separados por vírgula:\n\n1 - Facebook\n2 - Instagram\n3 - TikTok\n4 - WhatsApp (oferta por mensagem)\n5 - YouTube\n\nExemplo: 1, 2, 4')
            return
        if choice not in ('sim', 's', 'confirmar', 'confirmo'):
            _send(chat_id, 'Responda *SIM* para confirmar ou *NÃO* para escolher os canais novamente.')
            return

        try:
            from modules.copywriter import generate_platform_captions
            from modules.approval import send_for_approval

            pid = int(campaign['product_id'])
            all_captions = generate_platform_captions(product(pid))
            selected_captions = {
                channel: all_captions[channel]
                for channel in campaign['channels']
            }
            pub_ids = save_platform_drafts(pid, selected_captions)

            scheduled_at = campaign.get('scheduled_at')
            if scheduled_at:
                for pub_id in pub_ids:
                    execute(
                        "UPDATE publications SET scheduled_at=? WHERE id=? AND status='Rascunho'",
                        (scheduled_at, pub_id),
                    )

            _clear_pending(chat_id)
            _send(chat_id, '⏳ Campanha confirmada. Vou enviar uma prévia individual de cada canal para sua aprovação. Aguarde as mensagens.')
            results = []
            for pub_id in pub_ids:
                ok, message = send_for_approval(pub_id)
                results.append(('✅ ' if ok else '⚠️ ') + message)
            _send(chat_id, '📋 *Resultado do envio para aprovação:*\n\n' + '\n'.join(results) +
                  '\n\nLembre-se: cada publicação só será liberada após seu comando APROVAR com o ID correspondente.')
        except Exception as exc:
            logger.exception('Erro ao preparar campanha do produto %s', campaign.get('product_id'))
            _save_pending(chat_id, data, [], image_paths)
            _send(chat_id, f'Não consegui concluir a campanha: {exc}\n\nO produto continua salvo. Responda SIM para tentar novamente ou CANCELAR para interromper.')
        return

    _send(chat_id, 'Não reconheci a etapa da campanha. Envie CANCELAR para interromper o atendimento.')
    _clear_pending(chat_id)


def _process_message(event):
    payload = event.get('payload') or {}
    if event.get('event') not in ('message', 'message.any') or payload.get('fromMe') is not True:
        return
    if str(payload.get('source') or '').lower() == 'api':
        logger.warning('WAHA: mensagem enviada pela API ignorada (evita loop)')
        return
    owner = owner_number()
    remote_fields = [payload.get('from'), payload.get('to'), payload.get('chatId')]
    internal_id = (payload.get('_data') or {}).get('id')
    if isinstance(internal_id, dict) and internal_id.get('remote'):
        remote_fields.append(internal_id['remote'])
    remote_fields = [value for value in remote_fields if value]
    logger.warning('DEBUG campos=%s remotos=%s dono_final=%s', sorted(payload.keys()), [(str(v).split('@')[0][-4:], '@' + str(v).split('@')[1] if '@' in str(v) else '') for v in remote_fields], _digits(owner)[-4:])
    logger.warning(
        'WAHA DIAGNOSTICO: evento=%s fromMe=%r proprietario_configurado=%s identificadores_correspondem=%s',
        event.get('event'),
        payload.get('fromMe'),
        bool(owner),
        [_is_owner_jid(value, owner) for value in remote_fields],
    )
    # Em mensagens enviadas a terceiros, fromMe também é true. Exigimos que
    # todos os identificadores de conversa disponíveis sejam o próprio número.
    if not owner or not remote_fields or not all(_is_owner_jid(value, owner) for value in remote_fields):
        return
    chat_id = payload.get('chatId') or payload.get('to') or payload.get('from')
    # O modo é intencionalmente restrito ao chat pessoal do próprio número conectado.
    body = (payload.get('body') or '').strip()

    # Aprovação, reprovação ou publicação imediata (um ID, vários, intervalos ou TUDO do último lote).
    if batch.handle_decision(chat_id, body, _send):
        return

    # Modo lote: links só entram na fila; o processamento começa com INICIAR PROGRAMA.
    if _batch_mode():
        if batch.handle_command(chat_id, body, _send):
            return
        if batch.queue_links(chat_id, body, _send):
            return

    pending = _get_pending(chat_id)
    if pending and body.lower() in ('cancelar', 'cancela', 'parar'):
        _clear_pending(chat_id)
        _send(chat_id, 'Cadastro interrompido. Quando quiser, envie um novo link do Mercado Livre.')
        return
    if pending:
        data = json.loads(pending['data_json'])
        missing = json.loads(pending['missing_json'])
        paths = split_images(pending.get('image_paths', ''))
        if data.get('_campaign'):
            if payload.get('hasMedia'):
                _send(chat_id, 'A campanha está aguardando uma resposta em texto. Envie sua escolha ou CANCELAR.')
                return
            _handle_campaign_reply(chat_id, data, body, paths)
            return
        if payload.get('hasMedia'):
            try:
                paths.append(_download_incoming_image(payload))
                data['images'] = join_images(paths)
                missing = [m for m in missing if m != 'images']
            except Exception as exc:
                _send(chat_id, f'Não consegui usar essa imagem: {exc}\nTente enviar novamente em JPG, PNG ou WEBP.')
                return
        elif missing:
            key = missing[0]
            if key == 'images':
                _send(chat_id, 'Ainda preciso da foto. Envie a imagem como anexo, não como link.')
                return
            if not body:
                _send(chat_id, f'Não recebi o campo {FIELD_LABELS[key]}. Envie essa informação em texto.')
                return
            data[key] = body
            missing = missing[1:]
        _ask_next(chat_id, data, missing, paths)
        return

    # Um novo fluxo começa somente com um link válido do Mercado Livre.
    match = re.search(r'https?://\S+', body)
    if not match:
        return
    url = match.group(0).rstrip('.,);]')
    host = (urlparse(url).hostname or '').lower()
    if not (host == 'meli.la' or host.endswith('mercadolivre.com.br') or host.endswith('mercadolivre.com') or host.endswith('mercadolibre.com')):
        return
    _send(chat_id, '🔎 Recebi o link! Estou consultando o produto no Mercado Livre. Já retorno pedindo somente os dados que não encontrar.')
    try:
        data = fetch_product(url)
        data['ml_url'] = url
        paths = []
        # Baixa imagens automaticamente; links inacessíveis serão solicitados no chat.
        from modules.mercadolivre import download_images
        paths = download_images(data.get('images') or [])
        data['images'] = join_images(paths)
        missing = _missing(data)
        _ask_next(chat_id, data, missing, paths)
    except Exception as exc:
        _send(chat_id, f'Não consegui importar esse link automaticamente: {exc}\n\nConfira se é um anúncio público do Mercado Livre e envie o link novamente.')


def _background(event):
    try:
        _process_message(event)
    except Exception as exc:
        logger.exception('Erro no fluxo de cadastro WhatsApp: %s', exc)


class WebhookHandler(BaseHTTPRequestHandler):
    def _json(self, status, payload):
        raw = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path == '/health':
            self._json(200, {'ok': True, 'service': 'fashion-ads-whatsapp-intake'})
        else:
            self._json(404, {'ok': False, 'error': 'not_found'})

    def do_POST(self):
        expected = webhook_token()
        expected_path = f'/webhook/{expected}' if expected else ''
        if not expected or not hmac.compare_digest(self.path.split('?', 1)[0], expected_path):
            self._json(401, {'ok': False, 'error': 'unauthorized'})
            return
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if length <= 0 or length > 2 * 1024 * 1024:
                self._json(413, {'ok': False, 'error': 'invalid_payload_size'})
                return
            event = json.loads(self.rfile.read(length).decode('utf-8'))
        except (ValueError, UnicodeDecodeError):
            self._json(400, {'ok': False, 'error': 'invalid_json'})
            return
        if event.get('event') not in ('message', 'message.any'):
            self._json(200, {'ok': True, 'ignored': True})
            return
        payload = event.get('payload') or {}
        if not _claim_event(payload.get('id')):
            self._json(200, {'ok': True, 'duplicate': True})
            return
        threading.Thread(target=_background, args=(event,), daemon=True).start()
        self._json(202, {'ok': True, 'accepted': True})

    def log_message(self, fmt, *args):
        logger.info('%s - %s', self.address_string(), fmt % args)


def main():
    init_db()
    host = os.environ.get('WAHA_WEBHOOK_HOST', '0.0.0.0')
    port = int(os.environ.get('WAHA_WEBHOOK_PORT', '8765'))
    server = ThreadingHTTPServer((host, port), WebhookHandler)
    logger.info('Webhook WAHA ativo em %s:%s', host, port)
    server.serve_forever()


if __name__ == '__main__':
    main()
