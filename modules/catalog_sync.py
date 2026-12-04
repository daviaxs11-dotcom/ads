import fcntl
import json
import logging
import os
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlparse

from modules.product_validation import valid_price

BASE = Path(__file__).resolve().parents[1]
DATA = BASE / "data"
RUN = BASE / ".run"
LOGS = BASE / "logs"

PENDING = DATA / "catalog_sync.pending"
LOCK = DATA / "catalog_sync.lock"

DEBOUNCE_SECONDS = 20
RETRY_SECONDS = 60
POLL_SECONDS = 3

for directory in (DATA, RUN, LOGS):
    directory.mkdir(parents=True, exist_ok=True)

logger = logging.getLogger("catalog_sync")


@contextmanager
def _file_lock():
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    with LOCK.open("a") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def request_catalog_sync():
    """Registra uma solicitação de atualização sem bloquear a interface."""
    token = f"{time.time_ns()}:{os.getpid()}"
    temporary = PENDING.with_name(
        f"{PENDING.name}.{os.getpid()}.{time.time_ns()}.tmp"
    )

    with _file_lock():
        temporary.write_text(token, encoding="utf-8")
        temporary.replace(PENDING)

    return token


def _pending_token():
    with _file_lock():
        if not PENDING.is_file():
            return None, None

        try:
            token = PENDING.read_text(encoding="utf-8")
            modified = PENDING.stat().st_mtime
            return token, modified
        except OSError:
            return None, None


def _finish_request(token):
    """Remove somente a solicitação que acabou de ser publicada."""
    with _file_lock():
        try:
            if PENDING.is_file() and PENDING.read_text(encoding="utf-8") == token:
                PENDING.unlink()
                return True
        except OSError:
            logger.exception("Não foi possível finalizar a solicitação")
    return False


def _npx_path():
    path = shutil.which("npx")
    if path:
        return path

    fallback = Path.home() / ".local" / "bin" / "npx"
    if fallback.is_file() and os.access(fallback, os.X_OK):
        return str(fallback)

    raise RuntimeError("npx não encontrado. Instale ou configure o PATH do Node.js.")


def _run_command(command, description, timeout=600):
    logger.info("%s", description)

    result = subprocess.run(
        command,
        cwd=BASE,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=timeout,
        check=False,
    )

    if result.stdout:
        for line in result.stdout.rstrip().splitlines():
            logger.info("%s", line)

    if result.returncode != 0:
        raise RuntimeError(
            f"{description} falhou com código {result.returncode}"
        )


def _validate_catalog():
    catalog_file = BASE / "catalog_site" / "products.json"
    catalog_dir = BASE / "catalog_site"
    images_dir = (catalog_dir / "images").resolve()

    if not catalog_file.is_file():
        raise RuntimeError("products.json não foi gerado.")

    try:
        catalog = json.loads(catalog_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Não foi possível ler products.json: {exc}") from exc

    if not isinstance(catalog, list):
        raise RuntimeError("products.json não contém uma lista de produtos.")

    if not catalog:
        raise RuntimeError(
            "Catálogo vazio. Deploy bloqueado; site publicado será preservado."
        )

    allowed = {".jpg", ".jpeg", ".png", ".webp"}
    ids = set()

    for index, item in enumerate(catalog, start=1):
        if not isinstance(item, dict):
            raise RuntimeError(f"Produto na posição {index} não é um objeto válido.")

        product_id = item.get("id")
        if product_id is None or str(product_id).strip() == "":
            raise RuntimeError(f"Produto na posição {index} sem ID.")

        if product_id in ids:
            raise RuntimeError(f"ID de produto duplicado: {product_id}")
        ids.add(product_id)

        title = str(item.get("title") or "").strip()
        if len(title) < 3:
            raise RuntimeError(f"Produto #{product_id} sem título válido.")

        lowered = title.lower()
        blocked = (
            "por segurança, complete esta etapa",
            "estamos realizando uma verificação de segurança",
            "verificação de segurança",
        )
        if any(term in lowered for term in blocked):
            raise RuntimeError(f"Produto #{product_id} contém título de bloqueio.")

        if not valid_price(item.get("price")):
            raise RuntimeError(f"Produto #{product_id} sem preço válido.")

        url = str(item.get("url") or "").strip()
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise RuntimeError(f"Produto #{product_id} sem link válido.")

        image = str(item.get("image") or "").strip()
        if not image:
            raise RuntimeError(f"Produto #{product_id} sem foto. Deploy bloqueado.")

        relative = Path(image)
        if relative.is_absolute() or ".." in relative.parts:
            raise RuntimeError(f"Caminho de imagem inválido: {image}")

        if relative.suffix.lower() not in allowed:
            raise RuntimeError(f"Formato não permitido no catálogo: {image}")

        image_file = (catalog_dir / relative).resolve()
        try:
            image_file.relative_to(images_dir)
        except ValueError:
            raise RuntimeError(f"Foto fora da pasta permitida: {image}")

        if not image_file.is_file() or image_file.stat().st_size == 0:
            raise RuntimeError(f"Foto ausente ou vazia: {image}")

    logger.info(
        "Catálogo validado com sucesso: %s produtos, todos com foto.",
        len(catalog),
    )

def _sync_once():
    _run_command(
        [sys.executable, str(BASE / "scripts" / "build_catalog.py")],
        "Gerando catálogo de produtos",
    )

    _validate_catalog()

    _run_command(
        [
            _npx_path(),
            "wrangler",
            "pages",
            "deploy",
            "catalog_site",
            "--project-name",
            "kedastore",
            "--branch",
            "production",
        ],
        "Publicando catálogo no Cloudflare Pages",
    )


def run_forever():
    logger.info("Sincronizador do catálogo iniciado.")

    while True:
        try:
            token, modified = _pending_token()

            if token is None:
                time.sleep(POLL_SECONDS)
                continue

            age = time.time() - modified
            if age < DEBOUNCE_SECONDS:
                time.sleep(min(POLL_SECONDS, DEBOUNCE_SECONDS - age))
                continue

            logger.info("Alteração de produto detectada. Iniciando sincronização.")
            _sync_once()

            if _finish_request(token):
                logger.info("Catálogo sincronizado com sucesso.")
            else:
                logger.info(
                    "Houve outra alteração durante o deploy; nova sincronização será feita."
                )

        except KeyboardInterrupt:
            logger.info("Sincronizador encerrado.")
            break
        except Exception:
            logger.exception(
                "Falha na sincronização. Nova tentativa em %s segundos.",
                RETRY_SECONDS,
            )
            time.sleep(RETRY_SECONDS)
