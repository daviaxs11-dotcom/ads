"""Entrada de produtos pelo chat pessoal do WhatsApp via webhook WAHA."""
import json
import hmac
import logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import re
import threading
import unicodedata
from datetime import datetime
from contextlib import closing
from urllib.parse import urlparse

import requests

from modules.db import (
    BASE, conn, execute, init_db, product, save_platform_drafts,
    save_product, save_coupon, secret, setting,
)
from modules.images import IMG_DIR, join_images, split_images
from modules.mercadolivre import fetch_product
from modules import meme_workflow, whatsapp_batch as batch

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



_MONEY = r'R\$\s*([\d.]+(?:,\d{1,2})?)'


def _fmt_money_br(raw):
    """'1.000,50' -> 'R$ 1.000,50'; inteiros ficam sem centavos ('900' -> 'R$ 900')."""
    return f'R$ {raw.strip().rstrip(".,")}'


def _coupon_free_text(body):
    """Extrai campos de um texto corrido de regulamento de cupom (ex.: texto do Mercado Livre).

    Devolve só o que encontrou, no mesmo formato dos campos explícitos ("5%", "R$ 20",
    "02/12/2026"), para passar pelas mesmas validações do cadastro estruturado.
    """
    text = re.sub(r'\s+', ' ', body or '').strip()
    out = {}

    m = re.search(r'\bID\s*[:#]?\s*(\d{4,})\b', text, re.I)
    if m:
        out['external_id'] = m.group(1)

    m = re.search(r'\bde\s+(\d{2}/\d{2}/\d{4})\s+(?:a|at[eé])\s+(\d{2}/\d{2}/\d{4})', text, re.I)
    if m:
        out['valid_from'], out['valid_until'] = m.group(1), m.group(2)
    else:
        m = re.search(r'\bat[eé]\s+(?:o\s+dia\s+)?(\d{2}/\d{2}/\d{4})', text, re.I)
        if m:
            out['valid_until'] = m.group(1)

    m = (re.search(r'(\d+(?:[.,]\d+)?)\s*%\s*de\s*desconto', text, re.I)
         or re.search(r'desconto\s+de\s+(\d+(?:[.,]\d+)?)\s*%', text, re.I))
    if m:
        out['discount'] = f'{m.group(1)}%'
    else:
        m = re.search(_MONEY + r'\s*(?:de\s+desconto|OFF)\b', text, re.I)
        if m:
            out['discount'] = _fmt_money_br(m.group(1))
        elif re.search(r'frete\s+gr[aá]tis', text, re.I):
            out['discount'] = 'Frete grátis'

    m = re.search(r'(?:compras?\s+m[ií]nimas?|valor\s+m[ií]nimo|igual\s+ou\s+superior\s+a|a\s+partir\s+de).{0,100}?' + _MONEY,
                  text, re.I)
    if m:
        out['min_purchase'] = _fmt_money_br(m.group(1))

    notes = []
    if re.search(r'produtos?\s+selecionados?', text, re.I):
        notes.append('Válido para produtos selecionados')
    if re.search(r'enquanto\s+durarem?\s+(?:os\s+)?estoques?', text, re.I):
        notes.append('enquanto durarem os estoques')
    m = re.search(r'm[aá]xim[oa].{0,30}?' + _MONEY, text, re.I)
    if m:
        notes.append(f'Desconto máximo de {_fmt_money_br(m.group(1))}')
    if re.search(r'\bpor\s+CPF\b', text, re.I):
        notes.append('1 uso por CPF')
    if re.search(r'(?:n[aã]o\s+(?:ser[aá]\s+)?aplic[aá]vel|n[aã]o\s+ser[aá]\s+aplicado).{0,40}(?:envio|frete)', text, re.I):
        notes.append('não vale para frete')
    if notes:
        out['conditions'] = '. '.join(n[0].upper() + n[1:] for n in notes) if len(notes) > 1 else notes[0]
        # junta "produtos selecionados" + "enquanto durarem os estoques" numa frase só
        out['conditions'] = out['conditions'].replace('. Enquanto durarem', ', enquanto durarem')
    return out


class _CouponNeedsRedeem(ValueError):
    """Dados do cupom entendidos, aguardando confirmação se existe código digitável."""

    def __init__(self, message, partial):
        super().__init__(message)
        self.partial = partial


