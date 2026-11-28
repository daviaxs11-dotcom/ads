import json
import shutil
from pathlib import Path
from urllib.parse import urlparse
import sys

BASE = Path(__file__).resolve().parents[1]
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

from modules.db import query
from modules.images import split_images
OUTPUT = BASE / "catalog_site"
IMG_DIR = (BASE / "data" / "images").resolve()
PUBLIC_IMAGES = OUTPUT / "images"

OUTPUT.mkdir(exist_ok=True)
PUBLIC_IMAGES.mkdir(parents=True, exist_ok=True)

products = query("""
    SELECT id, title, price, ml_url, images, category
    FROM products
    WHERE status = 'Ativo'
    ORDER BY id DESC
""")

catalog = []
copied = set()
skipped_no_link = 0

for product in products:
    url = (product.get("ml_url") or "").strip()
    parsed = urlparse(url)

    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        skipped_no_link += 1
        continue

    photo_url = ""

    for raw in split_images(product.get("images")):
        try:
            source = Path(raw).expanduser()
            if not source.is_absolute():
                source = BASE / source  # caminhos relativos valem a partir da raiz do projeto, não do cwd
            source = source.resolve()
            source.relative_to(IMG_DIR)

            # O catálogo público aceita somente fotografias.
            if source.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}:
                continue

            if not source.is_file():
                continue

            filename = f"{product['id']}_{source.name}"
            destination = PUBLIC_IMAGES / filename

            if filename not in copied:
                shutil.copy2(source, destination)
                copied.add(filename)

            photo_url = f"images/{filename}"
            break
        except (ValueError, OSError):
            continue

    catalog.append({
        "id": product["id"],
        "title": product.get("title") or "Produto KedaStore",
        "price": product.get("price") or "",
        "url": url,
        "image": photo_url,
        "category": product.get("category") or "",
    })

# remove fotos de produtos que saíram do catálogo (arquivados/sem link)
for old in PUBLIC_IMAGES.iterdir():
    if old.is_file() and old.name not in copied:
        old.unlink()

_tmp = OUTPUT / "products.json.tmp"
_tmp.write_text(json.dumps(catalog, ensure_ascii=False, indent=2), encoding="utf-8")
_tmp.replace(OUTPUT / "products.json")  # escrita atômica: o site nunca lê JSON pela metade


print("Catálogo gerado em:", OUTPUT)
print("Produtos exportados:", len(catalog))
print("Fotos copiadas:", len(copied))
print("Produtos sem foto:", sum(not p["image"] for p in catalog))
print("Produtos ignorados por não terem link http(s):", skipped_no_link)
