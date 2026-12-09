"""Modo lote do WhatsApp: junte vários links, processe tudo de uma vez e aprove em massa.

Fluxo (tudo pelo chat pessoal do número conectado):
  1. Você envia links do Mercado Livre, quantos quiser. Eles só entram numa fila.
  2. Você envia  INICIAR PROGRAMA.  Só então o sistema olha um link por vez:
     importa o produto, gera os anúncios com IA e coloca cada um "Aguardando aprovação".
  3. Para cada produto ele devolve uma prévia (foto + textos com o ID de cada anúncio).
  4. Você decide em massa:  APROVAR TUDO · APROVAR TUDO MENOS 41 45 · APROVAR 41-45 · REPROVAR 44

Variante: INICIAR PROGRAMA MEME (modules/meme_workflow.py) usa a mesma fila, mas insere um anúncio de 20s
em um vídeo baixado e exige aprovação da prévia antes de publicar.

Este módulo não conhece o WAHA: quem chama passa a função `send(chat_id, texto)`.
"""
import json
import logging
import re
import threading
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

from modules import copywriter, mercadolivre, waha
from modules.db import (
    BASE, approve_publication, coupon_block_reason, execute, get_coupon, product,
    publication_for_approval, query, reject_publication, request_publication_approval,
    save_platform_drafts, save_product, set_setting, setting,
)
from modules.images import join_images, split_images

logger = logging.getLogger('vitrine_whatsapp_batch')

CHANNEL_NUMBERS = {'1': 'Facebook', '2': 'Instagram', '3': 'TikTok', '4': 'stores', '5': 'YouTube'}
CHANNEL_ALIASES = {'FACEBOOK': 'Facebook', 'INSTAGRAM': 'Instagram', 'TIKTOK': 'TikTok',
                   'WHATSAPP': 'stores', 'STORES': 'stores', 'YOUTUBE': 'YouTube'}
CHANNEL_LABEL = {'stores': 'WhatsApp'}

# Status de cada link na fila
QUEUED, RUNNING, READY, ATTENTION, FAILED = 'Na fila', 'Processando', 'Pronto', 'Atenção', 'Falha'

_state = {'running': False, 'done': 0, 'total': 0}
_lock = threading.Lock()

HELP = (
    '🤖 *Comandos do lote*\n\n'
    '🔗 Envie links do Mercado Livre (vários, juntos ou separados): eles entram na fila e nada é processado ainda.\n'
    '▶️ *INICIAR PROGRAMA*: processa a fila comum de produtos.\n'
    '🎬 *INICIAR PROGRAMA MEME*: pede o link de um vídeo, pergunta em qual minuto entra o anúncio de 20s, '
    'insere em todos os produtos da fila e manda a prévia para aprovação · *CANCELAR PROGRAMA MEME*: desistir.\n'
    '🎟️ Depois de cadastrar um cupom, responda SIM para montar um lote com ele; envie links e use *INICIAR LOTE COM CUPOM*.\n'
    '📋 *FILA*: ver fila comum · *FILA CUPOM*: ver lote de cupons · *CANCELAR LOTE CUPOM*: limpar lote de cupom\n\n'
    '⚙️ *CANAIS 1,2,5*: Facebook, Instagram e YouTube (canais usados nos anúncios com cupom).\n'
    '🗓️ *AGENDAR 25/11/2026 14:30*: horário do primeiro produto · *INTERVALO 30*: minutos entre produtos · '
    '*AGENDAR AGORA*: sem horário\n\n'
    '✅ *APROVAR TUDO* · *APROVAR TUDO MENOS 41 45* · *APROVAR 41-45* · *APROVAR 41 42*\n'
    '❌ *REPROVAR 44* · *REPROVAR TUDO*\n'
    '🚀 *PUBLICAR 41*: aprova e publica na hora um anúncio\n'
    '🩺 *STATUS APIS*: situação de todas as APIs e serviços (WhatsApp, Meta, YouTube, IA, túnel)\n\n'
    '"TUDO" vale para o último lote processado.'
)


# ---------------------------------------------------------------- utilidades
def _norm(text):
    text = unicodedata.normalize('NFKD', text or '')
    text = ''.join(c for c in text if not unicodedata.combining(c))
    return re.sub(r'\s+', ' ', text).strip().upper()


def _say(send, chat_id, text):
    try:
        send(chat_id, text)
    except Exception:
        logger.exception('Falha ao enviar mensagem de lote ao WhatsApp')


def is_ml_url(url):
    host = (urlparse(url).hostname or '').lower()
    return host == 'meli.la' or host.endswith(('mercadolivre.com.br', 'mercadolivre.com', 'mercadolibre.com'))


def extract_links(body):
    """Todos os links http(s) da mensagem, na ordem, sem repetição: (válidos_ml, outros)."""
    ml, other = [], []
    for raw in re.findall(r'https?://\S+', body or ''):
        url = raw.rstrip('.,);]>\'"')
        target = ml if is_ml_url(url) else other
        if url not in target:
            target.append(url)
    return ml, other


def parse_ids(text):
    """'41 42, 45-47 e 50' -> [41, 42, 45, 46, 47, 50]. Aceita # antes do número."""
    ids = []
    for lo, hi, single in re.findall(r'(\d+)\s*-\s*(\d+)|(\d+)', text or ''):
        if single:
            ids.append(int(single))
        else:
            a, b = sorted((int(lo), int(hi)))
            ids.extend(range(a, min(b, a + 300) + 1))
    return list(dict.fromkeys(ids))


def _fmt_ids(ids):
    return ', '.join(f'#{i}' for i in ids)