def _coupon_fields(body):
    """Interpreta cadastro de cupom enviado no chat pessoal (campos explícitos e/ou texto corrido)."""
    fields = {}
    for line in body.splitlines():
        if ':' not in line:
            continue
        key, value = line.split(':', 1)
        key = unicodedata.normalize('NFKD', key.lower()).encode('ascii', 'ignore').decode('ascii')
        key = re.sub(r'[^a-z0-9 ]', '', key).strip()
        fields[key] = value.strip()
    free = _coupon_free_text(body)

    def pick(*names):
        for name in names:
            if fields.get(name):
                return fields[name]
        return ''

    external_id = pick('id', 'id externo', 'identificador')
    if not external_id:
        id_match = re.search(r'\bID\s*[:#]?\s*(\d+)\b', body, re.I)
        external_id = id_match.group(1) if id_match else ''
    code = pick('codigo', 'codigo do cupom')
    if not code:
        code_match = re.search(r'\bc[oó]digo(?:\s+do\s+cupom)?\s*:\s*([A-Za-z0-9][A-Za-z0-9_-]{2,19})\b', body, re.I)
        code = code_match.group(1) if code_match else ''
    url = pick('link', 'link de resgate', 'url', 'url de resgate')
    if not url:
        url_match = re.search(r'https?://\S+', body, re.I)
        url = url_match.group(0).rstrip('.,);]') if url_match else ''
    discount = pick('desconto', 'beneficio', 'beneficio promocional') or free.get('discount', '')
    if not discount:
        raise ValueError('Não encontrei o benefício. Informe “Desconto: 10%”, “Desconto: R$ 15” ou “Benefício: Frete grátis”.')

    if external_id and not re.fullmatch(r'\d+', external_id):
        raise ValueError('O ID externo deve conter somente números.')
    if url:
        parsed = urlparse(url)
        if parsed.scheme not in ('http', 'https') or not parsed.netloc:
            raise ValueError('O link de resgate precisa ser uma URL completa iniciada por https:// ou http://.')

    if code:
        code = re.sub(r'\s+', '', code).upper()
        if not re.fullmatch(r'[A-Z0-9][A-Z0-9_-]{2,19}', code):
            raise ValueError('O código digitável deve ter de 3 a 20 caracteres (letras, números, hífen ou sublinhado).')

    raw = discount.strip()
    if re.search(r'\d\s*%', raw):
        number = re.search(r'(\d+(?:[.,]\d+)?)\s*%', raw).group(1).replace(',', '.')
        value = float(number)
        if not 0 < value <= 100:
            raise ValueError('A porcentagem precisa estar entre 0 e 100.')
        kind, label = 'percent', ''
    elif re.search(r'R\$\s*\d', raw, re.I):
        number = re.search(r'R\$\s*([\d.]+(?:,\d{1,2})?)', raw, re.I).group(1)
        number = number.replace('.', '').replace(',', '.')
        value = float(number)
        if value <= 0:
            raise ValueError('O valor do desconto precisa ser maior que zero.')
        kind, label = 'fixed', ''
    else:
        kind, value, label = 'custom', None, raw

    minimum = pick('compra minima', 'valor minimo') or free.get('min_purchase', '')
    if minimum:
        minimum_text = re.sub(r'[^\d,.-]', '', minimum).replace('.', '').replace(',', '.')
        try:
            minimum = float(minimum_text)
        except ValueError:
            raise ValueError('A compra mínima precisa ser um valor, por exemplo “Compra mínima: R$ 100”.') from None
        if minimum < 0:
            raise ValueError('A compra mínima não pode ser negativa.')

    valid_until = pick('validade', 'valido ate', 'data de validade') or free.get('valid_until', '')
    if valid_until:
        try:
            if re.fullmatch(r'\d{2}/\d{2}/\d{4}', valid_until):
                valid_until = datetime.strptime(valid_until, '%d/%m/%Y').date().isoformat()
            else:
                valid_until = datetime.strptime(valid_until[:10], '%Y-%m-%d').date().isoformat()
        except ValueError:
            raise ValueError('A validade precisa ser uma data válida no formato 15/12/2026.') from None

    data = {
        'code': code or None,
        'external_id': external_id or None,
        'redemption_url': url or None,
        'discount_type': kind,
        'discount_value': value,
        'discount_label': label,
        'min_purchase': (minimum or None) if minimum else None,
        'valid_until': valid_until or None,
        'conditions': pick('condicoes', 'observacoes') or free.get('conditions', ''),
    }
    # Sempre confirmar explicitamente no WhatsApp se existe código digitável.
    # Se a resposta for NÃO, cada produto do lote usa seu próprio link como resgate.
    data['_awaiting_code_choice'] = True
    raise _CouponNeedsRedeem('Confirme se o cupom possui código digitável.', data)
    return data


