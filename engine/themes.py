"""Temas visuais da cena animada e leitura da paleta de cores criada pelo Qwen."""
from __future__ import annotations

import colorsys
import re
import unicodedata

THEMES = {
    "aquatico": dict(
        rotulo="Aquático (azul, água, bolhas e respingos)",
        keywords=["perfume", "colonia", "agua", "aqua", "aquatic", "mar", "oceano", "praia",
                  "fresco", "frescor", "fresh", "azul", "kaiak", "gelo", "refrescante",
                  "hidratante", "sabonete", "shampoo", "marinho", "onda", "piscina", "cristalino"],
        top=(2, 8, 24), mid=(5, 36, 84), bottom=(3, 20, 52), accent=(110, 210, 255),
        water=True, splash=True, rays=0.55, caustics=0.55, warp=7.0,
        particles=dict(n=46, speed=(45, 130), size=(4, 20), alpha=150, style="bolha",
                       color=(205, 236, 255), y0="bottom", span=1.03),
    ),
    "industrial": dict(
        rotulo="Industrial (grafite, luz âmbar e fagulhas)",
        keywords=["furadeira", "ferramenta", "parafusadeira", "martelo", "obra", "construcao",
                  "serra", "motor", "maquina", "drill", "bateria", "eletrica", "profissional",
                  "bancada", "oficina", "chave", "esmerilhadeira", "lixadeira"],
        top=(10, 10, 12), mid=(30, 28, 28), bottom=(16, 15, 15), accent=(255, 150, 40),
        water=False, splash=False, rays=0.35, caustics=0.0,
        particles=dict(n=60, speed=(140, 380), size=(2, 5), alpha=235, style="ponto",
                       color=(255, 170, 60), y0="base", span=0.47),
    ),
    "luxo": dict(
        rotulo="Luxo (preto e dourado, brilhos)",
        keywords=["luxo", "premium", "ouro", "dourado", "joia", "relogio", "sofisticado",
                  "elegante", "exclusivo", "gold", "diamante", "cristal", "perolas"],
        top=(6, 5, 4), mid=(26, 19, 10), bottom=(10, 8, 5), accent=(235, 196, 120),
        water=False, splash=False, rays=0.30, caustics=0.0,
        particles=dict(n=70, speed=(25, 70), size=(2, 7), alpha=225, style="estrela",
                       color=(255, 226, 160), y0="bottom", span=1.02),
    ),
    "natureza": dict(
        rotulo="Natureza (verdes, raios de sol e partículas suaves)",
        keywords=["natural", "naturais", "organico", "vegano", "planta", "ervas", "folha", "verde",
                  "ecologico", "sustentavel", "bem-estar", "floresta", "botanico", "vegetal", "cha"],
        top=(3, 14, 10), mid=(10, 48, 30), bottom=(6, 26, 16), accent=(140, 230, 120),
        water=False, splash=False, rays=0.50, caustics=0.0, warp=2.5,
        particles=dict(n=50, speed=(25, 80), size=(3, 10), alpha=150, style="ponto",
                       color=(215, 245, 170), y0="bottom", span=1.02),
    ),
    "tecnologia": dict(
        rotulo="Tecnologia (azul-noite, neon ciano)",
        keywords=["celular", "smartphone", "fone", "bluetooth", "eletronico", "gadget", "notebook",
                  "tecnologia", "smart", "carregador", "camera", "usb", "gamer", "wireless", "digital"],
        top=(5, 4, 20), mid=(24, 16, 64), bottom=(10, 8, 32), accent=(0, 220, 255),
        water=False, splash=False, rays=0.40, caustics=0.0,
        particles=dict(n=60, speed=(30, 120), size=(2, 5), alpha=200, style="ponto",
                       color=(120, 240, 255), y0="bottom", span=1.02),
    ),
    "neutro": dict(
        rotulo="Neutro (estúdio cinza-azulado)",
        keywords=[],
        top=(14, 17, 24), mid=(34, 40, 54), bottom=(14, 16, 22), accent=(190, 205, 235),
        water=False, splash=False, rays=0.30, caustics=0.0,
        particles=dict(n=40, speed=(20, 60), size=(2, 6), alpha=120, style="ponto",
                       color=(230, 235, 245), y0="bottom", span=1.02),
    ),
}
THEME_NAMES = list(THEMES)


def normalize(texto: str) -> str:
    texto = unicodedata.normalize("NFD", str(texto).lower())
    return "".join(c for c in texto if unicodedata.category(c) != "Mn")


def choose_theme(texto: str, forced: str = "auto") -> str:
    """Escolhe o tema pelas palavras do produto (palavras inteiras, com plural simples)."""
    if forced != "auto" and forced in THEMES:
        return forced
    tokens = re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", normalize(texto))
    token_set = set(tokens)
    melhor, pontos = "neutro", 0
    for nome, cfg in THEMES.items():
        n = 0
        for kw in cfg["keywords"]:
            if kw in token_set or kw + "s" in token_set or (len(kw) >= 7 and any(t.startswith(kw) for t in tokens)):
                n += 1
        if n > pontos:
            melhor, pontos = nome, n
    return melhor


# --------------------------------------------------------------------------------------
# Paleta do Qwen -> cores da cena
# --------------------------------------------------------------------------------------
def _hex_para_rgb(valor) -> tuple[int, int, int] | None:
    if isinstance(valor, dict):
        valor = valor.get("hex") or valor.get("cor") or valor.get("color")
    if not isinstance(valor, str):
        return None
    m = re.fullmatch(r"#?([0-9a-fA-F]{6}|[0-9a-fA-F]{3})", valor.strip())
    if not m:
        return None
    h = m.group(1)
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def parse_palette(palette) -> list[tuple[int, int, int]]:
    if not isinstance(palette, (list, tuple)):
        return []
    return [c for c in (_hex_para_rgb(p) for p in palette) if c]


def _lum(c) -> float:
    return (0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]) / 255.0


def _mix(a, b, t: float) -> tuple[int, int, int]:
    return tuple(int(round(a[i] * (1 - t) + b[i] * t)) for i in range(3))


def resolve_colors(cfg: dict, palette) -> dict:
    """Cores do tema, ajustadas pela paleta que o Qwen escolheu para o produto."""
    cores = dict(top=cfg["top"], mid=cfg["mid"], bottom=cfg["bottom"], accent=cfg["accent"])
    pal = parse_palette(palette)
    if not pal:
        return cores
    # Destaque: a cor mais saturada e nem muito escura nem muito clara.
    def pontuacao(c):
        _, s, v = colorsys.rgb_to_hsv(*(x / 255 for x in c))
        return s * (1 - abs(_lum(c) - 0.6))
    melhor = max(pal, key=pontuacao)
    if pontuacao(melhor) >= 0.15:
        cores["accent"] = melhor
    # Fundo: puxa o degradê do tema na direção da cor mais escura da paleta.
    escuras = [c for c in pal if _lum(c) < 0.35]
    if escuras:
        base = min(escuras, key=_lum)
        meio = _mix(cfg["mid"], tuple(int(x * 0.55) for x in base), 0.55)
        cores["mid"] = meio
        cores["top"] = tuple(int(x * 0.25) for x in meio)
        cores["bottom"] = tuple(int(x * 0.50) for x in meio)
    return cores