# -------------------------------------------------------- lote com cupom (WhatsApp)
def _coupon_state_key(chat_id):
    return 'whatsapp_coupon_batch:' + str(chat_id)


def _coupon_batch_state(chat_id):
    raw = setting(_coupon_state_key(chat_id), '')
    try:
        value = json.loads(raw) if raw else None
        return value if isinstance(value, dict) else None
    except (TypeError, ValueError, json.JSONDecodeError):
        return None


def _set_coupon_batch_state(chat_id, value):
    set_setting(_coupon_state_key(chat_id), json.dumps(value, ensure_ascii=False) if value else '')


def offer_coupon_batch(chat_id, coupon_id):
    """Após cadastrar um cupom, pergunta se o usuário quer montar um lote no WhatsApp."""
    _set_coupon_batch_state(chat_id, {'coupon_id': int(coupon_id), 'awaiting_choice': True, 'collecting': False})


def handle_coupon_batch_reply(chat_id, body, send):
    """Consome SIM/NÃO da pergunta feita logo após o cadastro do cupom."""
    state = _coupon_batch_state(chat_id)
    if not state or not state.get('awaiting_choice'):
        return False
    answer = _norm(body)
    if answer in ('SIM', 'S', 'QUERO', 'SIM QUERO'):
        coupon = get_coupon(state.get('coupon_id'))
        if not coupon or coupon.get('status') != 'Ativo':
            _set_coupon_batch_state(chat_id, None)
            _say(send, chat_id, '⚠️ Não encontrei esse cupom ativo. Cadastre ou reative o cupom e tente novamente.')
            return True
        state.update(awaiting_choice=False, collecting=True)
        _set_coupon_batch_state(chat_id, state)
        _say(send, chat_id,
             f"📦 *Lote com cupom iniciado!* Cupom: {coupon.get('code') or ('ID externo ' + str(coupon.get('external_id') or coupon['id']))}.\n\n"
             'Envie os links dos produtos do Mercado Livre, juntos ou aos poucos. '
             'Quando terminar, envie *INICIAR LOTE COM CUPOM*.\n'
             'Para desistir, envie *CANCELAR LOTE CUPOM*.')
        return True
    if answer in ('NAO', 'N', 'NÃO', 'AGORA NAO', 'AGORA NÃO'):
        _set_coupon_batch_state(chat_id, None)
        _say(send, chat_id, 'Tudo bem! O cupom foi cadastrado. Quando quiser montar o lote, cadastre outro cupom ou use a tela de cupons.')
        return True
    if answer in ('CANCELAR', 'CANCELA', 'PARAR'):
        _set_coupon_batch_state(chat_id, None)
        _say(send, chat_id, 'Pergunta do lote cancelada. O cupom continua cadastrado.')
        return True
    _say(send, chat_id, 'Responda *SIM* para adicionar produtos ao lote deste cupom ou *NÃO* para encerrar.')
    return True


def _show_coupon_queue(chat_id, send):
    rows = query("SELECT * FROM whatsapp_queue WHERE chat_id=? AND coupon_id IS NOT NULL AND status=? ORDER BY id",
                 (chat_id, QUEUED))
    if not rows:
        _say(send, chat_id, '📭 Não há produtos aguardando no lote com cupom. Envie links e depois INICIAR LOTE COM CUPOM.')
        return
    coupon_ids = list(dict.fromkeys(r.get('coupon_id') for r in rows if r.get('coupon_id')))
    names = []
    for cid in coupon_ids:
        c = get_coupon(cid)
        if c:
            names.append(c.get('code') or ('ID ' + str(c.get('external_id') or cid)))
    lines = [f'📦 *Fila de anúncios com cupom* — {len(rows)} produto(s)', 'Cupom(ns): ' + ', '.join(names)]
    lines.extend(f'{i}. {r["url"][:90]}' for i, r in enumerate(rows[:20], 1))
    if len(rows) > 20:
        lines.append(f'… e mais {len(rows) - 20} produto(s).')
    lines.append('Envie *INICIAR LOTE COM CUPOM* quando terminar.')
    _say(send, chat_id, '\n'.join(lines))


# ---------------------------------------------------------------- configuração
def get_config():
    channels = [c for c in setting('batch_channels', '').split(',') if c in copywriter.PLATFORMS]
    try:
        start = datetime.fromisoformat(setting('batch_start', '')) if setting('batch_start', '') else None
    except ValueError:
        start = None
    try:
        interval = max(0, int(setting('batch_interval', '0') or 0))
    except ValueError:
        interval = 0
    return {'channels': channels or list(copywriter.PLATFORMS), 'start': start, 'interval': interval}


def config_text(cfg=None):
    cfg = cfg or get_config()
    names = ', '.join(CHANNEL_LABEL.get(c, c) for c in cfg['channels'])
    if cfg['start']:
        when = 'a partir de ' + cfg['start'].strftime('%d/%m/%Y %H:%M')
        if cfg['interval']:
            when += f', a cada {cfg["interval"]} min entre produtos'
    else:
        when = 'assim que você aprovar'
    return f'*Canais:* {names}\n*Publicação:* {when}'


