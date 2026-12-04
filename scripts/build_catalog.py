import json
import shutil
from pathlib import Path
import sys

BASE = Path(__file__).resolve().parents[1]
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

from modules.db import query
from modules.images import split_images
from modules.product_validation import validate_catalog_product

OUTPUT = BASE / "catalog_site"
IMG_DIR = (BASE / "data" / "images").resolve()
PUBLIC_IMAGES = OUTPUT / "images"

OUTPUT.mkdir(exist_ok=True)
PUBLIC_IMAGES.mkdir(parents=True, exist_ok=True)

products = query("""
    SELECT id, title, price, ml_url, description, images, category, status
    FROM products
    ORDER BY id DESC
""")

catalog = []
copied = set()
skipped = []

for product in products:
    product["image_paths"] = split_images(product.get("images"))

    errors, photos = validate_catalog_product(
        product,
        BASE,
        IMG_DIR,
    )

    if errors:
        skipped.append((product["id"], errors))
        continue

    source = photos[0]
    filename = f"{product['id']}_{source.name}"
    destination = PUBLIC_IMAGES / filename

    if filename not in copied:
        shutil.copy2(source, destination)
        copied.add(filename)

    catalog.append({
        "id": product["id"],
        "title": product["title"].strip(),
        "price": str(product["price"]).strip(),
        "url": product["ml_url"].strip(),
        "image": f"images/{filename}",
        "category": product.get("category") or "",
    })

# Não substituir o catálogo atual por uma lista vazia.
if not catalog:
    raise SystemExit(
        "ERRO: nenhum produto válido. Catálogo anterior preservado; deploy cancelado."
    )

# Remove imagens antigas que não pertencem mais a produtos válidos.
for old in PUBLIC_IMAGES.iterdir():
    if old.is_file() and old.name not in copied:
        old.unlink()

# Escrita atômica: o site nunca lê um JSON pela metade.
temporary = OUTPUT / "products.json.tmp"
temporary.write_text(
    json.dumps(catalog, ensure_ascii=False, indent=2),
    encoding="utf-8",
)
temporary.replace(OUTPUT / "products.json")

print("Catálogo local gerado:", OUTPUT)
print("Produtos aprovados para o site:", len(catalog))
print("Fotos copiadas:", len(copied))
print("Produtos bloqueados:", len(skipped))

for pid, errors in skipped:
    print(f"  Produto #{pid}: {'; '.join(errors)}")

print("Deploy automático não executado.")
