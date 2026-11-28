"""Armazenamento e preparação local de imagens dos produtos."""
from pathlib import Path
from io import BytesIO
from zipfile import ZipFile, ZIP_DEFLATED
import uuid

from modules.db import BASE

IMG_DIR = BASE / "data" / "images"
IMG_DIR.mkdir(parents=True, exist_ok=True)


def split_images(value):
    if not value:
        return []
    if isinstance(value, (list, tuple)):
        return [str(x) for x in value if x]
    raw = str(value).strip()
    if raw.startswith("["):
        try:
            import json
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return [str(x) for x in parsed if x]
        except (ValueError, TypeError):
            pass
    return [x for x in raw.split("|") if x]


def join_images(paths):
    return "|".join(str(Path(x)) for x in (paths or []) if x)


def save_uploads(files):
    saved = []
    for item in files or []:
        if not item:
            continue
        name = Path(getattr(item, "name", "imagem.jpg")).name
        ext = Path(name).suffix.lower()
        if ext not in {".jpg", ".jpeg", ".png", ".webp"}:
            continue
        target = IMG_DIR / f"{uuid.uuid4().hex}{ext}"
        target.write_bytes(item.getvalue() if hasattr(item, "getvalue") else item.read())
        saved.append(str(target))
    return saved


def delete_files(paths):
    for item in paths or []:
        try:
            p = Path(item).resolve()
            if p.parent == IMG_DIR.resolve() and p.is_file():
                p.unlink()
        except OSError:
            pass


def platform_images(product, channel):
    paths = [Path(x) for x in split_images((product or {}).get("images"))]
    paths = [x for x in paths if x.is_file()]
    return paths[:1] if channel == "stores" else paths


def images_zip_bytes(paths):
    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        for path in paths or []:
            p = Path(path)
            if p.is_file():
                archive.write(p, p.name)
    return buffer.getvalue()
