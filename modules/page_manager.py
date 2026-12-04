"""Cadastro, roteamento e fila independente para as 15 páginas/canais nichados.

Esta primeira etapa separa destinos, credenciais e publicações por página.
A publicação efetiva continua usando os conectores existentes até a etapa de
integração dos adaptadores Meta/YouTube por destino.
"""
import json
import re
import sqlite3
from datetime import datetime
from pathlib import Path

from modules.db import BASE, conn, query, execute, run

PLATFORMS = {
    "Facebook": ["Eletrônicos", "Casa e decoração", "Beleza", "Moda", "Infantil"],
    "Instagram": ["Moda feminina", "Beleza e cuidados pessoais", "Decoração", "Acessórios", "Achadinhos"],
    "YouTube": ["Ofertas e promoções", "Tecnologia", "Casa e utilidades", "Beleza", "Produtos curiosos"],
}

# Termos iniciais editáveis no cadastro de cada página. Não são regras rígidas.
DEFAULT_KEYWORDS = {
    "Eletrônicos": "eletronico,eletrônicos,celular,smartphone,fone,notebook,computador",
    "Casa e decoração": "casa,decoração,decoracao,cozinha,móveis,movel,organização",
    "Beleza": "beleza,maquiagem,skincare,perfume,cosmético",
    "Moda": "moda,roupa,vestido,camisa,calça,sapato",
    "Infantil": "infantil,bebê,bebe,criança,brinquedo",
    "Moda feminina": "moda feminina,roupa feminina,vestido,bolsa,sapato feminino",
    "Beleza e cuidados pessoais": "beleza,cuidados pessoais,maquiagem,skincare,cabelo",
    "Decoração": "decoração,decoracao,quadro,vaso,luminária,iluminação",
    "Acessórios": "acessório,acessorio,bijuteria,relógio,óculos,bolsa",
    "Achadinhos": "oferta,promoção,promocao,desconto,achadinho,barato",
    "Ofertas e promoções": "oferta,promoção,promocao,desconto,cupom,liquidação",
    "Tecnologia": "tecnologia,eletrônico,eletronico,celular,smartphone,gadget",
    "Casa e utilidades": "casa,utilidade,cozinha,limpeza,organização",
    "Produtos curiosos": "curioso,criativo,diferente,inovador,gadget,novidade",
}