_PENDING_COUPONS = {}
_PENDING_COUPON_TTL = 30 * 60
_PENDING_COUPON_LOCK = threading.Lock()


def _pending_coupon_get(chat_id):
    import time
    with _PENDING_COUPON_LOCK:
        item = _PENDING_COUPONS.get(chat_id)
        if item and time.time() - item[1] > _PENDING_COUPON_TTL:
            _PENDING_COUPONS.pop(chat_id, None)
            return None
        return dict(item[0]) if item else None


def _pending_coupon_set(chat_id, data):
    import time
    with _PENDING_COUPON_LOCK:
        if data is None:
            _PENDING_COUPONS.pop(chat_id, None)
        else:
            _PENDING_COUPONS[chat_id] = (dict(data), time.time())


def _coupon_saved_message(data, cid):
    from modules.coupon_ads import coupon_display_name, discount_label
    name = coupon_display_name({'id': cid, **data})
    mode = f"Código digitável: {data['code']}" if data.get('code') else "Sem código: o link de cada anúncio/produto será o próprio link de resgate"
    extra = f"\nLink adicional: {data['redemption_url']}" if data.get('code') and data.get('redemption_url') else ""
    details = []
    if data.get('valid_until'):
        details.append('Validade: ' + datetime.fromisoformat(data['valid_until']).strftime('%d/%m/%Y'))
    if data.get('min_purchase'):
        details.append('Compra mínima: R$ ' + f"{data['min_purchase']:,.2f}".replace(',', 'X').replace('.', ',').replace('X', '.'))
    if data.get('conditions'):
        details.append('Condições: ' + data['conditions'])
    more = ('\n' + '\n'.join(details)) if details else ''
    return (f"✅ Cupom cadastrado: {name}\nBenefício: {discount_label(data)}\n{mode}{extra}{more}")


def _coupon_saved(chat_id, data, cid):
    """Após salvar o cupom, oferece imediatamente a montagem do lote pelo WhatsApp."""
    batch.offer_coupon_batch(chat_id, cid)
    _send(chat_id, _coupon_saved_message(data, cid) +
          "\n\nDeseja adicionar produtos para criar um lote de anúncios com este cupom? Responda SIM ou NÃO.")


def _ask_coupon_redeem(chat_id, data):
    from modules.coupon_ads import discount_label
    lines = []
    if data.get('external_id'):
        lines.append(f"• ID de identificação: {data['external_id']} (não é código digitável)")
    lines.append(f"• Benefício: {discount_label(data)}")
    if data.get('valid_until'):
        lines.append('• Validade: até ' + datetime.fromisoformat(data['valid_until']).strftime('%d/%m/%Y'))
    if data.get('min_purchase'):
        lines.append('• Compra mínima: R$ ' + f"{data['min_purchase']:,.2f}".replace(',', 'X').replace('.', ',').replace('X', '.'))
    if data.get('conditions'):
        lines.append('• Condições: ' + data['conditions'])
    _send(chat_id,
          '📩 Entendi o cupom:\\n' + '\\n'.join(lines) +
          '\\n\\nEsse cupom possui código que o cliente precisa digitar? Responda SIM ou NÃO.\\n'
          'Se responder NÃO, o link do próprio anúncio/produto será usado para resgatar o desconto.\\n\\n'
          '(Envie CANCELAR para descartar.)')


