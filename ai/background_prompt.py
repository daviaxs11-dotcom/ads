"""Prompt (em inglês, o FLUX entende melhor) para o CENÁRIO do anúncio. Nunca descreve o produto."""
from __future__ import annotations

import colorsys
import json
import random
from pathlib import Path

# Vários cenários por tema. O produto flutua sobre o fundo, então são ambientes com profundidade (sem
# pedestal ou mesa esperando o produto). O renderizador escurece topo e base para o texto continuar legível.
CENARIOS = {
    "aquatico": (
        "deep blue underwater scene, sunlight rays piercing the surface, caustics and fine bubbles",
        "turquoise tropical shallow water seen from below, bright rippling light on pale sand",
        "dramatic ocean wave curling at sunset, backlit emerald water and sea spray",
        "misty waterfall over dark wet rocks, cool daylight and drifting spray",
        "calm sea horizon at blue hour, silky water and pastel sky",
        "macro water splash frozen in motion against a saturated cobalt backdrop",
        "icy arctic cave with translucent blue walls and cold glowing light",
        "sunlit pool water surface, dancing reflections, fresh summer mood",
    ),
    "industrial": (
        "dark graphite workshop, warm amber rim light, sparks and dust",
        "raw concrete loft with tall windows, hard diagonal sunlight and long shadows",
        "steel factory hall in deep perspective, orange safety lights and haze",
        "construction site at golden hour, blurred scaffolding and glowing dust",
        "weathered rusty metal wall lit by a cool white side light",
        "carpenter workshop with warm wooden planks and soft window light, blurred",
        "wet asphalt garage at night, red and white light reflections",
        "brushed aluminum panels with crisp geometric light and shadow",
    ),
    "luxo": (
        "black and gold backdrop, soft golden bokeh and glittering particles",
        "flowing champagne silk drapes, warm sculpted light",
        "dark green marble wall with golden veins, narrow spotlight",
        "art deco hall with brass arches, warm lamps, deep perspective",
        "burgundy velvet curtains with a theatrical spotlight",
        "ivory travertine arches in late afternoon sun, rich long shadows",
        "midnight city terrace with warm blurred lights far below",
        "liquid molten gold waves against deep black",
    ),
    "natureza": (
        "lush green forest, golden sun rays through leaves and morning mist",
        "lavender field at sunset, soft purple and orange sky",
        "tropical foliage with large monstera leaves, dappled sunlight",
        "mountain valley at dawn, layered fog and warm horizon",
        "autumn woodland with amber leaves and soft backlight",
        "zen bamboo grove, diffused green light",
        "wildflower meadow in bright morning light, creamy bokeh",
        "terracotta desert dunes with sage plants under a clear sky",
    ),
    "tecnologia": (
        "dark navy futuristic space, cyan neon light streaks and haze",
        "rainy night city street with blurred magenta and blue neon",
        "minimal white and silver sci-fi corridor, cool linear lights",
        "holographic iridescent gradient waves, smooth and glossy",
        "perspective grid of violet light fading into a glowing horizon",
        "matte black hexagonal wall with orange edge lighting",
        "abstract fiber optic light trails curving through darkness",
        "modern gamer room with soft purple and teal ambient glow, blurred",
    ),
    "neutro": (
        "soft slate blue studio gradient with subtle light beams",
        "sunlit terracotta plaster wall with palm leaf shadows",
        "cozy living room with warm window light, heavily blurred",
        "modern kitchen in morning light, heavily blurred",
        "sage green wall with arched niches and soft directional sunlight",
        "city sidewalk cafe at golden hour, creamy bokeh",
        "coral and peach color block architecture with crisp geometric shadows",
        "beige linen curtains glowing with daylight",
        "deep teal paneled wall with a warm side lamp glow",
        "rooftop at sunset, open sky with pink and orange clouds",
        "abstract pastel paper curves layered in soft depth",
        "dark walnut wood slat wall with warm accent lighting",
    ),
}

LUZES = ("soft diffused light", "dramatic side lighting", "warm golden hour glow",
         "cool crisp backlight", "high contrast spotlight")

ENQUADRAMENTOS = ("shallow depth of field", "deep one point perspective", "low angle view",
                  "soft foreground blur framing the edges", "straight frontal minimalist composition")

# Variações para quando você gera um fundo por cena (abertura, produto, fechamento).
VARIACOES_CENA = (
    "wide establishing view, dramatic light",
    "closer view, more particles in the foreground, vivid light",
    "calm and clean composition, soft glow",
)

# Só instruções POSITIVAS. O FLUX schnell não entende negação ("no bottle", "no product"): citar o objeto,
# mesmo negando, costuma fazê-lo aparecer no cenário (frasco, texto, pessoa) e competir com a foto real.
FINAL = ("cinematic commercial photography of an empty scene, only scenery and light, "
         "wide open clear space in the center of the frame, vertical composition")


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


def sortear_cenario(tema: str, historico: Path | None = None) -> int:
    """Sorteia um cenário do tema sem repetir os usados recentemente (metade da lista fica de fora)."""
    tema = tema if tema in CENARIOS else "neutro"
    n = len(CENARIOS[tema])
    try:
        dados = json.loads(historico.read_text(encoding="utf-8"))
        recentes = [i for i in dados.get(tema, []) if isinstance(i, int)]
    except Exception:
        dados, recentes = {}, []
    escolhido = random.choice([i for i in range(n) if i not in recentes[-(n // 2):]])
    if historico:
        try:
            dados[tema] = (recentes + [escolhido])[-(n // 2):]
            historico.parent.mkdir(parents=True, exist_ok=True)
            historico.write_text(json.dumps(dados), encoding="utf-8")
        except Exception:
            pass        # sem histórico o sorteio continua funcionando
    return escolhido


def montar_prompt(tema: str, cores: dict | None = None, variacao: int | None = None,
                  formato_largo: bool = False, cor_produto=None, cenario: int | None = None) -> str:
    """tema: chave de engine.themes.THEMES; cores: dict devolvido por resolve_colors (usa só o accent);
    cor_produto: RGB dominante da foto real do produto (só a COR entra no prompt, nunca o objeto);
    cenario: índice em CENARIOS[tema] (None = sorteia)."""
    opcoes = CENARIOS.get(tema, CENARIOS["neutro"])
    base = random.choice(opcoes) if cenario is None else opcoes[cenario % len(opcoes)]
    partes = [base, random.choice(LUZES), random.choice(ENQUADRAMENTOS)]
    # as cores entram só como toque: impor uma paleta inteira deixava todos os cenários parecidos
    toques = []
    if cor_produto is not None:
        toques.append(nome_cor(cor_produto))
    if cores:
        toques.append(nome_cor(cores["accent"]))
    if toques:
        partes.append(f"subtle {' and '.join(dict.fromkeys(toques))} color accents")
    if variacao is not None:
        partes.append(VARIACOES_CENA[variacao % len(VARIACOES_CENA)])
    final = FINAL.replace("vertical composition", "wide composition") if formato_largo else FINAL
    partes.append(final)
    return ", ".join(partes)