def _set_channels(chat_id, arg, send):
    if not arg:
        _say(send, chat_id, config_text() + '\n\nPara mudar: *CANAIS 1,2,5*\n'
             '1 Facebook · 2 Instagram · 3 TikTok · 4 WhatsApp · 5 YouTube · *CANAIS TODOS*')
        return
    if arg.strip() in ('TODOS', 'TODAS', 'TUDO'):
        chosen = list(copywriter.PLATFORMS)
    else:
        chosen, bad = [], []
        for token in re.split(r'[,;\s]+', re.sub(r'\bE\b', ',', arg)):
            if not token:
                continue
            channel = CHANNEL_NUMBERS.get(token) or CHANNEL_ALIASES.get(token)
            if not channel:
                bad.append(token)
            elif channel not in chosen:
                chosen.append(channel)
        if bad or not chosen:
            _say(send, chat_id, 'Não reconheci os canais. Exemplo: *CANAIS 1,2,5*\n'
                 '1 Facebook · 2 Instagram · 3 TikTok · 4 WhatsApp · 5 YouTube')
            return
    set_setting('batch_channels', ','.join(chosen))
    _say(send, chat_id, '✅ Canais do lote atualizados.\n\n' + config_text())


def _set_schedule(chat_id, arg, send):
    if arg in ('AGORA', 'NAO', 'LIMPAR', 'CANCELAR', 'DESLIGAR'):
        set_setting('batch_start', '')
        _say(send, chat_id, '✅ Sem horário fixo.\n\n' + config_text())
        return
    try:
        when = datetime.strptime(arg, '%d/%m/%Y %H:%M')
    except ValueError:
        _say(send, chat_id, 'Envie assim: *AGENDAR 25/11/2026 14:30* (ou *AGENDAR AGORA*).')
        return
    if when <= datetime.now():
        _say(send, chat_id, 'Esse horário já passou. Envie uma data e um horário futuros.')
        return
    set_setting('batch_start', when.isoformat(timespec='minutes'))
    _say(send, chat_id, '✅ Horário definido.\n\n' + config_text())


# ---------------------------------------------------------------- fila
def queue_links(chat_id, body, send):
    """Coloca links do Mercado Livre na fila comum ou na fila do cupom em coleta."""
    ml, other = extract_links(body)
    if not ml:
        return False
    state = _coupon_batch_state(chat_id)
    coupon_id = state.get('coupon_id') if state and state.get('collecting') else None
    if coupon_id:
        coupon = get_coupon(coupon_id)
        if not coupon or coupon.get('status') != 'Ativo':
            _set_coupon_batch_state(chat_id, None)
            _say(send, chat_id, '⚠️ O cupom associado ao lote não está mais ativo. Cadastre outro cupom para continuar.')
            return True
    now = datetime.now().isoformat(timespec='seconds')
    added, duplicated = 0, 0
    for url in ml:
        dup = query("SELECT id FROM whatsapp_queue WHERE chat_id=? AND url=? AND status IN (?,?) "
                    "AND COALESCE(coupon_id,0)=COALESCE(?,0)",
                    (chat_id, url, QUEUED, RUNNING, coupon_id))
        if dup:
            duplicated += 1
            continue
        execute('INSERT INTO whatsapp_queue(chat_id,url,status,created_at,updated_at,coupon_id) VALUES(?,?,?,?,?,?)',
                (chat_id, url, QUEUED, now, now, coupon_id))
        added += 1
    if coupon_id:
        waiting = query('SELECT COUNT(*) n FROM whatsapp_queue WHERE chat_id=? AND coupon_id=? AND status=?',
                        (chat_id, coupon_id, QUEUED))[0]['n']
    else:
        waiting = query('SELECT COUNT(*) n FROM whatsapp_queue WHERE chat_id=? AND coupon_id IS NULL AND status=?',
                        (chat_id, QUEUED))[0]['n']
    parts = []
    if added:
        parts.append(f'📥 {added} produto(s) adicionado(s) ao lote com cupom.' if coupon_id else
                     (f'📥 {added} link(s) adicionado(s) à fila.' if added > 1 else '📥 Link adicionado à fila.'))
    if duplicated:
        parts.append(f'↩️ {duplicated} link(s) já estava(m) na fila.')
    if other:
        parts.append(f'🚫 Ignorei {len(other)} link(s) que não são do Mercado Livre.')
    parts.append(f'*Na fila agora: {waiting}.*')
    if coupon_id:
        parts.append('Envie mais links ou *INICIAR LOTE COM CUPOM* quando terminar.')
    elif _state['running']:
        parts.append('Há um lote em andamento; estes links ficam para o próximo *INICIAR PROGRAMA*.')
    else:
        parts.append('Envie mais links ou *INICIAR PROGRAMA* quando quiser começar.')
    _say(send, chat_id, '\n'.join(parts))
    return True


def _show_queue(chat_id, send):
    rows = query('SELECT * FROM whatsapp_queue WHERE chat_id=? AND status=? ORDER BY id', (chat_id, QUEUED))
    lines = ['📋 *Fila de links*', f'Aguardando: *{len(rows)}*']
    for n, r in enumerate(rows[:15], 1):
        lines.append(f'{n}. {r["url"][:70]}')
    if len(rows) > 15:
        lines.append(f'… e mais {len(rows) - 15}')
    if _state['running']:
        lines.append(f'\n▶️ Lote em andamento: {_state["done"]}/{_state["total"]} concluídos.')
    last = query('SELECT MAX(batch_id) b FROM whatsapp_queue WHERE chat_id=?', (chat_id,))[0]['b']
    if last:
        c = {r['status']: r['n'] for r in query(
            'SELECT status, COUNT(*) n FROM whatsapp_queue WHERE chat_id=? AND batch_id=? GROUP BY status',
            (chat_id, last))}
        lines.append(f'\nÚltimo lote (#{last}): {c.get(READY, 0)} prontos · {c.get(ATTENTION, 0)} com atenção · '
                     f'{c.get(FAILED, 0)} falhas')
    lines.append('\n' + config_text())
    _say(send, chat_id, '\n'.join(lines))