def _finish_pending_coupon(chat_id, body):
    """Conclui o cadastro após confirmar se existe código digitável."""
    data = _pending_coupon_get(chat_id)
    if not data:
        return False
    text = body.strip()
    low = text.casefold()
    if low in ('cancelar', 'cancela', 'parar'):
        _pending_coupon_set(chat_id, None)
        _send(chat_id, 'Cadastro do cupom cancelado.')
        return True

    if data.get('_awaiting_code_choice'):
        if low in ('sim', 's', 'tenho', 'tem', 'possui', 'com codigo', 'com código', 'sim tem', 'sim, tem'):
            data.pop('_awaiting_code_choice', None)
            if data.get('code'):
                try:
                    cid = save_coupon(data)
                    _pending_coupon_set(chat_id, None)
                    _coupon_saved(chat_id, data, cid)
                except Exception as exc:
                    _send(chat_id, f'Não consegui concluir o cupom: {exc}')
            else:
                data['_awaiting_code_value'] = True
                _pending_coupon_set(chat_id, data)
                _send(chat_id, 'Ótimo! Envie o código que o cliente deverá digitar.\nExemplo: Código: KEDA10\n\n(Envie CANCELAR para descartar.)')
            return True
        if low in ('nao', 'não', 'n', 'nao tem', 'não tem', 'sem codigo', 'sem código',
                   'nao possui', 'não possui', 'nao tem codigo', 'não tem código',
                   'sem codigo digitavel', 'sem código digitável'):
            data.pop('_awaiting_code_choice', None)
            data.pop('_awaiting_code_value', None)
            data['code'] = None
            data['redemption_url'] = None
            try:
                cid = save_coupon(data)
                _pending_coupon_set(chat_id, None)
                _coupon_saved(chat_id, data, cid)
            except Exception as exc:
                _send(chat_id, f'Não consegui concluir o cupom: {exc}')
            return True
        _send(chat_id, 'Por favor, responda SIM se existe código digitável ou NÃO se o cliente resgata abrindo o link do anúncio.')
        return True

    if data.get('_awaiting_code_value'):
        match = re.match(r'(?is)^\s*(?:c[oó]digo\s*[:\-]?\s*)?([A-Za-z0-9][A-Za-z0-9_-]{2,19})\s*$', text)
        if not match:
            _send(chat_id, 'Não consegui identificar o código. Envie no formato: Código: KEDA10')
            return True
        data.pop('_awaiting_code_value', None)
        data['code'] = match.group(1).upper()
        data['redemption_url'] = None
        try:
            cid = save_coupon(data)
            _pending_coupon_set(chat_id, None)
            _coupon_saved(chat_id, data, cid)
        except Exception as exc:
            _send(chat_id, f'Não consegui concluir o cupom: {exc}')
        return True

    # Compatibilidade com pendências antigas que aguardavam Código: ou Link:.
    code_m = re.match(r'(?is)^\s*c[oó]digo\s*[:\-]?\s*(\S+)\s*$', text)
    if code_m:
        data['code'] = re.sub(r'\s+', '', code_m.group(1)).upper()
        data['redemption_url'] = None
        try:
            cid = save_coupon(data)
            _pending_coupon_set(chat_id, None)
            _coupon_saved(chat_id, data, cid)
        except Exception as exc:
            _send(chat_id, f'Não consegui concluir o cupom: {exc}')
        return True
    return False


def _handle_coupon_command(chat_id, body):
    text = body.strip()
    upper = text.upper()

    if _finish_pending_coupon(chat_id, text):
        return True

    explicit_command = upper.startswith('CADASTRAR CUPOM')
    natural_coupon = (
        re.search(r'\bID\s*[:#]?\s*\d{5,}\b', text, re.I)
        and re.search(r'cupom|desconto|benef[ií]cio|mercado livre', text, re.I)
    )
    if not explicit_command and not natural_coupon:
        return False

    try:
        data = _coupon_fields(body)
        cid = save_coupon(data)
        _pending_coupon_set(chat_id, None)
        _coupon_saved(chat_id, data, cid)
    except _CouponNeedsRedeem as need:
        _pending_coupon_set(chat_id, need.partial)
        _ask_coupon_redeem(chat_id, need.partial)
    except Exception as exc:
        _send(chat_id, f"Não consegui cadastrar o cupom: {exc}\n\nFormato esperado:\nCADASTRAR CUPOM\nID: 13774391\nDesconto: 10%\nLink: https://...\nValidade: 15/12/2026\nCompra mínima: R$ 100\nCondições: ...\nCódigo: KEDA10 (opcional)\n\nTambém aceito o texto corrido do regulamento do Mercado Livre, começando por “ID 13774391 - …”.")
    return True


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
    logger.debug('DEBUG campos=%s remotos=%s dono_final=%s', sorted(payload.keys()), [(str(v).split('@')[0][-4:], '@' + str(v).split('@')[1] if '@' in str(v) else '') for v in remote_fields], _digits(owner)[-4:])
    logger.debug(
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

    if _handle_coupon_command(chat_id, body):
        return

    # Programa meme: link do vídeo e minuto do anúncio (só quando há conversa em andamento).
    if _batch_mode() and meme_workflow.handle_reply(chat_id, body, _send):
        return

    if batch.handle_coupon_batch_reply(chat_id, body, _send):
        return

    if batch.handle_api_status(chat_id, body, _send):
        return

    if batch.handle_status(chat_id, body, _send):
        return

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
