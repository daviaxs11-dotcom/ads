from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlparse


SECURITY_TITLES = (
    "por segurança, complete esta etapa",
    "estamos realizando uma verificação de segurança",
    "verificação de segurança",
)


def valid_price(value):
    raw = str(value or "").strip()
    raw = raw.replace("R$", "").replace(" ", "")

    if not raw:
        return False

    if "," in raw:
        raw = raw.replace(".", "").replace(",", ".")

    try:
        return Decimal(raw) > 0
    except (InvalidOperation, ValueError):
        return False


def validate_catalog_product(product, base, image_dir):
    errors = []

    if product.get("status") != "Ativo":
        errors.append("Produto não está ativo.")

    title = str(product.get("title") or "").strip()
    if len(title) < 3:
        errors.append("Título ausente ou inválido.")
    elif any(term in title.lower() for term in SECURITY_TITLES):
        errors.append("Título contém mensagem de verificação de segurança.")

    if not valid_price(product.get("price")):
        errors.append("Preço ausente ou inválido.")

    if not str(product.get("description") or "").strip():
        errors.append("Descrição ausente.")

    url = str(product.get("ml_url") or "").strip()
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        errors.append("Link do produto inválido.")

    photos = []
    for raw in product.get("image_paths", []):
        try:
            source = Path(raw).expanduser()
            if not source.is_absolute():
                source = Path(base) / source

            source = source.resolve()
            source.relative_to(Path(image_dir).resolve())

            if (
                source.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}
                and source.is_file()
                and source.stat().st_size > 0
            ):
                photos.append(source)
        except (ValueError, OSError):
            continue

    if not photos:
        errors.append("Nenhuma foto válida encontrada.")

    return errors, photos


def validate_social_product(product, base, image_dir):
    """Valida cadastro e fotografias antes de gerar ou publicar anúncios."""
    from modules.images import split_images

    errors = []

    if not product:
        return ["Produto não encontrado."], []

    if product.get("status") != "Ativo":
        errors.append("Produto não está ativo.")

    title = str(product.get("title") or "").strip()
    if len(title) < 3:
        errors.append("Título ausente ou inválido.")
    elif any(term in title.lower() for term in SECURITY_TITLES):
        errors.append("Título contém mensagem de verificação de segurança.")

    if not valid_price(product.get("price")):
        errors.append("Preço ausente ou inválido.")

    if not str(product.get("description") or "").strip():
        errors.append("Descrição ausente.")

    url = str(product.get("ml_url") or "").strip()
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        errors.append("Link do produto inválido.")

    photos = []
    for raw in split_images(product.get("images")):
        try:
            source = Path(raw).expanduser()
            if not source.is_absolute():
                source = Path(base) / source

            source = source.resolve()
            source.relative_to(Path(image_dir).resolve())

            if (
                source.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}
                and source.is_file()
                and source.stat().st_size > 0
            ):
                photos.append(str(source))
        except (ValueError, OSError):
            continue

    if not photos:
        errors.append("Nenhuma foto válida encontrada.")

    return errors, photos