API_STATUS_COMMANDS = {
    'APIS', 'API', 'STATUS APIS', 'STATUS API', 'STATUS DAS APIS', 'STATUS GERAL',
    'SAUDE', 'SAUDE DAS APIS', 'STATUS SISTEMA', 'STATUS DO SISTEMA',
}


def handle_api_status(chat_id, body, send):
    """STATUS APIS: consulta WAHA, Meta (Facebook/Instagram), YouTube, IA, túnel e serviços."""
    if _norm(body) not in API_STATUS_COMMANDS:
        return False
    _say(send, chat_id, '🔎 Consultando as APIs, um instante...')
    try:
        from modules import api_status
        message = api_status.report(webhook_alive=True)
    except Exception as exc:
        logger.exception('Falha ao montar o status das APIs')
        _say(send, chat_id, f'⚠️ Não consegui montar o status das APIs: {str(exc)[:200]}')
        return True
    while len(message) > 3500:
        cut = message.rfind('\n', 0, 3500)
        if cut < 1:
            cut = 3500
        _say(send, chat_id, message[:cut])
        message = message[cut:].lstrip('\n')
    if message:
        _say(send, chat_id, message)
    return True


def handle_status(chat_id, body, send):
    """Responde STATUS com a situação real das publicações do último lote."""
    if _norm(body) != "STATUS":
        return False

    last = query(
        "SELECT MAX(batch_id) b FROM whatsapp_queue "
        "WHERE chat_id=? AND pub_ids IS NOT NULL",
        (chat_id,),
    )[0]["b"]

    if not last:
        _say(send, chat_id, "Ainda não encontrei publicações vinculadas a um lote deste chat.")
        return True

    queue_rows = query(
        "SELECT pub_ids FROM whatsapp_queue "
        "WHERE chat_id=? AND batch_id=? AND pub_ids IS NOT NULL ORDER BY id",
        (chat_id, last),
    )

    ids = []
    for row in queue_rows:
        try:
            values = json.loads(row["pub_ids"] or "[]")
            for value in values:
                pid = int(value)
                if pid not in ids:
                    ids.append(pid)
        except (TypeError, ValueError, json.JSONDecodeError):
            logger.warning("Lista de publicações inválida no lote %s.", last)

    if not ids:
        _say(send, chat_id, f"O último lote é #{last}, mas ainda não possui IDs de publicações registrados.")
        return True

    placeholders = ",".join("?" for _ in ids)
    rows = query(
        "SELECT x.id, x.channel, x.status, x.error, x.scheduled_at, "
        "p.title AS product_title "
        "FROM publications x "
        "LEFT JOIN products p ON p.id=x.product_id "
        f"WHERE x.id IN ({placeholders})",
        tuple(ids),
    )
    by_id = {int(row["id"]): row for row in rows}

    icons = {
        "Publicado": "✅",
        "Aprovado": "🟢",
        "Aguardando aprovação": "🕒",
        "Agendado": "📅",
        "Publicando": "🚀",
        "Rascunho": "📝",
        "Reprovado": "⛔",
        "Falha": "❌",
        "Pendente": "⏳",
    }

    lines = [f"📊 STATUS DO ÚLTIMO LOTE #{last}", ""]
    counts = {}

    for pid in ids:
        row = by_id.get(pid)
        if not row:
            status = "Registro não encontrado"
            lines.append(f"• #{pid} — {status}")
            counts[status] = counts.get(status, 0) + 1
            continue

        status = row["status"] or "Sem status"
        channel = row["channel"] or "Canal não informado"
        title = row["product_title"] or "Produto sem título"
        icon = icons.get(status, "ℹ️")

        lines.append(
            f"{icon} *#{pid} — {channel}*\n"
            f"Produto: {title[:75]}\n"
            f"Status: *{status}*"
        )

        if row["scheduled_at"] and status == "Agendado":
            lines.append(f"Agendamento: {row['scheduled_at']}")

        if status == "Falha" and row["error"]:
            lines.append(f"Motivo: {str(row['error'])[:180]}")

        counts[status] = counts.get(status, 0) + 1

    lines.extend(["", f"Total de publicações: {len(ids)}", "", "Resumo:"])
    for status, amount in sorted(counts.items()):
        lines.append(f"• {status}: {amount}")

    message = "\n".join(lines)

    # Divide mensagens longas para respeitar o limite de envio.
    while len(message) > 3500:
        cut = message.rfind("\n", 0, 3500)
        if cut < 1:
            cut = 3500
        _say(send, chat_id, message[:cut])
        message = message[cut:].lstrip("\n")

    if message:
        _say(send, chat_id, message)

    return True


