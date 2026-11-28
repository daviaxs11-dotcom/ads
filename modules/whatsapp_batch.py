"""Modo lote do WhatsApp: junte vários links, processe tudo de uma vez e aprove em massa.

Fluxo (tudo pelo chat pessoal do número conectado):
  1. Você envia links do Mercado Livre, quantos quiser. Eles só entram numa fila.
  2. Você envia  INICIAR PROGRAMA.  Só então o sistema olha um link por vez:
     importa o produto, gera os anúncios com IA e coloca cada um "Aguardando aprovação".
  3. Para cada produto ele devolve uma prévia (foto + textos com o ID de cada anúncio).
  4. Você decide em massa:  APROVAR TUDO · APROVAR TUDO MENOS 41 45 · APROVAR 41-45 · REPROVAR 44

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
    approve_publication, execute, product, publication_for_approval, query,
    reject_publication, request_publication_approval, save_platform_drafts,
    save_product, set_setting, setting,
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
    '▶️ *INICIAR PROGRAMA*: processa a fila, um link por vez, e devolve tudo para aprovação.\n'
    '📋 *FILA*: ver o que está esperando · *LIMPAR FILA*: esvaziar\n\n'
    '⚙️ *CANAIS 1,2,5*: escolher onde anunciar (1 Facebook, 2 Instagram, 3 TikTok, 4 WhatsApp, 5 YouTube)\n'
    '🗓️ *AGENDAR 25/11/2026 14:30*: horário do primeiro produto · *INTERVALO 30*: minutos entre produtos · '
    '*AGENDAR AGORA*: sem horário\n\n'
    '✅ *APROVAR TUDO* · *APROVAR TUDO MENOS 41 45* · *APROVAR 41-45* · *APROVAR 41 42*\n'
    '❌ *REPROVAR 44* · *REPROVAR TUDO*\n'
    '🚀 *PUBLICAR 41*: aprova e publica na hora um anúncio\n\n'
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
    """Coloca na fila os links do Mercado Livre da mensagem. True se havia algum."""
    ml, other = extract_links(body)
    if not ml:
        return False
    now = datetime.now().isoformat(timespec='seconds')
    added, duplicated = 0, 0
    for url in ml:
        dup = query("SELECT id FROM whatsapp_queue WHERE chat_id=? AND url=? AND status IN (?,?)",
                    (chat_id, url, QUEUED, RUNNING))
        if dup:
            duplicated += 1
            continue
        execute('INSERT INTO whatsapp_queue(chat_id,url,status,created_at,updated_at) VALUES(?,?,?,?,?)',
                (chat_id, url, QUEUED, now, now))
        added += 1
    waiting = query('SELECT COUNT(*) n FROM whatsapp_queue WHERE chat_id=? AND status=?', (chat_id, QUEUED))[0]['n']
    parts = []
    if added:
        parts.append(f'📥 {added} link(s) adicionado(s) à fila.' if added > 1 else '📥 Link adicionado à fila.')
    if duplicated:
        parts.append(f'↩️ {duplicated} já estava(m) na fila.')
    if other:
        parts.append(f'🚫 Ignorei {len(other)} link(s) que não são do Mercado Livre.')
    parts.append(f'*Na fila agora: {waiting}.*')
    if _state['running']:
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


# ---------------------------------------------------------------- comandos
def handle_command(chat_id, body, send):
    """Interpreta INICIAR PROGRAMA, FILA, CANAIS etc. True se a mensagem era um comando."""
    n = _norm(body)
    if not n:
        return False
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
def start_batch(chat_id, send):
    """Dispara o processamento em segundo plano. Devolve a thread (ou None)."""
    with _lock:
        if _state['running']:
            _say(send, chat_id, f'▶️ Já há um lote em andamento ({_state["done"]}/{_state["total"]}). '
                 'Aguarde terminar; os novos links ficam para o próximo.')
            return None
        # restos de uma execução interrompida (servidor reiniciado no meio)
        execute("UPDATE whatsapp_queue SET status=? WHERE chat_id=? AND status=?", (QUEUED, chat_id, RUNNING))
        rows = query('SELECT * FROM whatsapp_queue WHERE chat_id=? AND status=? ORDER BY id', (chat_id, QUEUED))
        if not rows:
            _say(send, chat_id, '📭 A fila está vazia. Envie links do Mercado Livre e depois *INICIAR PROGRAMA*.')
            return None
        batch_id = (query('SELECT COALESCE(MAX(batch_id),0)+1 n FROM whatsapp_queue')[0]['n'])
        _state.update(running=True, done=0, total=len(rows))
    thread = threading.Thread(target=_run_batch, args=(chat_id, batch_id, rows, send), daemon=True,
                              name='whatsapp-batch')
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
        _say(send, chat_id, f'▶️ *Programa iniciado!* Vou olhar {len(rows)} link(s), um por vez, e mandar cada '
             f'prévia aqui. Nada será publicado sem a sua aprovação.\n\n{config_text(cfg)}')
        for i, row in enumerate(rows):
            try:
                slot = sum(1 for r in results if r['status'] == READY)  # só produtos prontos ocupam horário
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


def _process_item(chat_id, row, index, total, cfg, batch_id, send, slot=0):
    qid, url = row['id'], row['url']
    _mark(qid, RUNNING, batch_id=batch_id)
    warnings = []

    existing = query("SELECT * FROM products WHERE ml_url=? AND status='Ativo' ORDER BY id DESC LIMIT 1", (url,))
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
        pid = save_product(dict(
            title=title, ml_url=url, price=data.get('price') or '', category=data.get('category') or 'Outros',
            color=data.get('color') or '', sizes=data.get('sizes') or '',
            description=data.get('description') or '', images=join_images(paths)))
    p = product(pid)

    if not p.get('price'):
        warnings.append('sem preço')
    if not (p.get('description') or '').strip():
        warnings.append('sem descrição')
    photos = [x for x in split_images(p.get('images')) if Path(x).is_file()]
    head = f'*{index}/{total}* · {(p["title"] or "")[:80]}'
    if not photos:
        note = f'sem fotos válidas; produto salvo (código {pid})'
        _mark(qid, ATTENTION, note=note, batch_id=batch_id, product_id=pid)
        _say(send, chat_id, f'⚠️ {head}\nNão encontrei fotos, então não gerei anúncios. Produto salvo com o código *{pid}*: '
             'adicione fotos em *Produtos* e gere os anúncios no painel.')
        return {'status': ATTENTION, 'title': p['title'], 'note': note}

    captions = copywriter.generate_platform_captions(p)
    selected = {c: captions[c] for c in cfg['channels']}
    pub_ids = save_platform_drafts(pid, selected)
    when = _scheduled_for(cfg, slot)
    ready = []
    for channel, pub_id in zip(selected, pub_ids):
        if request_publication_approval(pub_id, when):
            ready.append((pub_id, channel, selected[channel]))
    if not ready:
        raise RuntimeError('os anúncios foram gerados, mas não consegui colocá-los na fila de aprovação')

    note = '; '.join(warnings)
    _mark(qid, READY, note=note, batch_id=batch_id, product_id=pid, pub_ids=[r[0] for r in ready])
    _send_review(chat_id, index, total, p, photos[0], ready, warnings, when, send)
    return {'status': READY, 'title': p['title'], 'pubs': [r[0] for r in ready], 'note': note}


def _send_review(chat_id, index, total, p, photo, ready, warnings, when, send):
    """Uma prévia por produto: foto com resumo + textos de cada canal com o ID para aprovar."""
    head = (f'📦 *{index}/{total}* · {(p["title"] or "")[:80]}\n'
            f'{p.get("price") or "Preço não informado"} · {p.get("category") or "Sem categoria"}')
    if warnings:
        head += '\n⚠️ ' + '; '.join(warnings)
    if when:
        head += '\n🗓️ Publicação: ' + datetime.fromisoformat(when).strftime('%d/%m/%Y %H:%M')
    try:
        waha.send_offer(head[:1000], photo, chat_id=chat_id)
    except Exception:
        logger.exception('Não consegui enviar a foto da prévia; seguindo só com texto')
        _say(send, chat_id, head)

    blocks = [f'*#{pub_id} · {CHANNEL_LABEL.get(ch, ch)}*\n{text}' for pub_id, ch, text in ready]
    ids = ' '.join(str(r[0]) for r in ready)
    blocks.append(f'✅ Aprovar este produto: *APROVAR {ids}*\n❌ Reprovar: *REPROVAR {ids}*')
    chunk = ''
    for block in blocks:
        if chunk and len(chunk) + len(block) > 3500:
            _say(send, chat_id, chunk)
            chunk = ''
        chunk += ('\n\n──────────\n\n' if chunk else '') + block
    if chunk:
        _say(send, chat_id, chunk)


def _final_summary(batch_id, results):
    ready = [r for r in results if r['status'] == READY]
    attention = [r for r in results if r['status'] == ATTENTION]
    failed = [r for r in results if r['status'] == FAILED]
    ids = sorted(i for r in ready for i in r['pubs'])
    lines = ['🏁 *Lote concluído!*', '',
             f'✅ Prontos para aprovar: *{len(ready)}* produto(s), *{len(ids)}* anúncio(s)']
    if attention:
        lines.append(f'⚠️ Precisam de atenção: *{len(attention)}*')
        lines += [f'   • {r["title"][:50]}: {r["note"]}' for r in attention[:10]]
    if failed:
        lines.append(f'❌ Falharam: *{len(failed)}* (envie o link de novo para tentar outra vez)')
        lines += [f'   • {r["title"][:50]}: {r["note"][:120]}' for r in failed[:10]]
    if ids:
        lines += ['', '*Aprovação em massa:*',
                  '✅ *APROVAR TUDO*',
                  (f'✅ *APROVAR TUDO MENOS {ids[0]} {ids[1]}* (aprova o resto)' if len(ids) > 1
                   else f'✅ *APROVAR {ids[0]}*'),
                  f'✅ *APROVAR {ids[0]}-{ids[-1]}* (um intervalo)' if len(ids) > 1 else '',
                  f'❌ *REPROVAR {ids[0]}* · *REPROVAR TUDO*',
                  '', 'Anúncios do lote: ' + _fmt_ids(ids)]
    lines = [x for i, x in enumerate(lines) if x != '' or (i > 0 and lines[i - 1] != '')]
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
