"""Solicitação e processamento de aprovação explícita pelo WhatsApp."""
from modules.db import request_publication_approval, publication_for_approval, product, setting
from modules import waha


def send_for_approval(publication_id):
    row = publication_for_approval(publication_id)
    if not row:
        return False, "Publicação não encontrada."
    if row["status"] in ("Publicado", "Publicando", "Aprovado"):
        return False, f"Publicação #{publication_id} já está aprovada, em processamento ou foi publicada."
    when = row.get("scheduled_at")
    if row["status"] != "Aguardando aprovação":
        if not request_publication_approval(publication_id, when):
            return False, f"Não foi possível enviar #{publication_id} para aprovação (status atual: {row['status']})."
    chat = setting("waha_chat_id")
    if not chat:
        return False, f"Publicação #{publication_id} ficou aguardando aprovação, mas falta configurar o destino WhatsApp."
    p = product(row["product_id"]) or {}
    msg = (f"📣 Aprovação de publicação #{publication_id}\n"
           f"Produto: {p.get('title', 'Produto')}\nCanal: {row['channel']}\n\n"
           f"{(row.get('caption') or '')[:2500]}\n\n"
           f"Responda: APROVAR {publication_id} ou REPROVAR {publication_id}.")
    try:
        media_path = row.get("media_path")
        if row.get("media_type") == "video" and media_path:
            waha.send_video(chat, media_path, msg)
        else:
            waha.send_text(chat, msg)
        return True, f"Publicação #{publication_id} enviada para aprovação pelo WhatsApp."
    except Exception as exc:
        return False, f"Publicação #{publication_id} aguarda aprovação, mas o WhatsApp não enviou a mensagem: {exc}"