# ---------------------------------------------------------------- comandos
def handle_command(chat_id, body, send):
    """Interpreta INICIAR PROGRAMA, FILA, CANAIS etc. True se a mensagem era um comando."""
    n = _norm(body)
    if not n:
        return False
    if re.fullmatch(r'INICIAR LOTE (?:COM )?CUPOM[ .!]*', n):
        start_batch(chat_id, send, coupon_only=True)
        return True
    if n in ('FILA CUPOM', 'VER FILA CUPOM', 'LOTE CUPOM'):
        _show_coupon_queue(chat_id, send)
        return True
    if n in ('CANCELAR LOTE CUPOM', 'LIMPAR LOTE CUPOM', 'ZERAR LOTE CUPOM'):
        _, count = execute("DELETE FROM whatsapp_queue WHERE chat_id=? AND coupon_id IS NOT NULL AND status=?",
                           (chat_id, QUEUED))
        _set_coupon_batch_state(chat_id, None)
        _say(send, chat_id, f'🧹 Lote com cupom cancelado. {count} produto(s) removido(s) da fila.')
        return True
    if re.fullmatch(r'INICIAR (O )?PROGRAMA MEME[ .!]*', n):
        from modules import meme_workflow
        meme_workflow.start(chat_id, send)
        return True
    if re.fullmatch(r'INICIAR (O )?PROGRAMA[ .!]*', n):
        start_batch(chat_id, send)
        return True
    if re.fullmatch(r'(VER )?FILA', n):
        _show_queue(chat_id, send)
        return True
    if re.fullmatch(r'(LIMPAR|ZERAR|ESVAZIAR|CANCELAR) FILA', n):
        _, count = execute("DELETE FROM whatsapp_queue WHERE chat_id=? AND status=?", (chat_id, QUEUED))
        _say(send, chat_id, f'🧹 Fila esvaziada ({count} link(s) removido(s)).')
        return True
    if re.fullmatch(r'(AJUDA|COMANDOS)', n):
        _say(send, chat_id, HELP)
        return True
    m = re.fullmatch(r'CANAIS(?: (.+))?', n)
    if m:
        _set_channels(chat_id, m.group(1), send)
        return True
    m = re.fullmatch(r'AGENDAR (.+)', n)
    if m:
        _set_schedule(chat_id, m.group(1), send)
        return True
    m = re.fullmatch(r'INTERVALO (\d{1,4})(?: ?MIN\w*)?', n)
    if m:
        set_setting('batch_interval', m.group(1))
        _say(send, chat_id, f'✅ Intervalo de {int(m.group(1))} min entre produtos.\n\n' + config_text())
        return True
    return False


# ---------------------------------------------------------------- processamento
def start_batch(chat_id, send, coupon_only=False, meme=None):
    """Dispara o lote comum, o lote com cupom ou o programa meme (`meme`) em segundo plano."""
    with _lock:
        if _state['running']:
            _say(send, chat_id, f'▶️ Já há um lote em andamento ({_state["done"]}/{_state["total"]}). '
                 'Aguarde terminar; os novos links ficam para o próximo lote.')
            return None
        if coupon_only:
            active_state = _coupon_batch_state(chat_id)
            active_coupon_id = active_state.get('coupon_id') if active_state and active_state.get('collecting') else None
            if active_coupon_id:
                execute("UPDATE whatsapp_queue SET status=? WHERE chat_id=? AND coupon_id=? AND status=?",
                        (QUEUED, chat_id, active_coupon_id, RUNNING))
                rows = query('SELECT * FROM whatsapp_queue WHERE chat_id=? AND coupon_id=? AND status=? ORDER BY id',
                             (chat_id, active_coupon_id, QUEUED))
            else:
                execute("UPDATE whatsapp_queue SET status=? WHERE chat_id=? AND coupon_id IS NOT NULL AND status=?",
                        (QUEUED, chat_id, RUNNING))
                rows = query('SELECT * FROM whatsapp_queue WHERE chat_id=? AND coupon_id IS NOT NULL AND status=? ORDER BY id',
                             (chat_id, QUEUED))
        else:
            execute("UPDATE whatsapp_queue SET status=? WHERE chat_id=? AND coupon_id IS NULL AND status=?",
                    (QUEUED, chat_id, RUNNING))
            rows = query('SELECT * FROM whatsapp_queue WHERE chat_id=? AND coupon_id IS NULL AND status=? ORDER BY id',
                         (chat_id, QUEUED))
        if not rows:
            _say(send, chat_id, '📭 Não há produtos na fila. Envie links do Mercado Livre primeiro.')
            return None
        batch_id = (query('SELECT COALESCE(MAX(batch_id),0)+1 n FROM whatsapp_queue')[0]['n'])
        _state.update(running=True, done=0, total=len(rows))
        if coupon_only:
            _set_coupon_batch_state(chat_id, None)
    if meme:
        from modules import meme_workflow
        thread = threading.Thread(target=meme_workflow.run_batch, args=(chat_id, batch_id, rows, send, meme),
                                  daemon=True, name='whatsapp-meme-batch')
    else:
        thread = threading.Thread(target=_run_batch, args=(chat_id, batch_id, rows, send), daemon=True,
                                  name='whatsapp-coupon-batch' if coupon_only else 'whatsapp-batch')
    thread.start()
    return thread


def _scheduled_for(cfg, index):
    if not cfg['start']:
        return None
    return (cfg['start'] + timedelta(minutes=cfg['interval'] * index)).isoformat(timespec='minutes')


def _run_batch(chat_id, batch_id, rows, send):
    cfg = get_config()
    results = []
    try:
        is_coupon_batch = any(r.get('coupon_id') for r in rows)
        intro = ('📦 *Lote com cupom iniciado!*' if is_coupon_batch else '▶️ *Programa iniciado!*')
        _say(send, chat_id, f'{intro} Vou processar {len(rows)} produto(s), um por vez. '
             f'Os anúncios válidos seguirão para publicação automática, sem aprovação final.\n\n{config_text(cfg)}')
        for i, row in enumerate(rows):
            try:
                slot = sum(1 for r in results if r['status'] == READY)  # só produtos prontos ocupam horário
                if row.get('coupon_id'):
                    result = _process_coupon_item(chat_id, row, i + 1, len(rows), cfg, batch_id, send, slot)
                else:
                    result = _process_item(chat_id, row, i + 1, len(rows), cfg, batch_id, send, slot)
            except Exception as exc:  # um link com problema não pára o lote
                logger.exception('Erro ao processar %s', row['url'])
                note = str(exc)[:300] or exc.__class__.__name__
                _mark(row['id'], FAILED, note=note, batch_id=batch_id)
                result = {'status': FAILED, 'title': row['url'][:60], 'note': note}
                _say(send, chat_id, f'❌ *{i + 1}/{len(rows)}* Não consegui processar:\n{row["url"][:90]}\n'
                     f'Motivo: {note}')
            results.append(result)
            _state['done'] = i + 1
        _say(send, chat_id, _final_summary(batch_id, results))
    except Exception:
        logger.exception('Erro inesperado no lote %s', batch_id)
        _say(send, chat_id, '⚠️ O lote foi interrompido por um erro inesperado. Veja o log do receptor. '
             'Os links não processados voltam para a fila ao enviar INICIAR PROGRAMA.')
    finally:
        with _lock:
            _state['running'] = False


