const grid = document.getElementById("products");
const search = document.getElementById("search");
const count = document.getElementById("count");
const filters = document.getElementById("filters");
let products = [];
let activeCategory = "Todos";

function categoryName(value) {
  return String(value || "Outros").trim() || "Outros";
}

function buildFilters() {
  const categories = [...new Set(products.map(p => categoryName(p.category)))]
    .sort((a, b) => a.localeCompare(b, "pt-BR"));

  filters.replaceChildren();
  ["Todos", ...categories].forEach(category => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "filter" + (category === activeCategory ? " active" : "");
    button.textContent = category;
    button.addEventListener("click", () => {
      activeCategory = category;
      buildFilters();
      render();
    });
    filters.appendChild(button);
  });
}

function render() {
  const term = search.value.trim().toLocaleLowerCase("pt-BR");

  const filtered = products.filter(product => {
    const title = (product.title || "").toLocaleLowerCase("pt-BR");
    const category = categoryName(product.category);
    const matchesSearch = title.includes(term);
    const matchesCategory = activeCategory === "Todos" || category === activeCategory;
    return matchesSearch && matchesCategory;
  });

  count.textContent = `${filtered.length} de ${products.length} produto(s)`;
  grid.replaceChildren();

  if (!filtered.length) {
    const empty = document.createElement("div");
    empty.className = "empty";
    empty.textContent = "Não encontramos produtos com essa busca. Experimente outro termo ou categoria.";
    grid.appendChild(empty);
    return;
  }

  for (const product of filtered) {
    const card = document.createElement("article");
    card.className = "card";

    const photoArea = document.createElement("div");
    photoArea.className = "photo-area";

    const tag = document.createElement("span");
    tag.className = "product-tag";
    tag.textContent = categoryName(product.category);
    photoArea.appendChild(tag);

    if (product.image) {
      const img = document.createElement("img");
      img.className = "photo";
      img.src = product.image;
      img.alt = product.title || "Produto KedaStore";
      img.loading = "lazy";
      img.decoding = "async";
      img.onerror = () => {
        const placeholder = document.createElement("div");
        placeholder.className = "no-photo";
        placeholder.textContent = "Foto indisponível";
        img.replaceWith(placeholder);
      };
      photoArea.appendChild(img);
    } else {
      const placeholder = document.createElement("div");
      placeholder.className = "no-photo";
      placeholder.textContent = "Foto indisponível";
      photoArea.appendChild(placeholder);
    }

    const info = document.createElement("div");
    info.className = "info";

    const name = document.createElement("div");
    name.className = "name";
    name.textContent = product.title || "Produto";
    info.appendChild(name);

    if (product.price) {
      const price = document.createElement("div");
      price.className = "price";
      price.textContent = product.price;
      info.appendChild(price);
    }

    const link = document.createElement("a");
    link.className = "buy";
    link.href = product.url || "#";
    link.target = "_blank";
    link.rel = "noopener noreferrer sponsored";
    link.textContent = "COMPRAR NO MERCADO LIVRE ↗";

    if (!product.url) {
      link.removeAttribute("target");
      link.setAttribute("aria-disabled", "true");
      link.addEventListener("click", event => event.preventDefault());
    }

    info.appendChild(link);
    card.append(photoArea, info);
    grid.appendChild(card);
  }
}

document.getElementById("year").textContent = new Date().getFullYear();

fetch("products.json")
  .then(response => {
    if (!response.ok) throw new Error("Falha ao carregar produtos");
    return response.json();
  })
  .then(data => {
    products = Array.isArray(data) ? data : [];
    buildFilters();
    render();
  })
  .catch(error => {
    console.error(error);
    count.textContent = "Não foi possível carregar os produtos.";
    grid.replaceChildren();
    const empty = document.createElement("div");
    empty.className = "empty";
    empty.textContent = "O catálogo está temporariamente indisponível. Tente novamente em instantes.";
    grid.appendChild(empty);
  });

search.addEventListener("input", render);
