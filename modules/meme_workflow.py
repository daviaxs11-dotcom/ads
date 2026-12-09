"""Programa MEME: o mesmo lote de produtos, mas dentro de um vídeo baixado da internet.

Fluxo (tudo pelo chat pessoal do WhatsApp):
  1. Você envia os links do Mercado Livre como sempre (eles entram na fila comum).
  2. Você envia  INICIAR PROGRAMA MEME  em vez de  INICIAR PROGRAMA.
  3. O programa pede o link do vídeo, baixa (yt-dlp) e devolve título, duração e tamanho.
  4. Ele pergunta em qual minuto entra o anúncio de 20 s. Você responde (2, 2:30, 1min30, fim...).
  5. Para cada produto do lote: gera o anúncio de 20 s, insere no vídeo baixado, cria os textos
     e manda uma PRÉVIA para aprovação. Nada é publicado antes de você aprovar.
  6. APROVAR / REPROVAR funcionam como no lote comum; depois disso o agendador publica normalmente.

O anúncio de 20 s é sempre a ABERTURA de um vídeo novo do produto, gerado com o preço logo no início
e sem trilha. Ele COBRE a imagem do meme por 20 s a partir do minuto escolhido, e o ÁUDIO ORIGINAL DO
MEME CONTINUA TOCANDO sem corte durante o anúncio. Se o meme acabar antes de o anúncio terminar (pouco
vídeo depois do minuto escolhido), o resto do anúncio segue SEM ÁUDIO. Depois do anúncio o vídeo TERMINA:
o final é meme (até o minuto escolhido) + anúncio de 20 s, e o resto do meme é descartado.
Este módulo não conhece o WAHA para texto: quem chama passa `send(chat_id, texto)`.
"""
import json
import logging
import re
import shutil
import subprocess
import threading
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path

from modules import bio_link, copywriter, waha
from modules.db import BASE, conn, execute, product, query, save_platform_drafts, set_setting, setting
from modules.images import split_images

logger = logging.getLogger('vitrine_meme_workflow')

AD_SECONDS = 20.0                     # duração padrão do anúncio (vídeo do produto: 15 a 30 s)
MAX_MEME_MINUTES = 60                 # limite do vídeo baixado (evita downloads gigantes)
STATE_TTL = 2 * 3600                  # conversa pendente expira em 2 h
SEND_LIMIT = 14 * 1024 * 1024         # acima disso o WhatsApp recusa: manda só um trecho de prévia
PREVIEW_BEFORE = 4.0
VIDEO_DIR = (BASE / 'data' / 'videos').resolve()
MEME_DIR = VIDEO_DIR / 'meme'         # dentro de data/videos: passa nas validações do agendador

_flow_lock = threading.Lock()

# Codificação única para todos os trechos: mesmos parâmetros => a junção final é só cópia (rápida).
_ENCODE = ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '23', '-pix_fmt', 'yuv420p', '-r', '30',
           '-c:a', 'aac', '-b:a', '128k', '-ar', '44100', '-ac', '2', '-movflags', '+faststart']
_CANCEL = {'CANCELAR PROGRAMA MEME', 'CANCELAR MEME', 'PARAR PROGRAMA MEME', 'CANCELAR O PROGRAMA MEME'}


# ---------------------------------------------------------------- utilidades
def _norm(text):
    from modules.whatsapp_batch import _norm as norm
    return norm(text)


def _say(send, chat_id, text):
    try:
        send(chat_id, text)
    except Exception:
        logger.exception('Falha ao enviar mensagem do programa meme ao WhatsApp')


def fmt_time(seconds):
    s = int(round(max(0.0, float(seconds))))
    h, rest = divmod(s, 3600)
    m, sec = divmod(rest, 60)
    return f'{h}:{m:02d}:{sec:02d}' if h else f'{m}:{sec:02d}'


def fmt_size(num_bytes):
    return f'{num_bytes / 1024 / 1024:.1f} MB'


