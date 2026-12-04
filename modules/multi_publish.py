"""Publica cada anúncio em TODOS os destinos cadastrados ao mesmo tempo.

Destinos = integrações configuradas, sem olhar nicho:
  - Facebook : cada integração Meta (1-5) com token e ID de Página;
  - Instagram: cada integração Meta (1-5) com token e ID profissional do Instagram;
  - YouTube  : cada canal (1-5) já autorizado.
Cada destino roda numa thread própria. O resultado de cada um fica em `destination_publications`,
então uma falha ou pausa num destino não repete a postagem nos que já publicaram.

Desligar: Configurações do banco `multi_publish_enabled` = 0 (volta a publicar só na Meta 1/canal 1).
"""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from modules.db import conn, query, run, setting, set_setting, secret

logger = logging.getLogger("vitrine_multi_publish")

SLOTS = 5
BLOCK_HOURS = {"facebook": 6, "instagram": 6}
PAGE = "Página do Facebook"
KIND_BY_CHANNEL = {"Facebook": "facebook", PAGE: "facebook", "Instagram": "instagram", "YouTube": "youtube"}
LABELS = {"facebook": "Facebook", "instagram": "Instagram", "youtube": "YouTube"}
DONE, PAUSED, FAILED, SENDING = "Publicado", "Pausado", "Falha", "Publicando"


@dataclass
class Destination:
    kind: str
    slot: int
    account: str
    cfg: dict = field(default_factory=dict)

    @property
    def key(self):
        return f"{self.kind}{self.slot}"

    @property
    def label(self):
        return f"{LABELS[self.kind]} {self.slot}"


def enabled():
    return str(setting("multi_publish_enabled", "1")).strip() != "0"


def handles(channel):
    return channel in KIND_BY_CHANNEL


