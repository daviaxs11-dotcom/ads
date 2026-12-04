"""Autorização OAuth e publicação de vídeos no YouTube."""

import contextlib
import os
import threading
from pathlib import Path

from modules.db import BASE, secret, setting


SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
]

TOKEN_PATH = BASE / "data" / "private" / "youtube_token.json"
VIDEOS_DIR = (BASE / "data" / "videos").resolve()


def _client_config():
    client_id = secret("YOUTUBE_CLIENT_ID") or setting("youtube_client_id")
    client_secret = (
        secret("YOUTUBE_CLIENT_SECRET")
        or setting("youtube_client_secret")
    )

    if not client_id or not client_secret:
        raise RuntimeError(
            "Configure o Client ID e o Client Secret do Google em Configurações."
        )

    return {
        "installed": {
            "client_id": client_id,
            "client_secret": client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": ["http://localhost"],
        }
    }


_slot_local = threading.local()


@contextlib.contextmanager
def use_slot(slot):
    """Publica com o canal YouTube do slot indicado (por thread)."""
    previous = getattr(_slot_local, "slot", None)
    _slot_local.slot = int(slot) if slot else None
    try:
        yield
    finally:
        _slot_local.slot = previous


def _slot1_token_path():
    """Token do canal YouTube 1 gravado pela tela de integrações."""
    try:
        from modules.integrations import youtube_token_path
        return youtube_token_path(1)
    except Exception:
        return None


def _token_path():
    """Token mais recente entre o legado e o da integração 1.

    A tela de integrações e o fluxo antigo gravavam em arquivos diferentes; reconectar por um
    deles deixava a publicação usando o token velho. Vale o arquivo alterado por último.
    """
    slot = getattr(_slot_local, "slot", None)
    if slot and slot != 1:
        from modules.integrations import youtube_token_path
        return youtube_token_path(slot)
    candidates = [p for p in (TOKEN_PATH, _slot1_token_path()) if p is not None and p.is_file()]
    if not candidates:
        return TOKEN_PATH
    return max(candidates, key=lambda p: p.stat().st_mtime)


def _write_token(path, credentials):
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    path.write_text(credentials.to_json(), encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _save_credentials(credentials, path=None):
    """Grava no arquivo em uso e mantém o outro em sincronia."""
    target = path or _token_path()
    _write_token(target, credentials)
    slot1 = _slot1_token_path()
    if target not in (TOKEN_PATH, slot1):
        return  # canal de outro slot: nunca copia o token para os arquivos do canal 1
    other = slot1 if target == TOKEN_PATH else TOKEN_PATH
    if other is not None and other != target and other.is_file():
        _write_token(other, credentials)


def _credentials():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    path = _token_path()
    if not path.is_file():
        raise RuntimeError(
            "Canal YouTube ainda não conectado. Use Conectar YouTube em Configurações."
        )

    credentials = Credentials.from_authorized_user_file(
        str(path),
        SCOPES,
    )

    if credentials.expired and credentials.refresh_token:
        try:
            credentials.refresh(Request())
        except Exception as exc:
            raise RuntimeError(
                "Autorização YouTube expirada ou revogada. Conecte novamente em Configurações "
                "(se o app OAuth do Google está em modo Testing, o token vale só 7 dias). "
                f"Detalhe: {exc}"
            ) from exc
        _save_credentials(credentials, path)

    if not credentials.valid:
        raise RuntimeError(
            "Autorização YouTube expirada. Conecte novamente em Configurações."
        )

    return credentials


def connect_youtube():
    """Abre o navegador para autorizar o canal Google localmente."""
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build

    flow = InstalledAppFlow.from_client_config(
        _client_config(),
        SCOPES,
    )

    credentials = flow.run_local_server(
        host="127.0.0.1",
        port=0,
        open_browser=True,
        access_type="offline",
        prompt="consent",
    )

    _write_token(TOKEN_PATH, credentials)
    slot1 = _slot1_token_path()
    if slot1 is not None:
        _write_token(slot1, credentials)

    service = build(
        "youtube",
        "v3",
        credentials=credentials,
        cache_discovery=False,
    )

    response = service.channels().list(
        part="snippet",
        mine=True,
    ).execute()

    channels = response.get("items", [])
    if not channels:
        raise RuntimeError(
            "A conta Google foi autorizada, mas não encontrei um canal YouTube."
        )

    return channels[0]["snippet"]["title"]


def youtube_connection():
    """Retorna o nome do canal conectado, se a autorização for válida."""
    try:
        from googleapiclient.discovery import build

        credentials = _credentials()
        service = build(
            "youtube",
            "v3",
            credentials=credentials,
            cache_discovery=False,
        )

        response = service.channels().list(
            part="snippet",
            mine=True,
        ).execute()

        channels = response.get("items", [])
        if not channels:
            return None

        return channels[0]["snippet"]["title"]

    except Exception:
        return None


UPLOAD_LIMIT_HOURS = 12
UPLOAD_LIMIT_MESSAGE = (
    "O YouTube bloqueou novos envios: o canal atingiu o limite de vídeos que pode enviar "
    "(uploadLimitExceeded). O limite costuma liberar em até 24 horas; verificar o canal por "
    "telefone em youtube.com/verify aumenta esse limite. O vídeo continua aprovado e será "
    "reenviado automaticamente."
)


def is_upload_limit_error(exc):
    """True quando o erro da API é o limite de envios do canal (e não cota da API nem token)."""
    raw = getattr(exc, "content", b"")
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "ignore")
    return "uploadLimitExceeded" in f"{exc} {raw}"


def publish_youtube_video(video_path, title, description):
    """Envia um MP4 ao canal YouTube após a aprovação registrada no banco."""
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload

    path = Path(video_path).expanduser().resolve()

    if VIDEOS_DIR not in path.parents or not path.is_file():
        raise RuntimeError(
            "Vídeo inválido ou fora da pasta local de vídeos."
        )

    if path.suffix.lower() != ".mp4":
        raise RuntimeError("O arquivo precisa estar no formato MP4.")

    privacy = setting("youtube_privacy_status", "private")
    if privacy not in ("private", "unlisted", "public"):
        privacy = "private"

    credentials = _credentials()

    service = build(
        "youtube",
        "v3",
        credentials=credentials,
        cache_discovery=False,
    )

    body = {
        "snippet": {
            "title": str(title or "Vídeo KedaStore")[:100],
            "description": str(description or "")[:5000],
            "categoryId": "22",
        },
        "status": {
            "privacyStatus": privacy,
            "selfDeclaredMadeForKids": False,
        },
    }

    media = MediaFileUpload(
        str(path),
        mimetype="video/mp4",
        resumable=True,
        chunksize=8 * 1024 * 1024,
    )

    request = service.videos().insert(
        part="snippet,status",
        body=body,
        media_body=media,
    )

    result = None

    while result is None:
        _, result = request.next_chunk()

    video_id = result.get("id")
    if not video_id:
        raise RuntimeError(
            "O YouTube não retornou o ID do vídeo enviado."
        )

    return video_id, privacy
