"""Solicitação e processamento de aprovação explícita pelo WhatsApp."""
import re
from pathlib import Path

from modules.db import request_publication_approval, publication_for_approval, product, setting, secret
from modules.images import split_images
from modules import bio_link, waha


def approval_chat():
    """Destino das aprovações: o configurado em Configurações ou, se vazio, o chat do próprio dono."""
    chat = (setting("waha_chat_id") or "").strip()
    if chat:
        return chat
    owner = re.sub(r"\D", "", secret("WAHA_OWNER_NUMBER") or setting("waha_owner_number") or "")
    return f"{owner}@c.us" if owner else ""


def send_for_approval(publication_id):
    row = publication_for_approval(publication_id)
    if not row:
        return False, "Publicação não encontrada."
    if row["status"] in ("Publicado", "Publicando", "Aprovado", "Reprovado"):
        return False, f"Publicação #{publication_id} já foi decidida, está em processamento ou foi publicada (status: {row['status']})."
    when = row.get("scheduled_at")
    if row["status"] != "Aguardando aprovação":
        if not request_publication_approval(publication_id, when):
            return False, f"Não foi possível enviar #{publication_id} para aprovação (status atual: {row['status']})."
    chat = approval_chat()
    if not chat:
        return False, f"Publicação #{publication_id} ficou aguardando aprovação, mas falta configurar o destino WhatsApp."
    p = product(row["product_id"]) or {}
    kind = "vídeo" if row.get("media_type") == "video" else "imagem"
    horario = f"\nHorário: {when.replace('T', ' ')[:16]}" if when else ""
    msg = (f"📣 Aprovação de publicação #{publication_id}\n"
           f"Produto: {p.get('title', 'Produto')}\nCanal: {row['channel']} ({kind}){horario}\n\n"
           f"{bio_link.apply(row.get('caption'), row['channel'])[:2500]}\n\n"
           f"Responda: APROVAR {publication_id} ou REPROVAR {publication_id}.")
    try:
        media_path = row.get("media_path")
        if row.get("media_type") == "video":
            if not media_path:
                return False, f"Publicação #{publication_id} aguarda o vídeo ficar pronto antes de ir para aprovação."
            waha.send_video(chat, media_path, msg)
        else:
            photo = next((x for x in split_images(p.get("images")) if Path(x).is_file()), None)
            if photo:
                waha.send_image(chat, photo, msg)
            else:
                waha.send_text(chat, msg)
        return True, f"Publicação #{publication_id} enviada para aprovação pelo WhatsApp."
    except Exception as exc:
        return False, f"Publicação #{publication_id} aguarda aprovação, mas o WhatsApp não enviou a mensagem: {exc}"


def send_group_for_approval(publication_ids):
    """Envia UM vídeo com todos os canais do produto para aprovação conjunta.

    Todas as publicações devem ser do mesmo produto e usar o mesmo MP4. Devolve (ok, mensagem).
    """
    rows = [r for r in (publication_for_approval(i) for i in publication_ids) if r]
    rows = [r for r in rows if r["status"] not in ("Publicado", "Publicando", "Aprovado", "Reprovado")]
    if not rows:
        return False, "Nenhuma publicação elegível para aprovação."
    media_path = rows[0].get("media_path")
    if not media_path:
        return False, "O vídeo ainda não está pronto para aprovação."
    chat = approval_chat()
    if not chat:
        return False, "Falta configurar o destino WhatsApp para as aprovações."
    for r in rows:
        if r["status"] != "Aguardando aprovação":
            if not request_publication_approval(r["id"], r.get("scheduled_at")):
                return False, f"Não foi possível enviar #{r['id']} para aprovação."
    ids = " ".join(str(r["id"]) for r in rows)
    p = product(rows[0]["product_id"]) or {}
    when = rows[0].get("scheduled_at")
    horario = f"\n🗓️ Horário: {when.replace('T', ' ')[:16]}" if when else ""
    head = (f"🎬 Vídeo de {p.get('title', 'Produto')[:80]}\n"
            f"Canais: {', '.join(r['channel'] for r in rows)} (#{', #'.join(str(r['id']) for r in rows)}){horario}\n\n"
            f"✅ APROVAR {ids}\n❌ REPROVAR {ids}")
    try:
        waha.send_video(chat, media_path, head[:1000])
        blocks = [f"*#{r['id']} · {r['channel']}*\n{bio_link.apply(r.get('caption'), r['channel'])[:1200]}" for r in rows]
        waha.send_text(chat, "\n\n──────────\n\n".join(blocks)[:3500])
    except Exception as exc:
        return False, f"Os vídeos aguardam aprovação, mas o WhatsApp não enviou a mensagem: {exc}"
    return True, f"Vídeo do produto {rows[0]['product_id']} enviado para aprovação (#{ids.replace(' ', ', #')})."
