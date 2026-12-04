"""Integrações independentes Meta (Facebook/Instagram) e YouTube.

As credenciais ficam no banco local protegido e os tokens OAuth do YouTube
ficam em data/private, fora de pacotes compartilháveis.
"""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

import requests

from modules.db import BASE, DB, conn, query, run, execute, setting, secret

SLOT_COUNT = 5
META_GRAPH_DEFAULT = "v27.0"
PLATFORMS = ("Meta", "YouTube")
_READY: set = set()  # bancos já preparados neste processo (evita refazer migrações a cada chamada)


def _check_slot(platform: str, slot) -> int:
    if platform not in PLATFORMS:
        raise ValueError(f"Plataforma inválida: {platform!r}. Use Meta ou YouTube.")
    try:
        slot = int(slot)
    except (TypeError, ValueError):
        raise ValueError("Slot inválido.") from None
    if not 1 <= slot <= SLOT_COUNT:
        raise ValueError(f"Slot deve estar entre 1 e {SLOT_COUNT}.")
    return slot


def ensure_integrations(force: bool = False):
    key = str(DB)
    if key in _READY and not force:
        return
    _READY.add(key)  # marcado antes: save_integration abaixo não deve reentrar
    from modules.page_manager import ensure_tables
    ensure_tables()
    now = datetime.now().isoformat(timespec="seconds")
    with conn() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS platform_integrations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            platform TEXT NOT NULL,
            slot INTEGER NOT NULL,
            name TEXT NOT NULL,
            meta_access_token TEXT,
            meta_page_id TEXT,
            instagram_user_id TEXT,
            graph_version TEXT NOT NULL DEFAULT 'v27.0',
            google_client_id TEXT,
            google_client_secret TEXT,
            youtube_channel_id TEXT,
            youtube_channel_name TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(platform, slot)
        )""")
        cols = {r[1] for r in c.execute("PRAGMA table_info(publishing_pages)").fetchall()}
        if "integration_id" not in cols:
            c.execute("ALTER TABLE publishing_pages ADD COLUMN integration_id INTEGER")
        c.commit()
    for platform in ("Meta", "YouTube"):
        for slot in range(1, SLOT_COUNT + 1):
            run("""INSERT OR IGNORE INTO platform_integrations
                (platform,slot,name,graph_version,created_at,updated_at)
                VALUES(?,?,?,?,?,?)""",
                (platform, slot, f"{platform} {slot}", META_GRAPH_DEFAULT, now, now))
    # Migração conservadora: o token legado de um destino Facebook vai para Meta 1
    # apenas se a integração ainda estiver vazia. Não replica segredos entre contas.
    legacy = query("""SELECT id,external_id,meta_access_token FROM publishing_pages
                     WHERE platform='Facebook' AND COALESCE(meta_access_token,'')<>''
                     ORDER BY id LIMIT 1""")
    if legacy:
        target = query("SELECT * FROM platform_integrations WHERE platform='Meta' AND slot=1")
        if target and not target[0].get("meta_access_token"):
            execute("""UPDATE platform_integrations SET meta_access_token=?,meta_page_id=?,
                       updated_at=? WHERE platform='Meta' AND slot=1""",
                    (legacy[0].get("meta_access_token"), legacy[0].get("external_id") or "", now))
            meta_slot = query("SELECT id FROM platform_integrations WHERE platform='Meta' AND slot=1")
            if meta_slot:
                execute("UPDATE publishing_pages SET integration_id=? WHERE id=?",
                        (meta_slot[0]["id"], legacy[0]["id"]))
    # Se não havia token por destino, aproveita a configuração Meta global antiga.
    meta1_rows = query("SELECT * FROM platform_integrations WHERE platform='Meta' AND slot=1")
    meta1 = meta1_rows[0] if meta1_rows else None
    legacy_meta_token = secret("META_PAGE_TOKEN") or setting("meta_page_token")
    if meta1 and not meta1.get("meta_access_token") and legacy_meta_token:
        save_integration("Meta", 1, meta_access_token=legacy_meta_token,
                         meta_page_id=setting("meta_page_id"),
                         instagram_user_id=setting("meta_ig_user_id"),
                         graph_version=setting("meta_graph_version", META_GRAPH_DEFAULT))
    yt1_rows = query("SELECT * FROM platform_integrations WHERE platform='YouTube' AND slot=1")
    yt1 = yt1_rows[0] if yt1_rows else None
    legacy_youtube_id = secret("YOUTUBE_CLIENT_ID") or setting("youtube_client_id")
    legacy_youtube_secret = secret("YOUTUBE_CLIENT_SECRET") or setting("youtube_client_secret")
    if yt1 and not yt1.get("google_client_id") and legacy_youtube_id and legacy_youtube_secret:
        save_integration("YouTube", 1, google_client_id=legacy_youtube_id,
                         google_client_secret=legacy_youtube_secret)
    old_token = BASE / "data" / "private" / "youtube_token.json"
    new_token = youtube_token_path(1)
    if old_token.is_file() and not new_token.is_file():
        new_token.parent.mkdir(parents=True, exist_ok=True)
        import shutil
        shutil.copy2(old_token, new_token)
        try: os.chmod(new_token, 0o600)
        except OSError: pass
        yt_slot = query("SELECT id FROM platform_integrations WHERE platform='YouTube' AND slot=1")
        yt_page = query("SELECT id FROM publishing_pages WHERE platform='YouTube' ORDER BY id LIMIT 1")
        if yt_slot and yt_page:
            execute("UPDATE publishing_pages SET integration_id=? WHERE id=? AND integration_id IS NULL",
                    (yt_slot[0]["id"], yt_page[0]["id"]))
    try:
        (BASE / "data" / "private").mkdir(parents=True, exist_ok=True)
        os.chmod(BASE / "data" / "private", 0o700)
        (BASE / "data" / "fashion_ads.db").chmod(0o600)
    except OSError:
        pass


def list_integrations(platform: str):
    ensure_integrations()
    rows = query("SELECT * FROM platform_integrations WHERE platform=? ORDER BY slot", (platform,))
    if str(platform).lower() == "meta":
        from modules.secrets_config import get_meta_secrets
        merged = []
        for row in rows:
            item = dict(row)
            item.update(get_meta_secrets(int(item["slot"])))
            merged.append(item)
        return merged
    return rows


def get_integration(platform: str, slot: int):
    slot = _check_slot(platform, slot)
    ensure_integrations()
    rows = query("SELECT * FROM platform_integrations WHERE platform=? AND slot=?", (platform, int(slot)))
    if not rows:
        return None
    result = dict(rows[0])
    # secrets.toml tem precedência sobre o banco para as cinco integrações Meta.
    if str(platform).lower() == "meta":
        from modules.secrets_config import get_meta_secrets
        result.update(get_meta_secrets(int(slot)))
    return result


def save_integration(platform: str, slot: int, **fields):
    slot = _check_slot(platform, slot)
    ensure_integrations()
    allowed = {
        "name", "meta_access_token", "meta_page_id", "instagram_user_id",
        "graph_version", "google_client_id", "google_client_secret",
        "youtube_channel_id", "youtube_channel_name",
    }
    data = {k: (v.strip() if isinstance(v, str) else v) for k, v in fields.items() if k in allowed}
    if not data:
        return
    if platform == "Meta" and "graph_version" in data:
        version = (data["graph_version"] or META_GRAPH_DEFAULT).strip("/")
        if not version.startswith("v"):
            version = "v" + version
        data["graph_version"] = version
    data["updated_at"] = datetime.now().isoformat(timespec="seconds")
    sets = ",".join(f"{k}=?" for k in data)
    execute(f"UPDATE platform_integrations SET {sets} WHERE platform=? AND slot=?",
            tuple(data.values()) + (platform, slot))


def assign_page(page_id: int, integration_id: int | None):
    execute("UPDATE publishing_pages SET integration_id=?,updated_at=? WHERE id=?",
            (integration_id, datetime.now().isoformat(timespec="seconds"), int(page_id)))


def assigned_integration(page):
    iid = page.get("integration_id")
    if not iid:
        return None
    rows = query("SELECT * FROM platform_integrations WHERE id=?", (iid,))
    return rows[0] if rows else None


def test_meta_integration(integration: dict):
    token = (integration.get("meta_access_token") or "").strip()
    page_id = (integration.get("meta_page_id") or "").strip()
    ig_id = (integration.get("instagram_user_id") or "").strip()
    version = (integration.get("graph_version") or META_GRAPH_DEFAULT).strip("/")
    if not token:
        raise RuntimeError("Token de acesso Meta não configurado.")
    if not page_id and not ig_id:
        raise RuntimeError("Informe o ID da Página Facebook e/ou o ID profissional do Instagram.")

    def get(object_id, fields):
        try:
            r = requests.get(f"https://graph.facebook.com/{version}/{object_id}",
                             params={"fields": fields, "access_token": token}, timeout=30)
            data = r.json()
        except requests.RequestException as exc:
            raise RuntimeError(f"Falha ao acessar a Meta: {exc}") from exc
        except ValueError as exc:
            raise RuntimeError("A Meta retornou uma resposta inválida.") from exc
        if not r.ok or data.get("error"):
            err = data.get("error") or {}
            raise RuntimeError(err.get("message") or f"Erro HTTP {r.status_code}")
        return data

    result = {"page": None, "instagram": None, "instagram_linked_id": None}
    if page_id:
        page = get(page_id, "id,name,instagram_business_account")
        result["page"] = {"id": page.get("id"), "name": page.get("name")}
        result["instagram_linked_id"] = (page.get("instagram_business_account") or {}).get("id")
    if ig_id:
        ig = get(ig_id, "id,username")
        result["instagram"] = {"id": ig.get("id"), "username": ig.get("username")}
        linked = result["instagram_linked_id"]
        result["instagram"]["matches_page_link"] = (str(linked) == str(ig.get("id")) if linked else None)
    return result


def youtube_token_path(slot: int) -> Path:
    return BASE / "data" / "private" / "youtube_integrations" / f"integration_{int(slot)}_token.json"


def _youtube_client_config(integration: dict):
    cid = (integration.get("google_client_id") or "").strip()
    client_secret = (integration.get("google_client_secret") or "").strip()
    if not cid or not client_secret:
        raise RuntimeError("Informe o Google OAuth Client ID e Client Secret desta integração.")
    return {"installed": {"client_id": cid, "client_secret": client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": ["http://localhost"]}}


def connect_youtube_integration(slot: int):
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build
    integration = get_integration("YouTube", slot)
    flow = InstalledAppFlow.from_client_config(_youtube_client_config(integration), [
        "https://www.googleapis.com/auth/youtube.upload",
        "https://www.googleapis.com/auth/youtube.readonly",
    ])
    credentials = flow.run_local_server(host="127.0.0.1", port=0, open_browser=True,
                                        access_type="offline", prompt="consent")
    path = youtube_token_path(slot)
    path.parent.mkdir(parents=True, exist_ok=True)
    try: os.chmod(path.parent, 0o700)
    except OSError: pass
    path.write_text(credentials.to_json(), encoding="utf-8")
    try: os.chmod(path, 0o600)
    except OSError: pass
    service = build("youtube", "v3", credentials=credentials, cache_discovery=False)
    response = service.channels().list(part="snippet,id", mine=True).execute()
    channels = response.get("items", [])
    if not channels:
        raise RuntimeError("A conta Google foi autorizada, mas não possui canal YouTube disponível.")
    channel = channels[0]
    save_integration("YouTube", slot, youtube_channel_id=channel.get("id", ""),
                     youtube_channel_name=channel.get("snippet", {}).get("title", ""))
    return channel.get("snippet", {}).get("title", "Canal YouTube")


def test_youtube_integration(slot: int):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    integration = get_integration("YouTube", slot)
    _youtube_client_config(integration)
    path = youtube_token_path(slot)
    if not path.is_file():
        raise RuntimeError("Este canal ainda não foi autorizado. Clique em Conectar canal.")
    scopes = ["https://www.googleapis.com/auth/youtube.upload",
              "https://www.googleapis.com/auth/youtube.readonly"]
    credentials = Credentials.from_authorized_user_file(str(path), scopes)
    if credentials.expired and credentials.refresh_token:
        credentials.refresh(Request())
        path.write_text(credentials.to_json(), encoding="utf-8")
        try: os.chmod(path, 0o600)
        except OSError: pass
    if not credentials.valid:
        raise RuntimeError("Autorização expirada ou inválida. Reconecte este canal.")
    service = build("youtube", "v3", credentials=credentials, cache_discovery=False)
    response = service.channels().list(part="snippet,id", mine=True).execute()
    channels = response.get("items", [])
    if not channels:
        raise RuntimeError("OAuth válido, mas nenhum canal foi retornado pela YouTube Data API.")
    channel = channels[0]
    return {"id": channel.get("id"), "name": channel.get("snippet", {}).get("title")}


def integration_sources(platform: str, slot: int) -> set:
    """Campos que vêm do secrets.toml/ambiente (e por isso não são editáveis pela tela)."""
    if str(platform).lower() != "meta":
        return set()
    from modules.secrets_config import get_meta_secrets
    return set(get_meta_secrets(_check_slot("Meta", slot)))


def disconnect_youtube_integration(slot: int) -> bool:
    """Remove a autorização OAuth do canal (token local) e limpa os dados do canal."""
    slot = _check_slot("YouTube", slot)
    removed = False
    path = youtube_token_path(slot)
    if path.is_file():
        path.unlink()
        removed = True
    save_integration("YouTube", slot, youtube_channel_id="", youtube_channel_name="")
    return removed


def _page_ids_from_integration(platform: str, integration: dict) -> dict:
    """IDs que um destino deve herdar da integração vinculada."""
    values = {}
    page_id = (integration.get("meta_page_id") or "").strip()
    ig_id = (integration.get("instagram_user_id") or "").strip()
    if platform == "Facebook" and page_id:
        values["external_id"] = page_id
    elif platform == "Instagram":
        if page_id:
            values["external_id"] = page_id
        if ig_id:
            values["instagram_user_id"] = ig_id
    return values


def sync_pages_from_integrations() -> int:
    """Atualiza os IDs dos destinos Meta com os da integração vinculada (secrets.toml ou banco).

    Só mexe em destinos que já têm integração e só em campos que a integração preenche.
    Retorna quantos destinos foram alterados.
    """
    ensure_integrations()
    from modules.secrets_config import get_meta_secrets  # noqa: F401  (garante o leitor disponível)
    changed = 0
    by_id = {row["id"]: get_integration("Meta", row["slot"])
             for row in query("SELECT id,slot FROM platform_integrations WHERE platform='Meta'")}
    for page in query("""SELECT * FROM publishing_pages
                         WHERE platform IN ('Facebook','Instagram') AND integration_id IS NOT NULL"""):
        integration = by_id.get(page["integration_id"])
        if not integration:
            continue
        wanted = {k: v for k, v in _page_ids_from_integration(page["platform"], integration).items()
                  if (page.get(k) or "") != v}
        if wanted:
            sets = ",".join(f"{k}=?" for k in wanted)
            execute(f"UPDATE publishing_pages SET {sets},updated_at=? WHERE id=?",
                    tuple(wanted.values()) + (datetime.now().isoformat(timespec="seconds"), page["id"]))
            changed += 1
    return changed


def integration_usage(platform_filter: tuple = ("Facebook", "Instagram")) -> dict:
    """integration_id -> lista de destinos que a usam."""
    usage: dict = {}
    marks = ",".join("?" for _ in platform_filter)
    for page in query(f"""SELECT id,platform,niche,name,integration_id FROM publishing_pages
                          WHERE integration_id IS NOT NULL AND platform IN ({marks})""", platform_filter):
        usage.setdefault(page["integration_id"], []).append(page)
    return usage
