"""Prompt (em inglês, o FLUX entende melhor) para o CENÁRIO do anúncio. Nunca descreve o produto."""
from __future__ import annotations

import colorsys

CENARIOS = {
    "aquatico": ("deep blue underwater scene, sunlight rays piercing the surface, caustics, suspended water "
                 "droplets and bubbles with realistic refraction, dark moody depth"),
    "industrial": ("dark graphite workshop backdrop, warm amber rim light, floating sparks and dust particles, "
                   "metal surfaces fading into shadow, shallow depth of field"),
    "luxo": ("black and gold luxury backdrop, soft golden bokeh, glittering particles, dark silk-like "
             "gradients, elegant reflections"),
    "natureza": ("lush green forest backdrop, golden sun rays through leaves, floating pollen, soft bokeh, "
                 "fresh morning mist"),
    "tecnologia": ("dark navy futuristic backdrop, cyan neon light streaks, glowing particles, subtle "
                   "reflective surfaces, volumetric haze"),
    "neutro": ("soft studio gradient backdrop in slate blue-gray, subtle light beams, fine floating dust "
               "particles, gentle vignette"),
}

# Variações para quando você gera um fundo por cena (abertura, produto, fechamento).
VARIACOES_CENA = (
    "wide establishing view, dramatic light",
    "closer view, more particles in the foreground, vivid light",
    "calm and clean composition, soft glow",
)

# Só instruções POSITIVAS. O FLUX schnell não entende negação ("no bottle", "no product"): citar o objeto,
# mesmo negando, costuma fazê-lo aparecer no cenário (frasco, texto, pessoa) e competir com a foto real.
FINAL = ("cinematic commercial photography of an empty scene, only scenery and light, "
         "wide open clear space in the center of the frame, vertical composition, clean seamless background")


def nome_cor(rgb) -> str:
    """Nome em inglês (aproximado) de uma cor RGB, para guiar a paleta do cenário."""
    r, g, b = (c / 255 for c in rgb)
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    if v < 0.18:
        return "black"
    if s < 0.12:
        return "white" if v > 0.8 else "gray"
    graus = h * 360
    for limite, nome in ((15, "red"), (40, "orange"), (65, "golden yellow"), (160, "green"), (195, "teal"),
                         (255, "blue"), (290, "purple"), (335, "pink"), (361, "red")):
        if graus < limite:
            return nome
    return "red"


def montar_prompt(tema: str, cores: dict | None = None, variacao: int | None = None,
                  formato_largo: bool = False, cor_produto=None) -> str:
    """tema: chave de engine.themes.THEMES; cores: dict devolvido por resolve_colors (top/mid/bottom/accent);
    cor_produto: RGB dominante da foto real do produto (só a COR entra no prompt, nunca o objeto)."""
    base = CENARIOS.get(tema, CENARIOS["neutro"])
    partes = [base]
    if cor_produto is not None:
        partes.append(f"light accents in {nome_cor(cor_produto)} tones that harmonize with the scene")
    if cores:
        escuro, destaque = nome_cor(cores["mid"]), nome_cor(cores["accent"])
        if escuro != destaque:
            partes.append(f"color palette of deep {escuro} and glowing {destaque}")
        else:
            partes.append(f"color palette of deep {escuro} with luminous highlights")
    if variacao is not None:
        partes.append(VARIACOES_CENA[variacao % len(VARIACOES_CENA)])
    final = FINAL.replace("vertical composition", "wide composition") if formato_largo else FINAL
    partes.append(final)
    return ", ".join(partes)
