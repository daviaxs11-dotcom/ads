"""Cliente da API local WAHA, com recuperação de sessões em FAILED."""
import base64
import time
from urllib.parse import quote

import requests
from modules.db import setting, secret


def _base():
    return (
        secret("WAHA_BASE_URL")
        or setting("waha_base_url", "http://127.0.0.1:3000")
    ).rstrip("/")


def _session():
    return setting("waha_session", "default") or "default"


def _session_path():
    return quote(_session(), safe="")


def _headers():
    key = secret("WAHA_API_KEY") or setting("waha_api_key")
    return {"X-Api-Key": key} if key else {}


def _request(method, path, timeout=30, **kwargs):
    response = requests.request(
        method,
        _base() + path,
        headers=_headers(),
        timeout=timeout,
        **kwargs,
    )
    if not response.ok:
        raise RuntimeError(
            f"WAHA HTTP {response.status_code}: {response.text[:300]}"
        )
    try:
        return response.json()
    except ValueError:
        return {}


def test_connection():
    return _request("GET", "/api/sessions")


def session_status():
    return _request("GET", f"/api/sessions/{_session_path()}")


def _status_value(data):
    return (
        data.get("status", "UNKNOWN")
        if isinstance(data, dict)
        else str(data)
    ).upper()


def start_session():
    """
    Prepara a sessão para autenticação.
    Se estiver FAILED, reinicia sem apagar as credenciais persistidas.
    """
    status = session_status()
    state = _status_value(status)

    if state == "WORKING" or state == "SCAN_QR_CODE":
        return status

    if state == "FAILED":
        _request(
            "POST",
            f"/api/sessions/{_session_path()}/restart",
            timeout=60,
        )
    elif state in ("STOPPED", "UNKNOWN"):
        _request(
            "POST",
            f"/api/sessions/{_session_path()}/start",
            timeout=60,
        )

    # A inicialização do mecanismo pode levar alguns segundos.
    deadline = time.monotonic() + 40
    last_status = status

    while time.monotonic() < deadline:
        time.sleep(1)
        last_status = session_status()
        state = _status_value(last_status)

        if state in ("WORKING", "SCAN_QR_CODE"):
            return last_status

        if state == "FAILED":
            raise RuntimeError(
                "O WAHA continuou em FAILED mesmo após reiniciar a sessão. "
                "Verifique os logs do container antes de tentar novo pareamento."
            )

    state = _status_value(last_status)
    raise RuntimeError(
        f"Tempo esgotado aguardando o WAHA. Status atual: {state}. "
        "Verifique se o container está saudável."
    )


def qr_code():
    # O endpoint de QR só deve ser chamado quando a sessão pedir autenticação.
    status = session_status()
    state = _status_value(status)

    if state == "WORKING":
        raise RuntimeError("O WhatsApp já está conectado; não é necessário QR Code.")

    if state != "SCAN_QR_CODE":
        raise RuntimeError(
            f"A sessão ainda não está pronta para QR Code (status: {state}). "
            "Aguarde e tente novamente."
        )

    response = requests.get(
        _base() + f"/api/{_session_path()}/auth/qr",
        headers={**_headers(), "Accept": "image/png"},
        timeout=30,
    )

    if not response.ok:
        # O estado pode mudar entre a consulta e a leitura do QR.
        current = session_status()
        current_state = _status_value(current)
        if current_state == "WORKING":
            raise RuntimeError("O WhatsApp conectou durante a solicitação do QR Code.")
        raise RuntimeError(
            f"WAHA QR HTTP {response.status_code}: {response.text[:250]} "
            f"(status atual: {current_state})"
        )

    content_type = response.headers.get("content-type", "")

    if "image/" in content_type:
        return response.content

    try:
        data = response.json()
    except ValueError:
        return response.content

    value = data.get("data") or data.get("value") or data.get("qr") or ""

    if isinstance(value, str):
        if value.startswith("data:image") and "," in value:
            value = value.split(",", 1)[1]
        try:
            return base64.b64decode(value)
        except Exception:
            raise RuntimeError("O WAHA respondeu, mas o QR Code veio em formato inválido.")

    raise RuntimeError("O WAHA não retornou os dados do QR Code.")


def prepare_qr_code():
    """Retorna o status e, quando necessário, a imagem do QR Code."""
    status = start_session()
    state = _status_value(status)

    if state == "WORKING":
        return status, None

    if state != "SCAN_QR_CODE":
        raise RuntimeError(f"Status inesperado ao preparar QR Code: {state}")

    return status, qr_code()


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
