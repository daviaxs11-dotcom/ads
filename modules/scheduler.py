"""Agendador seguro: só publica itens aprovados explicitamente."""
import logging
import threading
import time
from datetime import datetime
from pathlib import Path
from modules.db import (
    claim_publication, publications, publication_for_approval, product,
    update_publication, release_stale, setting,
)
from modules.images import platform_images

logger = logging.getLogger("vitrine_scheduler")
PAGE = "Página do Facebook"
_started = False
_lock = threading.Lock()


def publish_item(publication_id):
    row = publication_for_approval(publication_id)
    if not row:
        return False, "Publicação não encontrada."
    if row["status"] != "Aprovado":
        return False, "A publicação precisa estar aprovada pelo WhatsApp antes de ser publicada."
    if row["channel"] not in (PAGE, "Facebook", "Instagram", "stores", "YouTube"):
        return False, "Este canal permanece em fluxo assistido; use o texto e as imagens disponíveis na fila."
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
        p = product(row["product_id"]) or {}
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
        update_publication(publication_id, "Falha", error=str(exc))
        return False, f"Falha ao publicar #{publication_id}: {exc}"


def process_due():
    """Publica tudo que está aprovado e com horário vencido. Devolve quantos itens foram tentados."""
    release_stale()
    now = datetime.now()
    tried = 0
    for row in publications(limit=500):
        if row["status"] != "Aprovado" or row["channel"] not in (PAGE, "Facebook", "Instagram", "stores", "YouTube"):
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