def ensure_tables():
    with conn() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS destination_publications(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            publication_id INTEGER NOT NULL,
            kind TEXT NOT NULL,
            slot INTEGER NOT NULL,
            account_id TEXT,
            status TEXT NOT NULL,
            external_id TEXT,
            error TEXT,
            attempts INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(publication_id, kind, slot))""")
        c.commit()


# ----------------------------------------------------------------------------
# Destinos
# ----------------------------------------------------------------------------
def _disabled_in_panel(platform, integration_id):
    """Se todos os destinos do painel ligados a esta integração estão desativados, ela é pulada."""
    if not integration_id:
        return False
    try:
        rows = query("SELECT enabled FROM publishing_pages WHERE integration_id=? AND platform=?",
                     (integration_id, platform))
    except Exception:
        return False
    return bool(rows) and not any(r["enabled"] for r in rows)


def destinations(kind):
    from modules.integrations import get_integration, youtube_token_path

    out, seen = [], set()
    if kind in ("facebook", "instagram"):
        for slot in range(1, SLOTS + 1):
            cfg = get_integration("Meta", slot) or {}
            token = (cfg.get("meta_access_token") or "").strip()
            page_id = (cfg.get("meta_page_id") or "").strip()
            ig_id = (cfg.get("instagram_user_id") or "").strip()
            version = (cfg.get("graph_version") or "v27.0").strip("/")
            if slot == 1:  # mesmas reservas que o publicador antigo usava
                token = token or (secret("META_PAGE_TOKEN") or setting("meta_page_token") or "").strip()
                page_id = page_id or (setting("meta_page_id") or "").strip()
                ig_id = ig_id or (setting("meta_ig_user_id") or "").strip()
            account = page_id if kind == "facebook" else ig_id
            if not token or not account or (kind, account) in seen:
                continue
            if _disabled_in_panel(LABELS[kind], cfg.get("id")):
                continue
            seen.add((kind, account))
            out.append(Destination(kind, slot, account, {
                "meta_access_token": token, "meta_page_id": page_id,
                "instagram_user_id": ig_id, "graph_version": version}))
    elif kind == "youtube":
        from modules import youtube
        for slot in range(1, SLOTS + 1):
            cfg = get_integration("YouTube", slot) or {}
            has_token = youtube_token_path(slot).is_file() or (slot == 1 and youtube.TOKEN_PATH.is_file())
            if not has_token:
                continue
            channel_id = (cfg.get("youtube_channel_id") or "").strip()
            if channel_id and ("youtube", channel_id) in seen:
                continue
            if _disabled_in_panel("YouTube", cfg.get("id")):
                continue
            if channel_id:
                seen.add(("youtube", channel_id))
            out.append(Destination("youtube", slot, channel_id or f"slot{slot}", {}))
    return out


# ----------------------------------------------------------------------------
# Pausas por destino (bloqueio antispam / limite de envios)
# ----------------------------------------------------------------------------
def _blocked_until(key):
    try:
        value = setting(f"dest_{key}_blocked_until", "")
        return datetime.fromisoformat(value) if value else None
    except ValueError:
        return None


def is_blocked(key):
    until = _blocked_until(key)
    return bool(until and until > datetime.now())


def _block(dest, hours, reason):
    now = datetime.now()
    already = _blocked_until(dest.key)
    until = now + timedelta(hours=hours)
    set_setting(f"dest_{dest.key}_blocked_until", until.isoformat(timespec="minutes"))
    if already and already > now:
        return
    try:
        from modules import waha
        from modules.approval import approval_chat
        chat = approval_chat()
        if chat:
            waha.send_text(chat, f"⏸️ {dest.label}: {reason}. Pausei só esse destino e tento de novo após "
                                 f"{until.strftime('%d/%m %H:%M')}. Os outros destinos seguem normais.")
    except Exception:
        logger.exception("Não consegui avisar sobre a pausa de %s", dest.label)


def all_paused(channel):
    """True quando todos os destinos do canal estão em pausa (nada a tentar agora)."""
    kind = KIND_BY_CHANNEL.get(channel)
    dests = destinations(kind) if kind else []
    return bool(dests) and all(is_blocked(d.key) for d in dests)


# ----------------------------------------------------------------------------
# Estado por destino
# ----------------------------------------------------------------------------
def _now():
    return datetime.now().isoformat(timespec="seconds")


def _states(publication_id):
    rows = query("SELECT * FROM destination_publications WHERE publication_id=?", (publication_id,))
    return {(r["kind"], r["slot"]): r for r in rows}


def _set(publication_id, dest, status, external_id=None, error=None):
    now = _now()
    bump = 1 if status == SENDING else 0
    run("""INSERT INTO destination_publications(publication_id,kind,slot,account_id,status,external_id,error,
                attempts,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(publication_id,kind,slot) DO UPDATE SET
               status=excluded.status, account_id=excluded.account_id,
               external_id=COALESCE(excluded.external_id, external_id), error=excluded.error,
               attempts=attempts+?, updated_at=excluded.updated_at""",
        (publication_id, dest.kind, dest.slot, dest.account, status, external_id,
         (error or None) and str(error)[:600], bump, now, now, bump))


# ----------------------------------------------------------------------------
# Publicação
# ----------------------------------------------------------------------------
def _publish_one(dest, caption, photos, video, product_id, title):
    if dest.kind == "facebook":
        from modules import meta, meta_account
        with meta_account.use(dest.cfg):
            if video:
                return meta.publish_page_video(caption, video)
            return meta.publish_page(caption, photos)
    if dest.kind == "instagram":
        from modules import meta, meta_account
        with meta_account.use(dest.cfg):
            if video:
                return meta.publish_instagram_reel(caption, video, product_id)
            return meta.publish_instagram(caption, photos, product_id)
    if dest.kind == "youtube":
        from modules import youtube
        if not video:
            raise RuntimeError("O YouTube exige um vídeo MP4 nesta publicação.")
        with youtube.use_slot(dest.slot):
            video_id, _privacy = youtube.publish_youtube_video(video, title, caption)
        return video_id
    raise RuntimeError(f"Tipo de destino desconhecido: {dest.kind}")


def _worker(publication_id, dest, caption, photos, video, product_id, title):
    _set(publication_id, dest, SENDING)
    try:
        external = _publish_one(dest, caption, photos, video, product_id, title)
        _set(publication_id, dest, DONE, external_id=str(external or ""))
        logger.info("#%s publicado em %s (%s)", publication_id, dest.label, external)
    except Exception as exc:
        if dest.kind in BLOCK_HOURS:
            from modules.meta import is_rate_limit_error
            if is_rate_limit_error(exc):
                _block(dest, BLOCK_HOURS[dest.kind], "a Meta limitou a frequência de posts")
                _set(publication_id, dest, PAUSED, error="Limite de frequência da Meta; será reenviado após a pausa.")
                return
        if dest.kind == "youtube":
            from modules.youtube import UPLOAD_LIMIT_HOURS, is_upload_limit_error
            if is_upload_limit_error(exc):
                _block(dest, UPLOAD_LIMIT_HOURS, "o canal atingiu o limite de envios do YouTube")
                _set(publication_id, dest, PAUSED, error="Limite de envios do YouTube; será reenviado após a pausa.")
                return
        logger.warning("#%s falhou em %s: %s", publication_id, dest.label, exc)
        _set(publication_id, dest, FAILED, error=exc)


def publish_all(row, product, photos, video, heartbeat=None):
    """Publica o anúncio em todos os destinos do canal ao mesmo tempo.

    Devolve (concluido, external_id, nota). `concluido=False` significa que restam destinos em
    pausa: o anúncio continua aprovado e só eles serão tentados de novo.
    Levanta RuntimeError se nenhum destino existe ou se todos falharam.
    """
    kind = KIND_BY_CHANNEL[row["channel"]]
    ensure_tables()
    pid = row["id"]
    dests = destinations(kind)
    if not dests:
        raise RuntimeError(f"Nenhum destino de {LABELS[kind]} configurado (token e ID em Configurações > Meta, "
                           "ou canal conectado em Configurações > YouTube).")

    states = _states(pid)
    round_active = any(s["status"] == PAUSED for s in states.values())
    todo = []
    for d in dests:
        status = (states.get((d.kind, d.slot)) or {}).get("status")
        if status == DONE or (status == FAILED and round_active):
            continue
        if is_blocked(d.key):
            _set(pid, d, PAUSED, error="Destino em pausa; será reenviado automaticamente.")
            continue
        todo.append(d)

    if todo:
        caption = row["caption"]
        title = (product or {}).get("title") or "Vídeo KedaStore"
        with ThreadPoolExecutor(max_workers=len(todo), thread_name_prefix="destino") as pool:
            futures = [pool.submit(_worker, pid, d, caption, photos, video, row["product_id"], title) for d in todo]
            while True:
                _done, not_done = wait(futures, timeout=60)
                if not not_done:
                    break
                if heartbeat:
                    heartbeat()  # mantém o anúncio como "em envio" enquanto há uploads longos

    states = _states(pid)
    current = [states.get((d.kind, d.slot)) for d in dests]
    current = [s for s in current if s]
    published = [s for s in current if s["status"] == DONE]
    paused = [s for s in current if s["status"] == PAUSED]
    failed = [s for s in current if s["status"] == FAILED]
    label = {(d.kind, d.slot): d.label for d in dests}

    def name(s):
        return label.get((s["kind"], s["slot"]), f"{s['kind']} {s['slot']}")

    note_parts = []
    if failed:
        note_parts.append("Falhou em: " + "; ".join(f"{name(s)}: {(s.get('error') or '')[:100]}" for s in failed[:5]))
    if paused:
        note_parts.append("Em pausa (reenvio automático): " + ", ".join(name(s) for s in paused))
    summary = f"{len(published)}/{len(dests)} destinos publicados. " + " | ".join(note_parts)
    external = ", ".join(f"{name(s)}={s.get('external_id')}" for s in published)[:500]

    if paused:
        return False, external, summary.strip()
    if published:
        return True, external, summary.strip() if failed else ""
    raise RuntimeError(summary.strip() or f"Falha em todos os destinos de {LABELS[kind]}.")
