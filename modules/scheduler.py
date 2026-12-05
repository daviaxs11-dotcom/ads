"""Agendador: publica itens liberados após validação."""
import logging
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from modules.db import (
    claim_publication, coupon_block_reason, publications, publication_for_approval, product,
    update_publication, release_stale, setting, set_setting, run,
)
from modules import bio_link, multi_publish
from modules.images import platform_images
from modules.product_validation import validate_social_product

logger = logging.getLogger("vitrine_scheduler")
PAGE = "Página do Facebook"
FACEBOOK_BLOCK_HOURS = 6
FACEBOOK_LIMIT_MESSAGE = (
    "A Meta limitou a frequência de posts da Página (proteção antispam). "
    "O item continua aprovado e será reenviado automaticamente depois da pausa; "
    "espaçar mais os anúncios evita que o bloqueio volte."
)
_started = False
_lock = threading.Lock()
_last_note = {}  # id da publicação -> última mensagem registrada (evita repetir o mesmo aviso a cada ciclo)


def _heartbeat(publication_id):
    """Renova a reserva do item durante envios longos (evita release_stale marcar Falha)."""
    run("UPDATE publications SET claimed_at=? WHERE id=? AND status='Publicando'",
        (datetime.now().isoformat(timespec="seconds"), publication_id))


def _note_blocked(publication_id, message):
    """Guarda o motivo pelo qual um item aprovado não saiu, sem mudar o status.

    Antes esses casos (MP4 pendente, cadastro inválido) ficavam mudos para sempre.
    Registra em log e no campo `error` só quando a mensagem muda.
    """
    if _last_note.get(publication_id) == message:
        return
    _last_note[publication_id] = message
    logger.warning("Publicação #%s não enviada: %s", publication_id, message)
    try:
        run("UPDATE publications SET error=? WHERE id=? AND status='Aprovado'",
            (message[:500], publication_id))
    except Exception:
        logger.exception("Não consegui registrar o motivo da publicação #%s", publication_id)


def publish_item(publication_id):
    row = publication_for_approval(publication_id)
    if not row:
        return False, "Publicação não encontrada."
    if row["status"] != "Aprovado":
        return False, "A publicação ainda não está liberada para envio."
    if row["channel"] not in (PAGE, "Facebook", "Instagram", "stores", "YouTube"):
        return False, "Este canal permanece em fluxo assistido; use o texto e as imagens disponíveis na fila."
    # "Link na Bio" em destaque no topo da legenda, para todos os destinos do canal
    row = dict(row)
    row["caption"] = bio_link.apply(row.get("caption"), row["channel"])

    coupon_reason = coupon_block_reason(publication_id)
    if coupon_reason:
        update_publication(publication_id, "Falha", error=coupon_reason)
        return False, f"Publicação #{publication_id} bloqueada: {coupon_reason}"

    p = product(row["product_id"]) or {}
    errors, _ = validate_social_product(
        p,
        Path(__file__).resolve().parents[1],
        Path(__file__).resolve().parents[1] / "data" / "images",
    )
    if errors:
        msg = "Cadastro do produto inválido; publicação bloqueada: " + "; ".join(errors)
        _note_blocked(publication_id, msg)
        return False, msg

    video_required = row["channel"] == "YouTube" or row.get("media_type") == "video"
    if video_required:
        candidate = Path(row.get("media_path") or "").expanduser()
        if (
            row.get("media_type") != "video"
            or not candidate.is_file()
            or candidate.suffix.lower() != ".mp4"
            or candidate.stat().st_size <= 0
        ):
            msg = "O MP4 ainda não está pronto. A publicação foi mantida sem envio."
            _note_blocked(publication_id, msg + " Confira se o video_worker está rodando.")
            return False, msg

    if not claim_publication(publication_id, row["channel"]):
        return False, "A publicação não está mais disponível para envio."
    use_multi = multi_publish.handles(row["channel"]) and multi_publish.enabled()
    multi_note = ""
    try:
        photos = platform_images(p, row["channel"])
        video = row.get("media_path") if row.get("media_type") == "video" else None
        has_video = bool(video) and Path(video).is_file() and Path(video).suffix.lower() == '.mp4' and Path(video).stat().st_size > 0
        if use_multi:
            # todos os destinos cadastrados do canal, ao mesmo tempo
            done, external, multi_note = multi_publish.publish_all(
                row, p, photos, video if has_video else None,
                heartbeat=lambda: _heartbeat(publication_id))
            if not done:
                update_publication(publication_id, "Aprovado", error=multi_note)
                return False, f"#{publication_id}: {multi_note}"
        elif row["channel"] in (PAGE, "Facebook"):
            if has_video:
                from modules.meta import publish_page_video
                external = publish_page_video(row["caption"], video)
            else:
                from modules.meta import publish_page
                external = publish_page(row["caption"], photos)
        elif row["channel"] == "Instagram":
            if has_video:
                from modules.meta import publish_instagram_reel
                external = publish_instagram_reel(row["caption"], video, row["product_id"])
            else:
                from modules.meta import publish_instagram
                external = publish_instagram(row["caption"], photos, row["product_id"])
        elif row["channel"] == "stores":
            from modules import waha
            chat = setting("waha_chat_id")
            if not chat:
                raise RuntimeError("Configure o destino padrão do WhatsApp.")
            if has_video:
                external = waha.send_video(chat, video, row["caption"])
            elif photos:
                external = waha.send_offer(row["caption"], photos[0], chat_id=chat)
            else:
                external = waha.send_offer(row["caption"], chat_id=chat)
        elif row["channel"] == "YouTube":
            video_path = row.get("media_path")
            if not video_path:
                raise RuntimeError("O YouTube exige um vídeo MP4 nesta publicação.")
            from modules.youtube import publish_youtube_video
            external, privacy = publish_youtube_video(
                video_path,
                p.get("title") or "Vídeo KedaStore",
                row["caption"],
            )
            logger.info("Vídeo enviado ao YouTube. Visibilidade: %s.", privacy)
        else:
            raise RuntimeError("Este canal permanece em fluxo assistido. Baixe o texto e as imagens e publique no aplicativo da plataforma.")
        ext_id = str(external.get("id") or external.get("messageId") or external) if isinstance(external, dict) else str(external or "")
        update_publication(publication_id, "Publicado", external_id=ext_id)
        if multi_note:  # publicou em parte dos destinos: deixa o aviso visível
            run("UPDATE publications SET error=? WHERE id=?", (multi_note[:500], publication_id))
            return True, f"Publicação #{publication_id} enviada; {multi_note}"
        return True, f"Publicação #{publication_id} enviada com sucesso."
    except Exception as exc:
        if row["channel"] == "YouTube" and not use_multi:
            from modules.youtube import UPLOAD_LIMIT_HOURS, UPLOAD_LIMIT_MESSAGE, is_upload_limit_error
            if is_upload_limit_error(exc):
                # limite temporário do canal: mantém aprovado e pausa os envios ao YouTube
                _block_youtube(UPLOAD_LIMIT_HOURS)
                update_publication(publication_id, "Aprovado", error=UPLOAD_LIMIT_MESSAGE)
                return False, f"YouTube em limite de envios; #{publication_id} será reenviado automaticamente."
        if row["channel"] in (PAGE, "Facebook") and not use_multi:
            from modules.meta import is_rate_limit_error
            if is_rate_limit_error(exc):
                # bloqueio antispam da Meta: mantém aprovado e pausa só o Facebook
                _block_channel("facebook", FACEBOOK_BLOCK_HOURS, "O Facebook limitou a frequência de posts da Página")
                update_publication(publication_id, "Aprovado", error=FACEBOOK_LIMIT_MESSAGE)
                return False, f"Facebook limitou a frequência de posts; #{publication_id} será reenviado automaticamente."
        update_publication(publication_id, "Falha", error=str(exc))
        return False, f"Falha ao publicar #{publication_id}: {exc}"


