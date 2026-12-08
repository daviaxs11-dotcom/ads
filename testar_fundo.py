"""Compara 3 formas de fazer o fundo e mostra o tempo de cada uma.

  python testar_fundo.py "kitchen table" --foto mesa.jpg
  PEXELS_API_KEY=sua_chave python testar_fundo.py "kitchen table"     (busca a foto no Pexels)

As imagens ficam em data/teste_fundo/ para você comparar a qualidade.
"""
import argparse
import io
import os
import random
import shlex
import shutil
import time
from pathlib import Path

import requests
from PIL import Image, ImageFilter, ImageOps

from ai import flux_client as fx
from ai.cenario_produto import prompt_apoio
from config import BASE_DIR, FLUX_EXTRA_ARGS

W, H = fx.TAMANHOS["Vertical 9:16 (Reels/Shorts)"]["final"]
SAIDA = BASE_DIR / "data" / "teste_fundo"


def buscar_pexels(termo):
    r = requests.get("https://api.pexels.com/v1/search", timeout=20,
                     params={"query": termo, "orientation": "portrait", "per_page": 5},
                     headers={"Authorization": os.environ["PEXELS_API_KEY"]})
    r.raise_for_status()
    foto = r.json()["photos"][0]
    print("Foto:", foto["url"])
    img = requests.get(foto["src"]["large2x"], timeout=30)
    img.raise_for_status()
    return Image.open(io.BytesIO(img.content))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cena", help="descrição em inglês, ex.: 'kitchen table'")
    ap.add_argument("--foto", help="usar uma foto local em vez de buscar")
    ap.add_argument("--forca", type=float, default=0.5, help="quanto o FLUX altera a foto (0 a 1)")
    a = ap.parse_args()
    if not a.foto and not os.getenv("PEXELS_API_KEY"):
        ap.error("informe --foto ou defina PEXELS_API_KEY")
    SAIDA.mkdir(parents=True, exist_ok=True)
    tempos = {}

    inicio = time.time()
    original = Image.open(a.foto) if a.foto else buscar_pexels(a.cena)
    base = ImageOps.fit(ImageOps.exif_transpose(original).convert("RGB"), (W, H))
    base.filter(ImageFilter.GaussianBlur(4)).save(SAIDA / "1_so_foto.png")
    preparo = time.time() - inicio
    tempos["1. só a foto (sem FLUX)"] = preparo

    mods = fx.achar_modelos()
    cfg = fx.FluxConfig(cli=fx.achar_cli(), diffusion=mods["diffusion"], vae=mods["vae"],
                        clip_l=mods["clip_l"], t5xxl=mods["t5xxl"])
    if fx.verificar(cfg):
        print("FLUX não configurado:", " ".join(fx.verificar(cfg)))
    else:
        escala = float(os.getenv("FASHION_FLUX_ESCALA", "0.5"))
        tamanho = tuple(max(16, round(v * escala / 16) * 16) for v in (W, H))   # tamanho que o sd-cli gera
        inicial = SAIDA / "inicial.png"
        base.resize(tamanho).save(inicial)
        for rotulo, arquivo, extra, antes in (
                ("2. foto editada pelo FLUX", "2_editada.png",
                 f"-i {shlex.quote(str(inicial))} --strength {a.forca}", preparo),
                ("3. FLUX do zero (atual)", "3_do_zero.png", "", 0.0)):
            cfg.extra_args = f"{FLUX_EXTRA_ARGS} {extra}".strip()
            caminho, segundos = fx.gerar_fundo(cfg, prompt_apoio(a.cena), W, H, steps=4, escala=escala,
                                               seed=random.randrange(1, 2**31), usar_cache=False)
            shutil.move(caminho, SAIDA / arquivo)
            tempos[rotulo] = antes + segundos

    print()
    for rotulo, s in tempos.items():
        print(f"{rotulo:32} {s:8.1f} s")
    print("Imagens em", SAIDA)


if __name__ == "__main__":
    main()
