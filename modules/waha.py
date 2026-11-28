"""Cliente mínimo da API local WAHA."""
import requests
from modules.db import setting, secret


def _base():
    return (secret("WAHA_BASE_URL") or setting("waha_base_url", "http://127.0.0.1:3000")).rstrip("/")


def _session():
    return setting("waha_session", "default") or "default"


def _headers():
    key = secret("WAHA_API_KEY") or setting("waha_api_key")
    return {"X-Api-Key": key} if key else {}


def _request(method, path, timeout=30, **kwargs):
    response = requests.request(method, _base() + path, headers=_headers(), timeout=timeout, **kwargs)
    if not response.ok:
        raise RuntimeError(f"WAHA HTTP {response.status_code}: {response.text[:300]}")
    try:
        return response.json()
    except ValueError:
        return {}


def test_connection():
    return _request("GET", "/api/sessions")


def start_session():
    try:
        return _request("POST", "/api/sessions/start", json={"name": _session()})
    except RuntimeError as exc:
        if "already" in str(exc).lower() or "working" in str(exc).lower():
            return session_status()
        raise


def qr_code():
    response = requests.get(_base() + f"/api/{_session()}/auth/qr", headers=_headers(), timeout=20)
    if not response.ok:
        raise RuntimeError(f"WAHA QR HTTP {response.status_code}: {response.text[:250]}")
    content_type = response.headers.get("content-type", "")
    if "image/" in content_type:
        return response.content
    try:
        data = response.json()
    except ValueError:
        return response.content
    import base64
    value = data.get("value") or data.get("qr") or data.get("data") or ""
    if isinstance(value, str) and value.startswith("data:image") and "," in value:
        value = value.split(",", 1)[1]
    if isinstance(value, str):
        try:
            return base64.b64decode(value)
        except Exception:
            return value
    return value


def session_status():
    return _request("GET", f"/api/sessions/{_session()}")


def send_text(chat_id, text):
    return _request("POST", "/api/sendText", json={
        "session": _session(), "chatId": chat_id, "text": text
    })


def send_image(chat_id, image_path, caption=""):
    from pathlib import Path
    p = Path(image_path)
    if not p.is_file():
        raise RuntimeError("Imagem não encontrada para envio pelo WhatsApp.")
    with p.open("rb") as f:
        return _request("POST", "/api/sendImage", data={
            "session": _session(), "chatId": chat_id, "caption": caption
        }, files={"file": (p.name, f, "application/octet-stream")})


def send_video(chat_id, video_path, caption=""):
    """Envia MP4 pelo WAHA usando o corpo JSON documentado pela API."""
    import base64
    from pathlib import Path

    p = Path(video_path).expanduser()
    if not p.is_file() or p.suffix.lower() != ".mp4":
        raise RuntimeError("Vídeo MP4 não encontrado para envio pelo WhatsApp.")

    if p.stat().st_size == 0:
        raise RuntimeError("O arquivo de vídeo está vazio.")

    data = base64.b64encode(p.read_bytes()).decode("ascii")
    return _request(
        "POST",
        "/api/sendVideo",
        timeout=180,
        json={
            "session": _session(),
            "chatId": chat_id,
            "caption": caption,
            "asNote": False,
            "file": {
                "mimetype": "video/mp4",
                "filename": p.name,
                "data": data,
            },
        },
    )


def send_offer(text, photo=None, chat_id=None):
    chat_id = chat_id or setting("waha_chat_id")
    if not chat_id:
        raise RuntimeError("Configure o destino padrão do WhatsApp em Configurações.")
    if photo:
        return send_image(chat_id, photo, text)
    return send_text(chat_id, text)