def ensure_tables():
    with conn() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS publishing_pages(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            platform TEXT NOT NULL,
            niche TEXT NOT NULL,
            name TEXT NOT NULL,
            external_id TEXT,
            instagram_user_id TEXT,
            google_client_id TEXT,
            google_client_secret TEXT,
            meta_access_token TEXT,
            keywords TEXT NOT NULL DEFAULT '',
            description_template TEXT NOT NULL DEFAULT '',
            hashtags TEXT NOT NULL DEFAULT '',
            enabled INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(platform, niche)
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS page_publications(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            page_id INTEGER NOT NULL,
            product_id INTEGER NOT NULL,
            source_publication_id INTEGER,
            caption TEXT NOT NULL,
            media_path TEXT,
            media_type TEXT,
            scheduled_at TEXT,
            status TEXT NOT NULL DEFAULT 'Na fila',
            external_id TEXT,
            error TEXT,
            created_at TEXT NOT NULL,
            published_at TEXT,
            FOREIGN KEY(page_id) REFERENCES publishing_pages(id),
            FOREIGN KEY(product_id) REFERENCES products(id),
            UNIQUE(page_id, source_publication_id)
        )""")
        c.execute("CREATE INDEX IF NOT EXISTS idx_pagepub_status ON page_publications(status)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_pagepub_page ON page_publications(page_id)")
        try:
            c.execute("PRAGMA foreign_keys=ON")
        except sqlite3.Error:
            pass
        c.commit()
    try:
        (BASE / "data").mkdir(exist_ok=True)
        (BASE / "data" / "fashion_ads.db").chmod(0o600)
    except OSError:
        pass

def seed_default_pages():
    ensure_tables()
    now = datetime.now().isoformat(timespec="seconds")
    for platform, niches in PLATFORMS.items():
        for niche in niches:
            exists = query("SELECT id FROM publishing_pages WHERE platform=? AND niche=?", (platform, niche))
            if not exists:
                run("""INSERT INTO publishing_pages(
                    platform,niche,name,keywords,created_at,updated_at
                ) VALUES(?,?,?,?,?,?)""",
                    (platform, niche, f"{platform} — {niche}", DEFAULT_KEYWORDS.get(niche, ""), now, now))

def list_pages(platform=None, enabled_only=False):
    ensure_tables()
    sql = "SELECT * FROM publishing_pages WHERE 1=1"
    args = []
    if platform:
        sql += " AND platform=?"
        args.append(platform)
    if enabled_only:
        sql += " AND enabled=1"
    return query(sql + " ORDER BY CASE platform WHEN 'Facebook' THEN 1 WHEN 'Instagram' THEN 2 ELSE 3 END, id", args)

def save_page(page_id=None, **fields):
    ensure_tables()
    allowed = {
        "name", "external_id", "instagram_user_id", "google_client_id",
        "google_client_secret", "meta_access_token", "keywords",
        "description_template", "hashtags", "enabled"
    }
    data = {k: v for k, v in fields.items() if k in allowed}
    if not data:
        raise ValueError("Nenhum campo válido informado.")
    data["updated_at"] = datetime.now().isoformat(timespec="seconds")
    if page_id:
        sets = ",".join(f"{k}=?" for k in data)
        execute(f"UPDATE publishing_pages SET {sets} WHERE id=?", tuple(data.values()) + (page_id,))
        return page_id
    platform, niche = fields.get("platform"), fields.get("niche")
    if platform not in PLATFORMS or niche not in PLATFORMS[platform]:
        raise ValueError("Plataforma ou nicho inválido.")
    data.update(platform=platform, niche=niche, created_at=data["updated_at"])
    cols = ",".join(data)
    marks = ",".join("?" for _ in data)
    try:
        return run(f"INSERT INTO publishing_pages({cols}) VALUES({marks})", tuple(data.values()))
    except Exception as exc:
        raise ValueError(f"Não foi possível cadastrar a página: {exc}") from exc

def page_by_id(page_id):
    rows = query("SELECT * FROM publishing_pages WHERE id=?", (page_id,))
    return rows[0] if rows else None

def set_enabled(page_id, enabled):
    execute("UPDATE publishing_pages SET enabled=?,updated_at=? WHERE id=?",
            (1 if enabled else 0, datetime.now().isoformat(timespec="seconds"), page_id))

def _norm(text):
    import unicodedata
    text = unicodedata.normalize("NFKD", str(text or "").lower())
    return "".join(ch for ch in text if not unicodedata.combining(ch))

def matching_pages(product, platform=None):
    """Retorna destinos ativos cujas palavras-chave aparecem no produto."""
    seed_default_pages()
    haystack = _norm(" ".join(str(product.get(k) or "") for k in ("title", "description", "category")))
    result = []
    for page in list_pages(platform=platform, enabled_only=True):
        terms = [_norm(x.strip()) for x in (page.get("keywords") or "").split(",") if x.strip()]
        if any(term and term in haystack for term in terms):
            result.append(page)
    return result

def enqueue_for_pages(product, source_publication, page_ids=None, platform=None):
    """Cria entradas independentes na fila, sem duplicar destino/publicação."""
    seed_default_pages()
    if not product or not product.get("id"):
        raise ValueError("Produto inválido.")
    if page_ids is not None:
        pages = [p for p in list_pages(enabled_only=True) if p["id"] in set(page_ids)]
    else:
        pages = matching_pages(product, platform=platform)
    caption = (source_publication or {}).get("caption") or ""
    if not caption.strip():
        raise ValueError("A publicação de origem não possui descrição.")
    # O YouTube só recebe destino se houver um MP4 válido, inclusive quando
    # o usuário seleciona destinos manualmente.
    pages = [
        page for page in pages
        if page["platform"] != "YouTube"
        or (
            (source_publication or {}).get("media_type") == "video"
            and str((source_publication or {}).get("media_path") or "").lower().endswith(".mp4")
            and Path(str((source_publication or {}).get("media_path"))).is_file()
        )
    ]
    now = datetime.now().isoformat(timespec="seconds")
    created = []
    for page in pages:
        try:
            pid = run("""INSERT INTO page_publications(
                page_id,product_id,source_publication_id,caption,media_path,media_type,
                scheduled_at,status,created_at
            ) VALUES(?,?,?,?,?,?,?,?,?)""",
                (page["id"], product["id"], (source_publication or {}).get("id"),
                 caption, (source_publication or {}).get("media_path"),
                 (source_publication or {}).get("media_type"), None, "Na fila", now))
            created.append(pid)
        except Exception as exc:
            if "UNIQUE" not in str(exc).upper():
                raise
    return created

def page_queue(page_id=None, limit=200):
    ensure_tables()
    sql = """SELECT q.*,p.title AS product_title,g.platform,g.niche,g.name AS page_name
             FROM page_publications q
             JOIN products p ON p.id=q.product_id
             JOIN publishing_pages g ON g.id=q.page_id"""
    args = []
    if page_id:
        sql += " WHERE q.page_id=?"
        args.append(page_id)
    return query(sql + " ORDER BY q.id DESC LIMIT ?", tuple(args) + (limit,))

def update_queue_item(item_id, status, error=None, external_id=None):
    allowed = {"Na fila", "Agendado", "Publicando", "Publicado", "Falha", "Ignorado"}
    if status not in allowed:
        raise ValueError("Status de publicação inválido.")
    now = datetime.now().isoformat(timespec="seconds")
    execute("""UPDATE page_publications SET status=?,error=?,external_id=COALESCE(?,external_id),
               published_at=CASE WHEN ?='Publicado' THEN ? ELSE published_at END WHERE id=?""",
             (status, error, external_id, status, now, item_id))