def _mark(qid, status, note='', batch_id=None, product_id=None, pub_ids=None):
    execute('UPDATE whatsapp_queue SET status=?,note=?,batch_id=COALESCE(?,batch_id),'
            'product_id=COALESCE(?,product_id),pub_ids=COALESCE(?,pub_ids),updated_at=? WHERE id=?',
            (status, note, batch_id, product_id,
             json.dumps(pub_ids) if pub_ids is not None else None,
             datetime.now().isoformat(timespec='seconds'), qid))



def import_product(url):
    """Reaproveita o produto já cadastrado para o link ou importa do Mercado Livre.

    Devolve (id_do_produto, lista_de_avisos). Usado pelo lote comum e pelo programa meme.
    """
    warnings = []
    existing = query(
        "SELECT * FROM products WHERE ml_url=? AND status='Ativo' ORDER BY id DESC LIMIT 1",
        (url,)
    )

    if existing:
        pid = existing[0]['id']
        warnings.append(
            f'link já cadastrado (produto código {pid}); reaproveitei os dados'
        )
    else:
        data = mercadolivre.fetch_product(url)
        title = (data.get('title') or '').strip()

        if not title:
            raise RuntimeError('não consegui ler o título do anúncio')

        found = data.get('images') or []
        paths = mercadolivre.download_images(found)

        if found and len(paths) < len(found):
            warnings.append(
                f'só {len(paths)} de {len(found)} fotos puderam ser baixadas'
            )

        pid = save_product(dict(
            title=title,
            ml_url=url,
            price=data.get('price') or '',
            category=data.get('category') or 'Outros',
            color=data.get('color') or '',
            sizes=data.get('sizes') or '',
            description=data.get('description') or '',
            images=join_images(paths),
        ))
    return pid, warnings


def _process_item(chat_id, row, index, total, cfg, batch_id, send, slot=0):
    qid, url = row['id'], row['url']
    _mark(qid, RUNNING, batch_id=batch_id)
    pid, warnings = import_product(url)

    p = product(pid)

    if not p.get('price'):
        warnings.append('sem preço')

    if not (p.get('description') or '').strip():
        warnings.append('sem descrição')

    photos = [
        x for x in split_images(p.get('images'))
        if Path(x).is_file()
    ]

    head = f'*{index}/{total}* · {(p["title"] or "")[:80]}'

    if not photos:
        note = f'sem fotos válidas; produto salvo (código {pid})'

        _mark(
            qid,
            ATTENTION,
            note=note,
            batch_id=batch_id,
            product_id=pid,
        )

        _say(
            send,
            chat_id,
            f'⚠️ {head}\nNão encontrei fotos. Produto salvo com o código *{pid}*. '
            'Adicione fotos em Produtos para gerar os anúncios.'
        )

        return {
            'status': ATTENTION,
            'title': p['title'],
            'note': note,
        }

    captions = copywriter.generate_platform_captions(p)
    selected = {
        channel: captions[channel]
        for channel in cfg['channels']
    }

    all_ids = save_platform_drafts(
        pid,
        captions,
        channels=list(selected),
    )

    if not all_ids:
        raise RuntimeError('Nenhum anúncio foi criado para este produto.')

    # Confere todos os anúncios antes de liberar a publicação.
    marks = ','.join('?' * len(all_ids))

    publication_rows = query(
        f"SELECT id,status FROM publications WHERE id IN ({marks})",
        all_ids,
    )

    status_by_id = {
        item['id']: item['status']
        for item in publication_rows
    }

    if len(status_by_id) != len(all_ids):
        raise RuntimeError(
            'Não consegui localizar todas as publicações criadas.'
        )

    allowed = {
        'Rascunho',
        'Agendado',
        'Aguardando aprovação',
        'Aprovado',
    }

    blocked = {
        pub_id: status_by_id.get(pub_id)
        for pub_id in all_ids
        if status_by_id.get(pub_id) not in allowed
    }

    if blocked:
        raise RuntimeError(
            f'Existem publicações com status não elegível: {blocked}'
        )

    when = _scheduled_for(cfg, slot)

    # Liberação automática somente dos anúncios deste produto.
    for pub_id in all_ids:
        _, changed = execute(
            """
            UPDATE publications
            SET status='Aprovado',
                scheduled_at=?,
                error=NULL,
                claimed_at=NULL,
                approval_sent_at=NULL
            WHERE id=?
              AND status IN (
                  'Rascunho',
                  'Agendado',
                  'Aguardando aprovação',
                  'Aprovado'
              )
            """,
            (when, pub_id),
        )

        if changed != 1:
            raise RuntimeError(
                f'Não consegui liberar a publicação #{pub_id}.'
            )

    note = '; '.join(warnings)

    # Guarda todos os IDs, inclusive os anúncios que precisam de vídeo.
    _mark(
        qid,
        READY,
        note=note,
        batch_id=batch_id,
        product_id=pid,
        pub_ids=all_ids,
    )

    # Não envia prévia para aprovação.
    # O agendador fará a publicação automaticamente.

    return {
        'status': READY,
        'title': p['title'],
        'pubs': all_ids,
        'note': note,
    }