def parse_time(text, duration=None):
    """Interpreta o minuto informado no WhatsApp e devolve segundos.

    Aceita: 2 · 2:30 · 1:05:00 · 2min · 1min30 · 1m30s · 1,5 · 90s · inicio · fim.
    Número solto = minutos (a pergunta é "em qual minuto"). Levanta ValueError com a mensagem.
    """
    n = _norm(text)
    n = re.sub(r'\b(NO|NA|AOS|AO|EM|NOS|PARA|VIDEO)\b', ' ', n)
    n = re.sub(r'\s+', ' ', n).strip()
    n = re.sub(r'^MINUTOS?\s+(?=\d)', '', n)
    seconds = None
    if n in ('FIM', 'FINAL', 'O FIM', 'O FINAL'):
        if not duration:
            raise ValueError('Ainda não sei a duração do vídeo.')
        return float(duration)
    if n in ('INICIO', 'COMECO', 'O INICIO', 'O COMECO'):
        return 0.0
    m = re.fullmatch(r'(\d{1,2}):(\d{2})(?::(\d{2}))?', n)
    if m:
        a, b, c = int(m.group(1)), int(m.group(2)), m.group(3)
        if b > 59 or (c is not None and int(c) > 59):
            raise ValueError('Tempo inválido. Use minutos:segundos, por exemplo 2:30.')
        seconds = float(a * 3600 + b * 60 + int(c) if c is not None else a * 60 + b)
    if seconds is None:
        m = re.fullmatch(r'(\d+(?:[.,]\d+)?)\s*(?:MINUTOS?|MIN|M)\s*(?:E\s*)?(?:(\d{1,2})\s*(?:SEGUNDOS?|SEG|S)?)?', n)
        if m:
            seconds = float(m.group(1).replace(',', '.')) * 60 + (int(m.group(2)) if m.group(2) else 0)
    if seconds is None:
        m = re.fullmatch(r'(\d+(?:[.,]\d+)?)\s*(?:SEGUNDOS?|SEG|S)', n)
        if m:
            seconds = float(m.group(1).replace(',', '.'))
    if seconds is None:
        m = re.fullmatch(r'(\d+(?:[.,]\d+)?)', n)
        if m:
            seconds = float(m.group(1).replace(',', '.')) * 60
    if seconds is None:
        raise ValueError('Não entendi o minuto. Exemplos: *2*, *2:30*, *1min30*, *90s* ou *fim*.')
    seconds = round(seconds, 1)
    if duration is not None and seconds > duration + 0.5:
        raise ValueError(f'O vídeo tem só {fmt_time(duration)}. Informe um momento dentro dele.')
    return min(seconds, float(duration)) if duration else seconds


_TIME_WORDS = {'MIN', 'MINUTO', 'MINUTOS', 'M', 'S', 'SEG', 'SEGUNDO', 'SEGUNDOS', 'E', 'NO', 'NA', 'AOS', 'AO',
               'EM', 'NOS', 'PARA', 'VIDEO', 'FIM', 'FINAL', 'O', 'INICIO', 'COMECO'}


def _looks_like_time(text):
    """True se a mensagem parece uma tentativa de informar o momento (e não outro comando)."""
    n = _norm(text)
    if not n or not re.fullmatch(r'[0-9:.,A-Z ]+', n):
        return False
    # "2MIN30S" cola letras e números: separa antes de conferir as palavras
    words = re.findall(r'[A-Z]+', re.sub(r'(?<=\d)(?=[A-Z])|(?<=[A-Z])(?=\d)', ' ', n))
    if not all(w in _TIME_WORDS for w in words):
        return False
    return bool(re.search(r'\d', n)) or any(w in ('FIM', 'FINAL', 'INICIO', 'COMECO') for w in words)


# ---------------------------------------------------------------- ffmpeg
def _run(cmd, timeout=1800):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if r.returncode:
        raise RuntimeError('FFmpeg falhou: ' + (r.stderr or 'erro desconhecido')[-600:])
    return r


def probe(path):
    out = subprocess.check_output(['ffprobe', '-v', 'error', '-of', 'json', '-show_streams', '-show_format',
                                   str(path)], timeout=60)
    d = json.loads(out)
    video = next((s for s in d['streams'] if s.get('codec_type') == 'video'), None)
    if not video:
        raise RuntimeError('O arquivo não tem imagem de vídeo.')
    duration = float(d['format'].get('duration') or video.get('duration') or 0)
    if duration <= 0:
        raise RuntimeError('Não consegui ler a duração do vídeo.')
    return {'duration': duration, 'width': int(video['width']), 'height': int(video['height']),
            'audio': any(s.get('codec_type') == 'audio' for s in d['streams']),
            'size': Path(path).stat().st_size}


