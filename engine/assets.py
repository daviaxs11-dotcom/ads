"""Gestão das fotos do produto: uma pasta por produto, nomes pelo conteúdo (sem duplicatas) e
validação antes de renderizar.

Por que existe: antes, todas as fotos de todos os produtos ficavam numa pasta só e a aba Renderização
pré-selecionava as 3 primeiras em ordem alfabética. Resultado: o roteiro era de um produto e o vídeo
saía com a foto de outro. Aqui cada foto é ligada ao produto da campanha.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from pathlib import Path

from PIL import Image

from config import PRODUCTS_DIR

EXTENSOES = (".png", ".jpg", ".jpeg", ".webp")
PASTA_ANTIGAS = "(fotos antigas, sem produto)"


def slug(texto: str, limite: int = 40) -> str:
    """'Perfume Vanillove 100ml!' -> 'perfume-vanillove-100ml' (nome seguro de pasta)."""
    t = unicodedata.normalize("NFD", str(texto or "").lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    t = re.sub(r"[^a-z0-9]+", "-", t).strip("-")
    return (t[:limite].strip("-")) or "produto"


def hash_bytes(dados: bytes) -> str:
    return hashlib.sha1(dados).hexdigest()


def hash_arquivo(caminho: str | Path) -> str:
    h = hashlib.sha1()
    with open(caminho, "rb") as f:
        for bloco in iter(lambda: f.read(1 << 20), b""):
            h.update(bloco)
    return h.hexdigest()


def pasta_produto(nome_produto: str) -> Path:
    pasta = PRODUCTS_DIR / slug(nome_produto)
    pasta.mkdir(parents=True, exist_ok=True)
    return pasta


def salvar_foto(nome_original: str, dados: bytes, pasta: Path, prefixo: str = "") -> Path:
    """Grava a foto com nome baseado no CONTEÚDO. Enviar a mesma foto de novo não cria cópia."""
    ext = Path(nome_original).suffix.lower()
    if ext not in EXTENSOES:
        raise ValueError(f"Formato não suportado: {ext or 'sem extensão'}")
    pasta.mkdir(parents=True, exist_ok=True)
    base = slug(Path(nome_original).stem, 24)
    destino = pasta / f"{prefixo}{base}_{hash_bytes(dados)[:10]}{ext}"
    if not destino.is_file() or destino.stat().st_size != len(dados):
        destino.write_bytes(dados)
    return destino


def listar_fotos(pasta: Path) -> list[Path]:
    if not pasta.is_dir():
        return []
    return sorted(p for p in pasta.iterdir() if p.is_file() and p.suffix.lower() in EXTENSOES)


def pastas_de_produtos() -> dict[str, Path]:
    """{rótulo: pasta}. Fotos soltas na raiz (versões antigas do app) aparecem num grupo à parte."""
    achadas = {p.name: p for p in sorted(PRODUCTS_DIR.iterdir()) if p.is_dir() and listar_fotos(p)}
    if listar_fotos(PRODUCTS_DIR):
        achadas[PASTA_ANTIGAS] = PRODUCTS_DIR
    return achadas


def foto_valida(caminho: str | Path) -> str | None:
    """None se a foto abre normalmente; senão, o motivo."""
    try:
        with Image.open(caminho) as im:
            im.verify()
        return None
    except FileNotFoundError:
        return "arquivo não encontrado"
    except Exception as e:  # imagem corrompida, formato estranho etc.
        return f"imagem inválida ({e.__class__.__name__})"


def resolver_fotos(caminhos) -> tuple[list[str], list[str]]:
    """Valida e remove fotos repetidas (mesmo conteúdo), mantendo a ordem escolhida.

    Devolve (fotos_unicas, avisos). Com 3 cópias da mesma foto, o vídeo mostraria o mesmo frasco
    nas três cenas sem que ninguém notasse; aqui isso vira aviso e a cópia sai da lista.
    """
    unicas: list[str] = []
    vistos: dict[str, str] = {}
    avisos: list[str] = []
    for c in caminhos or []:
        nome = Path(c).name
        problema = foto_valida(c)
        if problema:
            avisos.append(f"{nome}: {problema}; foto ignorada.")
            continue
        h = hash_arquivo(c)
        if h in vistos:
            avisos.append(f"{nome} é idêntica a {vistos[h]}; mantive só uma.")
            continue
        vistos[h] = nome
        unicas.append(str(c))
    return unicas, avisos


def mapa_cenas(fotos: list[str], n_cenas: int) -> list[tuple[int, str]]:
    """Qual foto cada cena usa (mesma regra do renderizador: a última foto se repete se faltarem)."""
    if not fotos:
        return []
    return [(i + 1, Path(fotos[min(i, len(fotos) - 1)]).name) for i in range(n_cenas)]