def _blocked_until(key):
    try:
        value = setting(f"{key}_blocked_until", "")
        return datetime.fromisoformat(value) if value else None
    except ValueError:
        return None


def _block_channel(key, hours, reason):
    """Pausa os envios de um canal e avisa no WhatsApp uma única vez por bloqueio."""
    now = datetime.now()
    already = _blocked_until(key)
    until = now + timedelta(hours=hours)
    set_setting(f"{key}_blocked_until", until.isoformat(timespec="minutes"))
    if already and already > now:
        return
    try:
        from modules import waha
        from modules.approval import approval_chat
        chat = approval_chat()
        if chat:
            waha.send_text(chat, f"⏸️ {reason}. Pausei os envios desse canal "
                                 f"e tento de novo após {until.strftime('%d/%m %H:%M')}. Os demais canais seguem normais.")
    except Exception:
        logger.exception("Não consegui avisar sobre a pausa de %s", key)


def _youtube_blocked_until():
    return _blocked_until("youtube")


def _block_youtube(hours):
    _block_channel("youtube", hours, "O YouTube atingiu o limite de envios do canal")


def process_due():
    """Publica os itens liberados com horário vencido."""
    release_stale()
    now = datetime.now()
    tried = 0
    multi_on = multi_publish.enabled()
    for row in publications(limit=500):
        if row["status"] != "Aprovado" or row["channel"] not in (PAGE, "Facebook", "Instagram", "stores", "YouTube"):
            continue
        if multi_publish.handles(row["channel"]) and multi_on:
            if multi_publish.all_paused(row["channel"]):
                continue  # todos os destinos do canal em pausa: nada a tentar agora
        else:
            paused_key = {"YouTube": "youtube", PAGE: "facebook", "Facebook": "facebook"}.get(row["channel"])
            if paused_key:
                blocked = _blocked_until(paused_key)
                if blocked and blocked > now:
                    continue
        scheduled = row.get("scheduled_at")
        if scheduled:
            try:
                if datetime.fromisoformat(scheduled) > now:
                    continue
            except ValueError:
                logger.warning("Publicação #%s com data inválida: %r", row["id"], scheduled)
                continue
        ok, message = publish_item(row["id"])
        if ok:
            _last_note.pop(row["id"], None)
            logger.info(message)
        else:
            # bloqueios silenciosos já são avisados (uma vez) por _note_blocked; falhas reais ficam no banco
            logger.debug("Publicação #%s: %s", row["id"], message)
        tried += 1
    return tried


def _worker():
    while True:
        try:
            process_due()
        except Exception:
            logger.exception("Erro no ciclo do agendador")
        time.sleep(20)


def start_background():
    global _started
    with _lock:
        if _started:
            return
        _started = True
        threading.Thread(target=_worker, name="vitrine-scheduler", daemon=True).start()
