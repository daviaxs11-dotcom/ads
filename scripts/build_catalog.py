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

(OUTPUT / "index.html").write_text("""<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#171717">
<meta name="description" content="Encontre ofertas e produtos selecionados pela KedaStore. Compre diretamente pelo Mercado Livre.">
<title>KedaStore | Ofertas e produtos</title>
<link rel="preconnect" href="https://http2.mlstatic.com">
<style>
:root {
  color-scheme: light;
  --yellow: #ffe600;
  --dark: #171717;
  --muted: #686868;
  --bg: #f5f5f5;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  background: var(--bg);
  color: var(--dark);
  font-family: Inter, Arial, sans-serif;
}
header {
  background: var(--dark);
  color: white;
  padding: 30px 18px 26px;
  text-align: center;
}
.brand {
  font-size: 32px;
  font-weight: 900;
  letter-spacing: -1.5px;
}
.brand span { color: var(--yellow); }
header p {
  margin: 9px 0 0;
  color: #ddd;
  font-size: 14px;
}
main {
  width: min(1100px, 100%);
  margin: auto;
  padding: 22px 15px 45px;
}
.intro { margin-bottom: 20px; }
.intro h1 { font-size: 23px; margin: 0 0 7px; }
.intro p { margin: 0; color: var(--muted); font-size: 14px; }
.search {
  width: 100%;
  padding: 15px 16px;
  border: 1px solid #ddd;
  border-radius: 13px;
  background: white;
  font-size: 16px;
  outline-color: #777;
  margin: 20px 0;
}
.count { color: var(--muted); font-size: 13px; margin: 0 0 13px; }
.grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}
.card {
  background: white;
  border-radius: 15px;
  overflow: hidden;
  box-shadow: 0 2px 9px #0000000c;
  display: flex;
  flex-direction: column;
  min-width: 0;
}
.photo {
  width: 100%;
  aspect-ratio: 1 / 1;
  object-fit: contain;
  background: white;
  padding: 8px;
}
.no-photo {
  aspect-ratio: 1 / 1;
  display: grid;
  place-items: center;
  color: #999;
  background: #eee;
  font-size: 13px;
}
.info {
  padding: 11px;
  display: flex;
  flex-direction: column;
  flex: 1;
  gap: 9px;
}
.name {
  font-size: 13px;
  line-height: 1.4;
  font-weight: 650;
  overflow-wrap: anywhere;
}
.price {
  font-size: 17px;
  font-weight: 850;
  margin-top: auto;
}
.buy {
  display: block;
  text-align: center;
  text-decoration: none;
  background: var(--yellow);
  color: #171717;
  font-size: 12px;
  font-weight: 900;
  padding: 13px 7px;
  border-radius: 10px;
}
.buy:focus-visible, .search:focus-visible {
  outline: 3px solid #555;
  outline-offset: 3px;
}
.empty {
  text-align: center;
  color: var(--muted);
  padding: 35px 10px;
  grid-column: 1 / -1;
}
footer {
  text-align: center;
  color: var(--muted);
  font-size: 12px;
  padding: 25px 12px;
}
@media (min-width: 650px) {
  .grid { grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 18px; }
  .name { font-size: 14px; }
  .info { padding: 14px; }
}
@media (min-width: 950px) {
  .grid { grid-template-columns: repeat(4, minmax(0, 1fr)); }
}
</style>
</head>
<body>
<header>
  <div class="brand">Keda<span>Store</span></div>
  <p>Ofertas selecionadas para você</p>
</header>
<main>
  <section class="intro">
    <h1>Encontre sua próxima compra</h1>
    <p>Confira os produtos e compre diretamente pelo Mercado Livre.</p>
  </section>
  <label for="search" style="font-weight:700;font-size:14px">Buscar produto</label>
  <input id="search" class="search" type="search"
    placeholder="Digite o nome do produto..." autocomplete="off">
  <p id="count" class="count" aria-live="polite">Carregando produtos...</p>
  <section id="products" class="grid" aria-label="Produtos da KedaStore"></section>
</main>
<footer>
  KedaStore · Você será direcionado ao Mercado Livre para realizar sua compra.
</footer>
<script src="app.js"></script>
</body>
</html>
""", encoding="utf-8")

(OUTPUT / "app.js").write_text("""
const grid = document.getElementById("products");
const search = document.getElementById("search");
const count = document.getElementById("count");
let products = [];

function render() {
  const term = search.value.trim().toLocaleLowerCase("pt-BR");
  const filtered = products.filter(p =>
    (p.title || "").toLocaleLowerCase("pt-BR").includes(term)
  );

  count.textContent = `${filtered.length} produto(s) encontrado(s)`;
  grid.replaceChildren();

  if (!filtered.length) {
    const empty = document.createElement("p");
    empty.className = "empty";
    empty.textContent = "Nenhum produto encontrado. Tente outra busca.";
    grid.appendChild(empty);
    return;
  }

  for (const product of filtered) {
    const card = document.createElement("article");
    card.className = "card";

    if (product.image) {
      const img = document.createElement("img");
      img.className = "photo";
      img.src = product.image;
      img.alt = product.title;
      img.loading = "lazy";
      img.onerror = () => {
        const placeholder = document.createElement("div");
        placeholder.className = "no-photo";
        placeholder.textContent = "Foto indisponível";
        img.replaceWith(placeholder);
      };
      card.appendChild(img);
    } else {
      const placeholder = document.createElement("div");
      placeholder.className = "no-photo";
      placeholder.textContent = "Foto indisponível";
      card.appendChild(placeholder);
    }

    const info = document.createElement("div");
    info.className = "info";

    const name = document.createElement("div");
    name.className = "name";
    name.textContent = product.title;
    info.appendChild(name);

    if (product.price) {
      const price = document.createElement("div");
      price.className = "price";
      price.textContent = product.price;
      info.appendChild(price);
    }

    const link = document.createElement("a");
    link.className = "buy";
    link.href = product.url;
    link.target = "_blank";
    link.rel = "noopener noreferrer sponsored";
    link.textContent = "COMPRAR NO MERCADO LIVRE ↗";
    info.appendChild(link);

    card.appendChild(info);
    grid.appendChild(card);
  }
}

fetch("products.json")
  .then(response => {
    if (!response.ok) throw new Error("Não foi possível carregar os produtos");
    return response.json();
  })
  .then(data => {
    products = data;
    render();
  })
  .catch(() => {
    count.textContent = "Não foi possível carregar os produtos.";
  });

search.addEventListener("input", render);
""", encoding="utf-8")

print("Catálogo gerado em:", OUTPUT)
print("Produtos exportados:", len(catalog))
print("Fotos copiadas:", len(copied))
print("Produtos sem foto:", sum(not p["image"] for p in catalog))
print("Produtos ignorados por não terem link http(s):", skipped_no_link)