def _segment(src, start, dur, w, h, out, has_audio):
    """Recorta [start, start+dur] do vídeo, ajustado ao quadro WxH (barras se a proporção diferir)."""
    vf = (f'scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,'
          'setsar=1,fps=30,format=yuv420p')
    cmd = ['ffmpeg', '-y', '-v', 'error', '-ss', f'{start:.3f}', '-t', f'{dur:.3f}', '-i', str(src)]
    if has_audio:
        cmd += ['-vf', vf, '-af', 'aresample=44100,aformat=channel_layouts=stereo,apad',
                '-map', '0:v:0', '-map', '0:a:0']
    else:
        cmd += ['-f', 'lavfi', '-t', f'{dur:.3f}', '-i', 'anullsrc=r=44100:cl=stereo', '-vf', vf,
                '-map', '0:v:0', '-map', '1:a:0']
    _run(cmd + _ENCODE + ['-t', f'{dur:.3f}', str(out)])
    return Path(out)


def prepare_meme(src, minute, workdir):
    """Codifica UMA vez o trecho do meme que vem ANTES do anúncio (o vídeo termina no anúncio).

    O anúncio sempre tem `AD_SECONDS` e começa exatamente no minuto pedido: a imagem vem do anúncio e o
    áudio, do próprio meme (ver make_ad_clip). Tudo o que viria depois é descartado. Se o meme acabar antes
    de o anúncio terminar, o final do anúncio fica sem áudio (`audio_s` = segundos com áudio do meme).
    """
    info = probe(src)
    w, h = info['width'] // 2 * 2, info['height'] // 2 * 2
    minute = min(max(0.0, float(minute)), info['duration'])
    work = Path(workdir)
    work.mkdir(parents=True, exist_ok=True)
    head = None
    if minute > 0.05:
        head = _segment(src, 0, minute, w, h, work / 'head.mp4', info['audio'])
    audio_s = min(AD_SECONDS, max(0.0, info['duration'] - minute)) if info['audio'] else 0.0
    return {'head': head, 'w': w, 'h': h, 'minute': round(minute, 2), 'duration': info['duration'],
            'src': str(src), 'audio': info['audio'], 'ad_len': round(AD_SECONDS, 2), 'audio_s': round(audio_s, 2)}


def make_ad_clip(src, prepared, out, offset=0.0):
    """Anúncio de `prepared['ad_len']` s: imagem do vídeo do produto + ÁUDIO ORIGINAL DO MEME.

    A imagem sai de `src` (vídeo do produto, a partir de `offset`) no quadro WxH do meme; vertical dentro de
    vídeo horizontal (ou o contrário) usa fundo desfocado em vez de barras pretas. O áudio é o do meme na
    mesma janela de tempo, então o som segue contínuo por baixo do anúncio. Quando o meme acaba antes do
    anúncio (ou não tem áudio), o restante do anúncio fica sem áudio.
    """
    w, h = prepared['w'], prepared['h']
    seconds = prepared['ad_len']
    info = probe(src)
    offset = min(max(0.0, offset), max(0.0, info['duration'] - 0.5))
    if info['duration'] - offset < seconds - 0.05:
        raise RuntimeError('O vídeo do produto é curto demais para cobrir o anúncio.')
    same_shape = abs(info['width'] / info['height'] - w / h) < 0.02
    if same_shape:
        graph = f'[0:v:0]scale={w}:{h},setsar=1,fps=30,format=yuv420p[v]'
    else:
        graph = (f'[0:v:0]split=2[a][b];'
                 f'[a]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},boxblur=20:5[bg];'
                 f'[b]scale={w}:{h}:force_original_aspect_ratio=decrease[fg];'
                 f'[bg][fg]overlay=(main_w-overlay_w)/2:(main_h-overlay_h)/2,setsar=1,fps=30,format=yuv420p[v]')
    cmd = ['ffmpeg', '-y', '-v', 'error', '-ss', f'{offset:.3f}', '-t', f'{seconds:.3f}', '-i', str(src)]
    if prepared['audio'] and prepared['audio_s'] > 0.05:
        cmd += ['-ss', f'{prepared["minute"]:.3f}', '-t', f'{prepared["audio_s"]:.3f}', '-i', prepared['src']]
        graph += ';[1:a:0]aresample=44100,aformat=channel_layouts=stereo,apad[a]'
        audio_map = '[a]'
    else:
        cmd += ['-f', 'lavfi', '-t', f'{seconds:.3f}', '-i', 'anullsrc=r=44100:cl=stereo']
        audio_map = '1:a:0'
    cmd += ['-filter_complex', graph, '-map', '[v]', '-map', audio_map]
    _run(cmd + _ENCODE + ['-t', f'{seconds:.3f}', str(out)])
    return Path(out), seconds