def _process_coupon_item(chat_id, row, index, total, cfg, batch_id, send, slot=0):
    """Importa um produto, cria anúncios associados ao cupom e libera os vídeos válidos."""
    from modules import coupon_ads
    from modules.db import save_coupon_publication
    from modules.images import join_images
    from modules.product_validation import validate_social_product

    qid, url, coupon_id = row['id'], row['url'], row['coupon_id']
    _mark(qid, RUNNING, batch_id=batch_id)
    coupon = get_coupon(coupon_id)
    usable, reason = coupon_ads.coupon_is_usable(coupon)
    if not usable:
        raise RuntimeError(reason or 'Cupom indisponível ou vencido.')

    existing = query("SELECT * FROM products WHERE ml_url=? AND status='Ativo' ORDER BY id DESC LIMIT 1", (url,))
    warnings = []
    if existing:
        pid = existing[0]['id']
        warnings.append(f'link já cadastrado (produto código {pid}); reaproveitei os dados')
    else:
        data = mercadolivre.fetch_product(url)
        title = (data.get('title') or '').strip()
        if not title:
            raise RuntimeError('não consegui ler o título do anúncio')
        found = data.get('images') or []
        paths = mercadolivre.download_images(found)
        if found and len(paths) < len(found):
            warnings.append(f'só {len(paths)} de {len(found)} fotos puderam ser baixadas')
        pid = save_product(dict(title=title, ml_url=url, price=data.get('price') or '',
                                category=data.get('category') or 'Outros', color=data.get('color') or '',
                                sizes=data.get('sizes') or '', description=data.get('description') or '',
                                images=join_images(paths)))

    p = product(pid)
    errors, _ = validate_social_product(p, BASE, BASE / 'data' / 'images')
    if errors:
        raise RuntimeError('Produto não está pronto para anúncio com cupom: ' + '; '.join(errors))

    channels = [ch for ch in cfg['channels'] if ch in coupon_ads.CHANNELS]
    if not channels:
        raise RuntimeError('Nenhum canal compatível com anúncios de cupom está selecionado. Use CANAIS 1,2,5 (Facebook, Instagram e YouTube).')

    captions, warning = coupon_ads.generate_coupon_captions(p, coupon, channels, mode='ia')
    if warning:
        warnings.append(warning)
    opts_json = json.dumps(coupon_ads.default_video_options(coupon), ensure_ascii=False)
    pub_ids = []
    for channel in channels:
        caption = coupon_ads.ensure_coupon_in_caption(captions.get(channel, ''), coupon, p)
        pub_id, action = save_coupon_publication(coupon_id, pid, channel, caption, opts_json)
        if action != 'ignorado':
            pub_ids.append(pub_id)

    if not pub_ids:
        raise RuntimeError('Este produto já possui anúncios deste cupom nos canais escolhidos; não dupliquei publicações já enviadas ou publicadas.')

    video_path, video_msg = coupon_ads.generate_group_video(coupon_id, pid)
    if not coupon_ads.valid_video(video_path):
        raise RuntimeError('O vídeo do cupom não passou na validação.')

    when = _scheduled_for(cfg, slot)
    ready_rows = query("SELECT id,media_path,status FROM publications WHERE coupon_id=? AND product_id=? "
                       "AND status IN ('Rascunho','Agendado','Falha') ORDER BY id", (coupon_id, pid))
    ready_ids = []
    for pub in ready_rows:
        if not coupon_ads.valid_video(pub.get('media_path')):
            continue
        _, changed = execute("UPDATE publications SET status='Aprovado',scheduled_at=?,error=NULL,claimed_at=NULL "
                             "WHERE id=? AND status IN ('Rascunho','Agendado','Falha')",
                             (when, pub['id']))
        if changed == 1:
            ready_ids.append(pub['id'])
    if not ready_ids:
        raise RuntimeError('O vídeo foi gerado, mas nenhuma publicação pôde ser liberada.')

    note = '; '.join(warnings + [video_msg])
    _mark(qid, READY, note=note, batch_id=batch_id, product_id=pid, pub_ids=ready_ids)
    _say(send, chat_id, f'✅ *{index}/{total}* · {p["title"][:75]}\n'
         f'Cupom: {coupon.get("code") or coupon.get("external_id") or coupon_id} · '
         f'{len(ready_ids)} anúncio(s) liberado(s): {_fmt_ids(ready_ids)}\n'
         f'Vídeo: pronto. {warning or ""}')
    return {'status': READY, 'title': p['title'], 'pubs': ready_ids, 'note': note}


def _final_summary(batch_id, results):
    ready = [r for r in results if r['status'] == READY]
    attention = [r for r in results if r['status'] == ATTENTION]
    failed = [r for r in results if r['status'] == FAILED]

    ids = sorted(i for r in ready for i in r['pubs'])

    lines = [
        '🏁 *Lote concluído!*',
        '',
        f'✅ Encaminhados para publicação automática: '
        f'*{len(ready)} produto(s), {len(ids)} anúncio(s)*',
    ]

    if attention:
        lines.append(f'⚠️ Precisam de atenção: *{len(attention)}*')
        lines += [
            f'   • {r["title"][:50]}: {r["note"]}'
            for r in attention[:10]
        ]

    if failed:
        lines.append(f'❌ Falharam: *{len(failed)}*')
        lines += [
            f'   • {r["title"][:50]}: {r["note"][:120]}'
            for r in failed[:10]
        ]

    if ids:
        lines += [
            '',
            '📌 Anúncios liberados:',
            _fmt_ids(ids),
            '',
            'As publicações serão enviadas automaticamente '
            'conforme os horários configurados.',
            'Os anúncios com vídeo serão publicados assim que '
            'o MP4 estiver pronto.',
        ]

    return '\n'.join(lines)


