"""Agendador seguro: só publica itens aprovados explicitamente."""
import threading
import time
from datetime import datetime
from modules.db import (
    claim_publication, publications, product, update_publication, release_stale,
    setting,
)
from modules.images import platform_images

PAGE = "Página do Facebook"
_started = False
_lock = threading.Lock()


def publish_item(publication_id):
    rows = [x for x in publications(limit=1000) if x["id"] == publication_id]
    if not rows:
        return False, "Publicação não encontrada."
    row = rows[0]
    if row["status"] != "Aprovado":
        return False, "A publicação precisa estar aprovada pelo WhatsApp antes de ser publicada."
    if row["channel"] not in (PAGE, "Facebook", "Instagram", "stores", "YouTube"):
        return False, "Este canal permanece em fluxo assistido; use o texto e as imagens disponíveis na fila."
    if not claim_publication(publication_id, row["channel"]):
        return False, "A publicação não está mais disponível para envio."
    try:
        p = product(row["product_id"]) or {}
        photos = platform_images(p, row["channel"])
        if row["channel"] in (PAGE, "Facebook"):
            from modules.meta import publish_page
            external = publish_page(row["caption"], photos)
        elif row["channel"] == "Instagram":
            from modules.meta import publish_instagram
            external = publish_instagram(row["caption"], photos, row["product_id"])
        elif row["channel"] == "stores":
            from modules import waha
            chat = setting("waha_chat_id")
            if not chat:
                raise RuntimeError("Configure o destino padrão do WhatsApp.")
            if photos:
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
            logger_message = f"Vídeo enviado ao YouTube. Visibilidade: {privacy}."
        else:
            raise RuntimeError("Este canal permanece em fluxo assistido. Baixe o texto e as imagens e publique no aplicativo da plataforma.")
        ext_id = str(external.get("id") or external.get("messageId") or external) if isinstance(external, dict) else str(external or "")
        update_publication(publication_id, "Publicado", external_id=ext_id)
        return True, f"Publicação #{publication_id} enviada com sucesso."
    except Exception as exc:
        update_publication(publication_id, "Falha", error=str(exc))
        return False, f"Falha ao publicar #{publication_id}: {exc}"


def _worker():
    while True:
        try:
            release_stale()
            now = datetime.now()
            for row in publications(limit=500):
                if row["status"] != "Aprovado" or row["channel"] not in (PAGE, "Facebook", "Instagram", "stores", "YouTube"):
                    continue
                scheduled = row.get("scheduled_at")
                if scheduled:
                    try:
                        if datetime.fromisoformat(scheduled) > now:
                            continue
                    except ValueError:
                        continue
                publish_item(row["id"])
        except Exception:
            pass
        time.sleep(20)


def start_background():
    global _started
    with _lock:
        if _started:
            return
        _started = True
        threading.Thread(target=_worker, name="vitrine-scheduler", daemon=True).start()