def compose(prepared, ad_clip, out):
    """meme até o anúncio + anúncio, por cópia (sem recodificar). O vídeo termina no anúncio."""
    parts = [p for p in (prepared['head'], ad_clip) if p]
    listing = Path(out).with_suffix('.txt')
    listing.write_text(''.join("file '{}'\n".format(str(Path(p).resolve()).replace("'", "'\\''"))
                               for p in parts), 'utf-8')
    try:
        _run(['ffmpeg', '-y', '-v', 'error', '-f', 'concat', '-safe', '0', '-i', str(listing),
              '-c', 'copy', '-movflags', '+faststart', str(out)], timeout=900)
    finally:
        listing.unlink(missing_ok=True)
    expected = sum(probe(p)['duration'] for p in parts)
    final = probe(out)
    if abs(final['duration'] - expected) > 1.5:
        raise RuntimeError(f'A junção ficou com {final["duration"]:.1f}s; o esperado era {expected:.1f}s.')
    return final


def make_preview(final, minute, ad_seconds, out):
    """Trecho curto e leve (segundos antes do anúncio + o anúncio), se o vídeo completo for grande demais."""
    start = max(0.0, minute - PREVIEW_BEFORE)
    length = (minute - start) + ad_seconds
    _run(['ffmpeg', '-y', '-v', 'error', '-ss', f'{start:.3f}', '-t', f'{length:.3f}', '-i', str(final),
          '-vf', "scale=-2:'min(480,ih)'", '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '28',
          '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '96k', '-movflags', '+faststart', str(out)])
    return Path(out)


# ---------------------------------------------------------------- download (yt-dlp)
def _ydl_base():
    import os
    opts = {'quiet': True, 'noprogress': True, 'socket_timeout': 20}
    deno = shutil.which('deno') or str(Path.home() / '.deno/bin/deno')
    if os.path.isfile(deno):
        opts['js_runtimes'] = {'deno': {'path': deno}}
    return opts


def download_video(url, dest_dir):
    """Baixa o vídeo (até 720p) em MP4. Devolve dict com caminho, título e dados técnicos."""
    try:
        import yt_dlp
    except ImportError:
        raise RuntimeError('Falta instalar o yt-dlp: pip install yt-dlp') from None
    dest = Path(dest_dir)
    dest.mkdir(parents=True, exist_ok=True)
    opts = {**_ydl_base(), 'format': 'bv*[height<=720]+ba/b[height<=720]/b', 'merge_output_format': 'mp4',
            'noplaylist': True, 'outtmpl': str(dest / '%(id)s.%(ext)s')}
    with yt_dlp.YoutubeDL(opts) as ydl:
        meta = ydl.extract_info(url, download=False)
        length = meta.get('duration') or 0
        if length and length > MAX_MEME_MINUTES * 60:
            raise RuntimeError(f'O vídeo tem {fmt_time(length)}; o limite é {MAX_MEME_MINUTES} minutos.')
        done = ydl.extract_info(url, download=True)
        path = Path((done.get('requested_downloads') or [{}])[0].get('filepath') or '')
    if not path.is_file():
        raise RuntimeError('O download terminou, mas o arquivo não foi encontrado.')
    info = probe(path)
    if info['duration'] > MAX_MEME_MINUTES * 60:
        raise RuntimeError(f'O vídeo tem {fmt_time(info["duration"])}; o limite é {MAX_MEME_MINUTES} minutos.')
    return {'path': str(path), 'title': str(done.get('title') or path.stem)[:120], 'url': url, **info}


# ---------------------------------------------------------------- estado da conversa
def _state_key(chat_id):
    return 'whatsapp_meme_flow:' + str(chat_id)


def _get_state(chat_id):
    raw = setting(_state_key(chat_id), '')
    try:
        state = json.loads(raw) if raw else None
    except (TypeError, ValueError):
        state = None
    if not isinstance(state, dict):
        return None
    if time.time() - state.get('at', 0) > STATE_TTL:
        _set_state(chat_id, None)
        return None
    return state


def _set_state(chat_id, state):
    if state:
        state['at'] = time.time()
    set_setting(_state_key(chat_id), json.dumps(state, ensure_ascii=False) if state else '')


# ---------------------------------------------------------------- conversa (WhatsApp)
def start(chat_id, send):
    """INICIAR PROGRAMA MEME: confere a fila e pede o link do vídeo."""
    from modules import whatsapp_batch as wb
    waiting = query('SELECT COUNT(*) n FROM whatsapp_queue WHERE chat_id=? AND coupon_id IS NULL AND status=?',
                    (chat_id, wb.QUEUED))[0]['n']
    if not waiting:
        _say(send, chat_id, '📭 Não há produtos na fila. Envie os links do Mercado Livre e depois '
             '*INICIAR PROGRAMA MEME*.')
        return
    if wb._state['running']:
        _say(send, chat_id, f'▶️ Já há um lote em andamento ({wb._state["done"]}/{wb._state["total"]}). '
             'Aguarde terminar para iniciar o programa meme.')
        return
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
        _say(send, chat_id, '⚠️ O FFmpeg não está instalado neste computador; o programa meme precisa dele.')
        return
    try:
        import yt_dlp  # noqa: F401
    except ImportError:
        _say(send, chat_id, '⚠️ Falta instalar o yt-dlp (*pip install yt-dlp*) para baixar o vídeo.')
        return
    with _flow_lock:
        _set_state(chat_id, {'step': 'await_link'})
    _say(send, chat_id, f'🎬 *Programa MEME* — {waiting} produto(s) na fila.\n\n'
         'Envie o *link do vídeo* (YouTube ou outro site). Eu baixo e pergunto em qual minuto entra o '
         f'anúncio de {int(AD_SECONDS)}s.\n\nPara desistir: *CANCELAR PROGRAMA MEME*.')


def handle_reply(chat_id, body, send):
    """Consome o link do vídeo e o minuto do anúncio. False se a mensagem não é do programa meme."""
    state = _get_state(chat_id)
    if _norm(body) in _CANCEL:
        with _flow_lock:
            _set_state(chat_id, None)
        _say(send, chat_id, '🧹 Programa meme cancelado. Os links continuam na fila.' if state
             else 'Não há programa meme aguardando resposta.')
        return True
    if not state:
        return False
    step = state.get('step')
    if step == 'await_link':
        return _on_link(chat_id, body, send)
    if step == 'downloading':
        if re.search(r'https?://', body or ''):
            _say(send, chat_id, '⏳ Ainda estou baixando o vídeo. Aguarde a confirmação.')
            return True
        return False
    if step == 'await_minute':
        return _on_minute(chat_id, body, send, state)
    return False


def _on_link(chat_id, body, send):
    from modules import whatsapp_batch as wb
    ml, other = wb.extract_links(body)
    if ml or not other:        # link do Mercado Livre continua indo para a fila; sem link, não é comigo
        return False
    with _flow_lock:
        state = _get_state(chat_id)
        if not state or state.get('step') != 'await_link':
            return True
        _set_state(chat_id, {'step': 'downloading'})
    url = other[0]
    _say(send, chat_id, '⬇️ Baixando o vídeo, isso pode levar alguns minutos...'
         + ('\n(Usei só o primeiro link da mensagem.)' if len(other) > 1 else ''))
    try:
        video = download_video(url, MEME_DIR / 'downloads')
    except Exception as exc:
        logger.exception('Falha ao baixar %s', url)
        with _flow_lock:
            _set_state(chat_id, {'step': 'await_link'})
        _say(send, chat_id, f'❌ Não consegui baixar esse vídeo: {str(exc)[:300]}\n\n'
             'Envie outro link ou *CANCELAR PROGRAMA MEME*.')
        return True
    with _flow_lock:
        _set_state(chat_id, {'step': 'await_minute', 'video': video})
    shape = 'vertical' if video['height'] > video['width'] else 'horizontal'
    _say(send, chat_id, f'✅ *Vídeo baixado!*\n*{video["title"]}*\n'
         f'Duração: {fmt_time(video["duration"])} · {video["width"]}x{video["height"]} ({shape}) · '
         f'{fmt_size(video["size"])}')
    if video['size'] <= SEND_LIMIT:
        try:
            waha.send_video(chat_id, video['path'], 'Vídeo baixado')
        except Exception:
            logger.exception('Não consegui devolver o vídeo baixado ao WhatsApp')
    _say(send, chat_id, f'⏱️ *Em qual minuto devo adicionar o anúncio de {int(AD_SECONDS)}s?*\n'
         'Exemplos: *2*, *2:30*, *1min30*, *90s*, *inicio* ou *fim*.\n'
         f'(O anúncio cobre a imagem por {int(AD_SECONDS)}s com o áudio do vídeo e o vídeo termina logo depois dele. '
         'Se o vídeo acabar antes, o resto do anúncio segue sem áudio.)')
    return True


def _on_minute(chat_id, body, send, state):
    from modules import whatsapp_batch as wb
    video = state.get('video') or {}
    try:
        seconds = parse_time(body, video.get('duration'))
    except ValueError as exc:
        if _looks_like_time(body):
            _say(send, chat_id, f'⚠️ {exc}')
            return True
        return False
    meme = {'path': video['path'], 'title': video.get('title', ''), 'seconds': seconds,
            'duration': video['duration']}
    _say(send, chat_id, f'✅ Anúncio de {int(AD_SECONDS)}s no minuto *{fmt_time(seconds)}* '
         f'de *{video.get("title", "")[:60]}*.')
    thread = wb.start_batch(chat_id, send, meme=meme)
    if thread is not None:
        with _flow_lock:
            _set_state(chat_id, None)
    return True


# ---------------------------------------------------------------- vídeo do produto (anúncio de 20 s)
def _generate_product_video(p, caption):
    """Gera o anúncio do produto sem trilha sonora; o meme mantém seu áudio original."""
    from modules.video_generator import generate_product_video
    return generate_product_video(product=p, caption=caption or p.get('title') or 'Confira este produto',
                                  duration=max(15, min(30, int(round(AD_SECONDS)))), template_id='editorial', music_path=None, price_first=True)


# ---------------------------------------------------------------- lote
def run_batch(chat_id, batch_id, rows, send, meme):
    """Executa o lote do programa meme em segundo plano (chamado por whatsapp_batch.start_batch)."""
    from modules import whatsapp_batch as wb
    cfg = wb.get_config()
    work = MEME_DIR / 'work' / f'lote{batch_id}'
    results = []
    try:
        _say(send, chat_id, f'🎬 *Programa MEME iniciado!* {len(rows)} produto(s), um por vez.\n'
             f'Vídeo: {meme["title"][:70]} · anúncio de {int(AD_SECONDS)}s no minuto {fmt_time(meme["seconds"])}.\n'
             'Cada produto chega com uma prévia; *nada é publicado antes da sua aprovação*.\n\n'
             f'{wb.config_text(cfg)}\n\n🛠️ Preparando o vídeo base...')
        prepared = prepare_meme(meme['path'], meme['seconds'], work)
        if prepared['audio_s'] < prepared['ad_len'] - 0.5 and prepared['audio']:
            _say(send, chat_id, f'ℹ️ O vídeo acaba {fmt_time(prepared["audio_s"])} depois de '
                 f'{fmt_time(prepared["minute"])}: o resto do anúncio de {int(AD_SECONDS)}s segue sem áudio.')
        for i, row in enumerate(rows):
            try:
                slot = sum(1 for r in results if r['status'] == wb.READY)
                result = _process_item(chat_id, row, i + 1, len(rows), cfg, batch_id, send, slot, prepared, work)
            except Exception as exc:  # um link com problema não pára o lote
                logger.exception('Erro no programa meme ao processar %s', row['url'])
                note = str(exc)[:300] or exc.__class__.__name__
                wb._mark(row['id'], wb.FAILED, note=note, batch_id=batch_id)
                result = {'status': wb.FAILED, 'title': row['url'][:60], 'note': note}
                _say(send, chat_id, f'❌ *{i + 1}/{len(rows)}* Não consegui processar:\n{row["url"][:90]}\n'
                     f'Motivo: {note}')
            results.append(result)
            with wb._lock:
                wb._state['done'] = i + 1
        _say(send, chat_id, _final_summary(results))
    except Exception as exc:
        logger.exception('Erro inesperado no programa meme (lote %s)', batch_id)
        _say(send, chat_id, f'⚠️ O programa meme foi interrompido: {str(exc)[:250]}\n'
             'Os links não processados continuam na fila.')
    finally:
        with wb._lock:
            wb._state['running'] = False
        shutil.rmtree(work, ignore_errors=True)


_HOLDABLE = ('Rascunho', 'Agendado', 'Falha', 'Aguardando aprovação')


def _process_item(chat_id, row, index, total, cfg, batch_id, send, slot, prepared, work):
    from modules import whatsapp_batch as wb
    qid, url = row['id'], row['url']
    wb._mark(qid, wb.RUNNING, batch_id=batch_id)
    pid, warnings = wb.import_product(url)
    p = product(pid)
    if not p.get('price'):
        warnings.append('sem preço')
    if not (p.get('description') or '').strip():
        warnings.append('sem descrição')
    head = f'*{index}/{total}* · {(p["title"] or "")[:80]}'
    photos = [x for x in split_images(p.get('images')) if Path(x).is_file()]
    if not photos:
        note = f'sem fotos válidas; produto salvo (código {pid})'
        wb._mark(qid, wb.ATTENTION, note=note, batch_id=batch_id, product_id=pid)
        _say(send, chat_id, f'⚠️ {head}\nNão encontrei fotos. Produto salvo com o código *{pid}*. '
             'Adicione fotos em Produtos para gerar os anúncios.')
        return {'status': wb.ATTENTION, 'title': p['title'], 'note': note}

    # textos e rascunhos, igual ao lote comum
    captions = copywriter.generate_platform_captions(p)
    selected = {channel: captions[channel] for channel in cfg['channels']}
    all_ids = save_platform_drafts(pid, captions, channels=list(selected))
    if not all_ids:
        raise RuntimeError('Nenhum anúncio foi criado para este produto.')
    marks = ','.join('?' * len(all_ids))
    status_by_id = {r['id']: r['status'] for r in query(
        f'SELECT id,status FROM publications WHERE id IN ({marks})', all_ids)}
    if len(status_by_id) != len(all_ids):
        raise RuntimeError('Não consegui localizar todas as publicações criadas.')
    blocked = {i: s for i, s in status_by_id.items() if s not in _HOLDABLE}
    if blocked:
        raise RuntimeError('Este produto já tem anúncios liberados ou publicados; não criei outro vídeo: '
                           + ', '.join(f'#{i} ({s})' for i, s in blocked.items()))
    # marca ANTES de qualquer demora: o video_worker ignora anúncios do programa meme
    execute(f"UPDATE publications SET workflow='meme' WHERE id IN ({marks})", tuple(all_ids))
    final_path = None
    try:
        # anúncio (AD_SECONDS) a partir do vídeo do produto
        # Gera um vídeo novo para garantir que o preço apareça na abertura.
        # Vídeos antigos podem ter o preço apenas no encerramento.
        _say(send, chat_id, f'🎞️ {head}\nGerando o vídeo do produto com preço na abertura...')
        source = _generate_product_video(p, next(iter(selected.values()), ''))
        pdir = Path(work) / f'p{pid}'
        pdir.mkdir(parents=True, exist_ok=True)
        # No Programa MEME, o trecho comercial é sempre a abertura do vídeo:
        # o preço aparece nos primeiros segundos, nunca em um trecho final.
        offset = 0.0
        ad_clip, ad_seconds = make_ad_clip(source, prepared, pdir / 'ad.mp4', offset)

        MEME_DIR.mkdir(parents=True, exist_ok=True)
        final_path = MEME_DIR / f'meme_{batch_id}_{pid}_{int(time.time())}.mp4'
        final = compose(prepared, ad_clip, final_path)

        # segura todos os anúncios do produto até a aprovação; o vídeo vai nos anúncios de vídeo
        when = wb._scheduled_for(cfg, slot)
        now = datetime.now().isoformat(timespec='seconds')
        hold = (f"UPDATE publications SET status='Aguardando aprovação',scheduled_at=?,error=NULL,claimed_at=NULL,"
                f"approval_sent_at=?,workflow='meme',"
                f"media_path=CASE WHEN media_type='video' THEN ? ELSE media_path END "
                f"WHERE id=? AND status IN ({','.join('?' * len(_HOLDABLE))})")
        with closing(conn()) as c, c:          # tudo ou nada: sem anúncio meio retido
            for pub_id in all_ids:
                if c.execute(hold, (when, now, str(final_path), pub_id, *_HOLDABLE)).rowcount != 1:
                    raise RuntimeError(f'Não consegui reter a publicação #{pub_id} para aprovação.')
    except Exception:
        # devolve os rascunhos ao fluxo normal (o video_worker volta a enxergá-los) e apaga o MP4 órfão
        execute(f"UPDATE publications SET workflow=NULL WHERE id IN ({marks}) "
                "AND status IN ('Rascunho','Agendado','Falha')", tuple(all_ids))
        if final_path:
            Path(final_path).unlink(missing_ok=True)
        raise

    note = '; '.join(warnings)
    sent_note = _send_preview(chat_id, send, head, p, all_ids, final_path, final, prepared, ad_seconds, pdir)
    if sent_note:
        note = '; '.join(x for x in (note, sent_note) if x)
    wb._mark(qid, wb.READY, note=note, batch_id=batch_id, product_id=pid, pub_ids=all_ids)
    return {'status': wb.READY, 'title': p['title'], 'pubs': all_ids, 'note': note}


def _send_preview(chat_id, send, head, p, pub_ids, final_path, final, prepared, ad_seconds, pdir):
    """Manda a prévia (vídeo completo se couber no WhatsApp; senão o trecho ao redor do anúncio)."""
    marks = ','.join('?' * len(pub_ids))
    pubs = query(f'SELECT id,channel,media_type,caption FROM publications WHERE id IN ({marks}) ORDER BY id', pub_ids)
    ids = ' '.join(str(r['id']) for r in pubs)
    labels = ' · '.join(f'#{r["id"]} {r["channel"]} ({"vídeo" if r["media_type"] == "video" else "imagem"})'
                        for r in pubs)
    media, partial = Path(final_path), False
    try:
        if final['size'] > SEND_LIMIT:
            media = make_preview(final_path, prepared['minute'], ad_seconds, pdir / 'preview.mp4')
            partial = True
        caption = (f'🎬 {head}\nVídeo final: {fmt_time(final["duration"])} · {fmt_size(final["size"])} · '
                   f'anúncio de {int(ad_seconds)}s em {fmt_time(prepared["minute"])} (o vídeo termina no anúncio)'
                   + ('\n(Prévia: só o trecho perto do anúncio; o vídeo completo é publicado.)' if partial else '')
                   + f'\n\n✅ APROVAR {ids}\n❌ REPROVAR {ids}')
        waha.send_video(chat_id, str(media), caption[:1000])
    except Exception as exc:
        logger.exception('Não consegui enviar a prévia do produto %s', p.get('id'))
        _say(send, chat_id, f'⚠️ {head}\nNão consegui enviar a prévia ({str(exc)[:150]}). Os anúncios {labels} '
             f'aguardam aprovação. Arquivo: {final_path}\n\n✅ APROVAR {ids}\n❌ REPROVAR {ids}')
        return 'prévia não enviada'
    seen, blocks = set(), []
    for r in pubs:
        if r['channel'] in seen:
            continue
        seen.add(r['channel'])
        blocks.append(f'*{r["channel"]}*\n{bio_link.apply(r.get("caption"), r["channel"])[:900]}')
    _say(send, chat_id, f'{labels}\n\n' + '\n\n──────────\n\n'.join(blocks)[:3300])
    return ''


def _final_summary(results):
    from modules import whatsapp_batch as wb
    ready = [r for r in results if r['status'] == wb.READY]
    attention = [r for r in results if r['status'] == wb.ATTENTION]
    failed = [r for r in results if r['status'] == wb.FAILED]
    ids = sorted(i for r in ready for i in r['pubs'])
    lines = ['🏁 *Programa MEME concluído!*', '',
             f'🎬 Prévias enviadas: *{len(ready)} produto(s), {len(ids)} anúncio(s)* aguardando aprovação']
    if attention:
        lines.append(f'⚠️ Precisam de atenção: *{len(attention)}*')
        lines += [f'   • {r["title"][:50]}: {r["note"]}' for r in attention[:10]]
    if failed:
        lines.append(f'❌ Falharam: *{len(failed)}*')
        lines += [f'   • {r["title"][:50]}: {r["note"][:120]}' for r in failed[:10]]
    if ids:
        lines += ['', '📌 Aguardando sua decisão:', ', '.join(f'#{i}' for i in ids), '',
                  f'✅ *APROVAR TUDO* · *APROVAR TUDO MENOS {ids[0]}* · ❌ *REPROVAR {ids[0]}*',
                  'Depois de aprovados, o agendador publica normalmente, no horário configurado.']
    return '\n'.join(lines)
