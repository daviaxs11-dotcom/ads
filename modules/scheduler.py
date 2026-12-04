"""Agendador: publica itens liberados após validação."""
import logging
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from modules.db import (
    claim_publication, coupon_block_reason, publications, publication_for_approval, product,
    update_publication, release_stale, setting, set_setting,
)
from modules.images import platform_images
from modules.product_validation import validate_social_product

logger = logging.getLogger("vitrine_scheduler")
PAGE = "Página do Facebook"
_started = False
_lock = threading.Lock()


def publish_item(publication_id):
    row = publication_for_approval(publication_id)
    if not row:
        return False, "Publicação não encontrada."
    if row["status"] != "Aprovado":
        return False, "A publicação ainda não está liberada para envio."
    if row["channel"] not in (PAGE, "Facebook", "Instagram", "stores", "YouTube"):
        return False, "Este canal permanece em fluxo assistido; use o texto e as imagens disponíveis na fila."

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
        return False, "Cadastro do produto inválido; publicação bloqueada: " + "; ".join(errors)

    video_required = row["channel"] == "YouTube" or row.get("media_type") == "video"
    if video_required:
        candidate = Path(row.get("media_path") or "").expanduser()
        if (
            row.get("media_type") != "video"
            or not candidate.is_file()
            or candidate.suffix.lower() != ".mp4"
            or candidate.stat().st_size <= 0
        ):
            return False, "O MP4 ainda não está pronto. A publicação foi mantida sem envio."

    if not claim_publication(publication_id, row["channel"]):
        return False, "A publicação não está mais disponível para envio."
    try:
        photos = platform_images(p, row["channel"])
        video = row.get("media_path") if row.get("media_type") == "video" else None
        has_video = bool(video) and Path(video).is_file() and Path(video).suffix.lower() == '.mp4' and Path(video).stat().st_size > 0
        if row["channel"] in (PAGE, "Facebook"):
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
        return True, f"Publicação #{publication_id} enviada com sucesso."
    except Exception as exc:
        if row["channel"] == "YouTube":
            from modules.youtube import UPLOAD_LIMIT_HOURS, UPLOAD_LIMIT_MESSAGE, is_upload_limit_error
            if is_upload_limit_error(exc):
                # limite temporário do canal: mantém aprovado e pausa os envios ao YouTube
                _block_youtube(UPLOAD_LIMIT_HOURS)
                update_publication(publication_id, "Aprovado", error=UPLOAD_LIMIT_MESSAGE)
                return False, f"YouTube em limite de envios; #{publication_id} será reenviado automaticamente."
        update_publication(publication_id, "Falha", error=str(exc))
        return False, f"Falha ao publicar #{publication_id}: {exc}"


def _youtube_blocked_until():
    try:
        value = setting("youtube_blocked_until", "")
        return datetime.fromisoformat(value) if value else None
    except ValueError:
        return None


def _block_youtube(hours):
    """Pausa os envios ao YouTube e avisa no WhatsApp uma única vez por bloqueio."""
    now = datetime.now()
    already = _youtube_blocked_until()
    until = now + timedelta(hours=hours)
    set_setting("youtube_blocked_until", until.isoformat(timespec="minutes"))
    if already and already > now:
        return
    try:
        from modules import waha
        from modules.approval import approval_chat
        chat = approval_chat()
        if chat:
            waha.send_text(chat, f"⏸️ O YouTube atingiu o limite de envios do canal. Pausei os vídeos do YouTube "
                                 f"e tento de novo após {until.strftime('%d/%m %H:%M')}. Facebook e Instagram seguem normais.")
    except Exception:
        logger.exception("Não consegui avisar sobre o limite do YouTube")


def process_due():
    """Publica os itens liberados com horário vencido."""
    release_stale()
    now = datetime.now()
    tried = 0
    for row in publications(limit=500):
        if row["status"] != "Aprovado" or row["channel"] not in (PAGE, "Facebook", "Instagram", "stores", "YouTube"):
            continue
        if row["channel"] == "YouTube":
            blocked = _youtube_blocked_until()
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
        publish_item(row["id"])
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