# ---------------------------------------------------------------- aprovação (um, vários ou tudo)
def _batch_pub_ids(chat_id):
    """IDs dos anúncios do último lote deste chat que ainda aguardam aprovação."""
    last = query('SELECT MAX(batch_id) b FROM whatsapp_queue WHERE chat_id=? AND pub_ids IS NOT NULL',
                 (chat_id,))[0]['b']
    if not last:
        return []
    ids = []
    for r in query('SELECT pub_ids FROM whatsapp_queue WHERE chat_id=? AND batch_id=? AND pub_ids IS NOT NULL '
                   'ORDER BY id', (chat_id, last)):
        ids += json.loads(r['pub_ids'])
    if not ids:
        return []
    marks = ','.join('?' * len(ids))
    waiting = {r['id'] for r in query(
        f"SELECT id FROM publications WHERE id IN ({marks}) AND status='Aguardando aprovação'", ids)}
    return [i for i in ids if i in waiting]


def handle_decision(chat_id, body, send):
    """APROVAR / REPROVAR / PUBLICAR com um ID, vários, intervalos ou TUDO. True se tratou a mensagem."""
    m = re.fullmatch(r'(APROVAR|REPROVAR|PUBLICAR)\s+(.+)', _norm(body))
    if not m:
        return False
    action, rest = m.group(1), m.group(2)

    t = re.fullmatch(r'TUDO(?: (?:MENOS|EXCETO|TIRANDO) (.+))?', rest)
    if t and action != 'PUBLICAR':
        excluded = set(parse_ids(t.group(1))) if t.group(1) else set()
        ids = [i for i in _batch_pub_ids(chat_id) if i not in excluded]
        if not ids:
            _say(send, chat_id, 'Não há anúncios do último lote aguardando aprovação.')
            return True
    elif re.fullmatch(r'[#\d\s,;E-]+', rest) and re.search(r'\d', rest):
        ids = parse_ids(rest)
    else:
        return False

    if len(ids) == 1:
        _decide_one(chat_id, action, ids[0], send)
        return True
    if action == 'PUBLICAR':  # publicar na hora é sempre um por vez
        for pub_id in ids:
            _decide_one(chat_id, action, pub_id, send)
        return True
    _decide_many(chat_id, action, ids, send)
    return True


def _decide_one(chat_id, action, pub_id, send):
    publication = publication_for_approval(pub_id)
    if not publication:
        _say(send, chat_id, f'Não encontrei a publicação #{pub_id}.')
    elif publication['status'] != 'Aguardando aprovação':
        _say(send, chat_id, f'A publicação #{pub_id} não está aguardando aprovação. Status atual: {publication["status"]}.')
    elif action == 'REPROVAR':
        _say(send, chat_id, f'❌ Publicação #{pub_id} reprovada. Ela não será publicada.' if reject_publication(pub_id)
             else f'Não foi possível reprovar a publicação #{pub_id}.')
    elif coupon_block_reason(pub_id):
        _say(send, chat_id, f'⚠️ Não aprovei a publicação #{pub_id}: {coupon_block_reason(pub_id)}')
    elif not approve_publication(pub_id):
        _say(send, chat_id, f'Não foi possível aprovar a publicação #{pub_id}.')
    elif action == 'APROVAR':
        _say(send, chat_id, f'✅ Publicação #{pub_id} aprovada! Ela será publicada conforme o agendamento.')
    else:
        _say(send, chat_id, f'⏳ Publicação #{pub_id} aprovada. Tentando publicar agora...')
        try:
            from modules.scheduler import publish_item
            ok, message = publish_item(pub_id)
            _say(send, chat_id, f'✅ Publicação #{pub_id} publicada com sucesso!\n{message}' if ok
                 else f'⚠️ Não foi possível confirmar a publicação #{pub_id}: {message}')
        except Exception as exc:
            logger.exception('Erro ao publicar imediatamente a publicação %s', pub_id)
            _say(send, chat_id, f'⚠️ Erro ao publicar #{pub_id}: {exc}')


def _decide_many(chat_id, action, ids, send):
    done, skipped = [], []
    for pub_id in ids:
        pub = publication_for_approval(pub_id)
        if not pub:
            skipped.append(f'#{pub_id} (não existe)')
        elif pub['status'] != 'Aguardando aprovação':
            skipped.append(f'#{pub_id} ({pub["status"]})')
        elif action != 'REPROVAR' and coupon_block_reason(pub_id):
            skipped.append(f'#{pub_id} ({coupon_block_reason(pub_id)})')
        elif (reject_publication(pub_id) if action == 'REPROVAR' else approve_publication(pub_id)):
            done.append(pub_id)
        else:
            skipped.append(f'#{pub_id} (falhou)')
    lines = []
    if done and action == 'REPROVAR':
        lines.append(f'❌ *{len(done)} reprovado(s):* {_fmt_ids(done)}\nNão serão publicados.')
    elif done:
        lines.append(f'✅ *{len(done)} aprovado(s):* {_fmt_ids(done)}')
        lines.append('Facebook, Instagram, WhatsApp e YouTube saem automaticamente após aprovação (no horário agendado ou em até 1 minuto). '
                     'TikTok permanece em *Agendar e publicar* no painel, para postagem assistida.')
    if skipped:
        lines.append('⏭️ Ignorados: ' + ', '.join(skipped))
    _say(send, chat_id, '\n\n'.join(lines) or 'Nada a fazer.')
