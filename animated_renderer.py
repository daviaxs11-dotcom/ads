"""Renderizador animado: monta o anúncio a partir do roteiro (campaign) criado pelo Qwen.

- recorta o produto da foto de fundo branco (ou usa a foto inteira, se o fundo não for branco);
- escolhe o tema da cena pelo produto/roteiro e ajusta as cores com a paleta do Qwen;
- anima luz, partículas, água/chão com reflexo, respingos e brilho sobre o produto;
- mostra o texto de cada cena, o preço e a chamada para ação, nos tempos do roteiro.

Não usa IA generativa de vídeo: o produto fica 100% fiel à foto e roda rápido em CPU.

Fundo opcional gerado por IA (FLUX): se `backgrounds` for passado, a imagem substitui o fundo por código
e ganha movimento de câmera (zoom e deslocamento lentos), ondulação de água, raios de luz, bolhas/partículas
e brilho. O produto recortado fica na frente, sem alterar marca nem rótulo.
"""
from __future__ import annotations

import math
import multiprocessing as mp
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Callable

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from config import OUTPUT_DIR
from engine.assets import mapa_cenas, resolver_fotos
from engine.cutout import preparar_produto
from engine.themes import THEMES, choose_theme, normalize, resolve_colors

_AD = None   # anúncio compartilhado com os processos filhos (fork)


def _frame_bytes(i: int) -> bytes:
    return _AD.frame(i).convert("RGB").tobytes()


# Geometria por formato (frações da altura/largura).
FORMATS = {
    "Vertical 9:16 (Reels/Shorts)": dict(size=(1080, 1920), base=0.729, prod_h=0.427, prod_w=0.76,
                                         title_y=0.068, max_lines=4, title_max=96, stacked=True),
    "Quadrado 1:1": dict(size=(1080, 1080), base=0.80, prod_h=0.45, prod_w=0.70,
                         title_y=0.045, max_lines=2, title_max=78, stacked=False),
    "Horizontal 16:9": dict(size=(1920, 1080), base=0.82, prod_h=0.49, prod_w=0.55,
                            title_y=0.045, max_lines=2, title_max=76, stacked=False),
}

PAD_IA = 1.18   # sobra da imagem de fundo (zoom + deslocamento + ondulação sem mostrar a borda)

# Textos de exemplo do prompt que modelos pequenos às vezes devolvem ao pé da letra.
PLACEHOLDERS = {normalize(p) for p in (
    "texto curto", "benefício confirmado", "beneficio confirmado", "preço e chamada", "preco e chamada",
    "instrução visual simples", "chamada curta", "legenda curta", "abertura", "apresentar o produto",
    "encerrar e vender", "nicho", "público em poucas palavras",
)}

FONT_BOLD = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/ubuntu/Ubuntu-B.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    "/usr/share/fonts/opentype/noto/NotoSans-Bold.ttf",
    "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
]
FONT_REGULAR = [p.replace("-Bold", "").replace("Sans-B.ttf", "Sans.ttf").replace("Ubuntu-B", "Ubuntu-R")
                .replace("arialbd", "arial").replace("Arial Bold", "Arial") for p in FONT_BOLD]


# --------------------------------------------------------------------------------------
# Utilidades
# --------------------------------------------------------------------------------------
def smooth(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return x * x * (3.0 - 2.0 * x)


def _font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont:
    for caminho in (FONT_BOLD if bold else FONT_REGULAR) + FONT_BOLD:
        if Path(caminho).exists():
            return ImageFont.truetype(caminho, size)
    return ImageFont.load_default(size)


def _cut(texto: str, limite: int) -> str:
    texto = " ".join(str(texto or "").split())
    if len(texto) <= limite:
        return texto
    corte = texto[:limite].rsplit(" ", 1)[0] or texto[:limite]
    return corte.rstrip(" ,;:-–—")


def _wrap(texto: str, fonte: ImageFont.FreeTypeFont, largura: float) -> list[str]:
    linhas, atual = [], ""
    for palavra in texto.split():
        teste = (atual + " " + palavra).strip()
        if fonte.getlength(teste) <= largura or not atual:
            atual = teste
        else:
            linhas.append(atual)
            atual = palavra
    if atual:
        linhas.append(atual)
    return linhas


def _luminosidade(c) -> float:
    return (0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]) / 255.0


def _limpar(texto, alternativa: str = "") -> str:
    t = " ".join(str(texto or "").split())
    if not t or normalize(t) in PLACEHOLDERS:
        return alternativa
    return t


def _primeiro_trecho(descricao: str, limite: int = 44) -> str:
    for parte in re.split(r"[.;!?\n]+|\s[-–—]\s", descricao or ""):
        parte = " ".join(parte.split())
        if len(parte.split()) >= 2:
            return _cut(parte, limite)
    return ""


# --------------------------------------------------------------------------------------
# Textos (sprites RGBA)
# --------------------------------------------------------------------------------------
def sprite_titulo(texto: str, subtexto: str, accent, largura: int, tam_max: int, max_linhas: int,
                  altura_max: int = 10_000) -> Image.Image | None:
    if not texto and not subtexto:
        return None
    sub_partes = []
    extra = 0
    if subtexto:
        f2 = _font(42, bold=False)
        claro = tuple(min(255, c + 90) for c in accent)
        linhas2 = _wrap(subtexto, f2, largura)[:2]
        sub_partes.append((linhas2, f2, claro, 42))
        extra = len(linhas2) * int(42 * 1.22) + 26
    partes = []
    if texto:
        escolhido = None
        for tam in range(tam_max, 43, -4):
            f = _font(tam)
            linhas = _wrap(texto, f, largura)
            escolhido = (linhas, f, tam)
            if len(linhas) <= max_linhas and len(linhas) * int(tam * 1.22) + 26 + extra + 40 <= altura_max:
                break
        linhas, f, tam = escolhido
        # se nem o menor tamanho couber, corta as linhas que passam do espaço disponível
        while len(linhas) > 1 and len(linhas) * int(tam * 1.22) + 26 + extra + 40 > altura_max:
            linhas = linhas[:-1]
            linhas[-1] = linhas[-1].rstrip(" ,;:-–—") + "…"
        partes.append((linhas, f, (255, 255, 255), tam))
    partes += sub_partes
    altura = sum(len(l) * int(t * 1.22) for l, _, _, t in partes) + 26 * len(partes) + 40
    sprite = Image.new("RGBA", (largura + 120, altura + 20), (0, 0, 0, 0))
    d = ImageDraw.Draw(sprite)
    y = 10
    for k, (linhas, f, cor, tam) in enumerate(partes):
        for linha in linhas:
            x = (sprite.width - f.getlength(linha)) / 2
            d.text((x + 3, y + 4), linha, font=f, fill=(0, 0, 0, 130))
            d.text((x, y), linha, font=f, fill=cor + (255,))
            y += int(tam * 1.22)
        if k == 0 and texto:
            d.rounded_rectangle(((sprite.width - 150) / 2, y + 4, (sprite.width + 150) / 2, y + 12),
                                radius=4, fill=tuple(accent) + (255,))
        y += 26
    return sprite


def sprite_preco(preco: str, accent) -> Image.Image | None:
    preco = " ".join(str(preco or "").split())
    if not preco:
        return None
    f = _font(86)
    tw = f.getlength(preco)
    px, py = 60, 22
    w, h = int(tw + 2 * px), int(86 * 1.15 + 2 * py)
    sprite = Image.new("RGBA", (w + 40, h + 40), (0, 0, 0, 0))
    d = ImageDraw.Draw(sprite)
    d.rounded_rectangle((20, 26, 20 + w, 26 + h), radius=h // 3, fill=(0, 0, 0, 90))
    d.rounded_rectangle((20, 20, 20 + w, 20 + h), radius=h // 3, fill=tuple(accent) + (255,))
    cor = (8, 14, 26, 255) if _luminosidade(accent) > 0.55 else (255, 255, 255, 255)
    d.text((20 + px, 20 + py - 4), preco, font=f, fill=cor)
    return sprite


def sprite_cta(texto: str, accent) -> Image.Image | None:
    texto = " ".join(str(texto or "").split())
    if not texto:
        return None
    f = _font(50)
    tw = f.getlength(texto)
    px, py = 56, 26
    w, h = int(tw + 2 * px), int(50 * 1.2 + 2 * py)
    sprite = Image.new("RGBA", (w + 40, h + 40), (0, 0, 0, 0))
    d = ImageDraw.Draw(sprite)
    d.rounded_rectangle((20, 24, 20 + w, 24 + h), radius=h // 2, fill=(0, 0, 0, 90))
    d.rounded_rectangle((20, 20, 20 + w, 20 + h), radius=h // 2, fill=(255, 255, 255, 250))
    cor = tuple(int(c * 0.45) for c in accent) + (255,)
    d.text((20 + px, 20 + py - 2), texto, font=f, fill=cor)
    return sprite


# --------------------------------------------------------------------------------------
# Plano da campanha (usado pelo renderizador e pela interface)
# --------------------------------------------------------------------------------------
def plan(campaign: dict, product: dict, theme: str = "auto") -> dict:
    nome = " ".join(str(product.get("name", "")).split())
    descricao = str(product.get("description", ""))
    contexto = " ".join(str(x) for x in (nome, descricao, campaign.get("product_niche", ""),
                                         campaign.get("visual_direction", ""),
                                         campaign.get("creative_concept", "")))
    tema = choose_theme(contexto, theme)
    cores = resolve_colors(THEMES[tema], campaign.get("color_palette"))
    cenas = []
    brutas = campaign.get("scenes") or []
    for i, c in enumerate(brutas):
        if not isinstance(c, dict):
            continue
        try:
            dur = max(1.5, float(c.get("duration_seconds", 3)))
        except (TypeError, ValueError):
            dur = 3.0
        cenas.append(dict(duracao=dur, texto=_limpar(c.get("on_screen_text"))))
    return dict(tema=tema, cores=cores, nome=nome, descricao=descricao, cenas=cenas,
                preco=str(product.get("price", "") or ""), cta=_limpar(campaign.get("call_to_action"), "Compre agora"))


# --------------------------------------------------------------------------------------
# Renderizador
# --------------------------------------------------------------------------------------
class AnimatedAd:
    def __init__(self, image_paths, campaign: dict, product: dict, format_name: str, fps: int = 30,
                 theme: str = "auto", cutout_mode: str = "auto", tolerance: int = 28, backgrounds=None,
                 apoiado: bool = False, escala: float = 1.0):
        if not image_paths:
            raise ValueError("Adicione ao menos uma foto do produto.")
        # valida as fotos e tira repetidas (mesmo conteúdo) para cada cena mostrar a foto que você escolheu
        image_paths, self.avisos = resolver_fotos(image_paths)
        if not image_paths:
            raise ValueError("Nenhuma das fotos selecionadas pôde ser aberta. " + " ".join(self.avisos))
        if backgrounds:
            existentes = [b for b in backgrounds if Path(b).is_file()]
            if len(existentes) < len(backgrounds):
                self.avisos.append("Algum fundo selecionado não existe mais e foi ignorado.")
            backgrounds = existentes or None
        self.fotos = list(image_paths)
        self.plan = plan(campaign, product, theme)
        if not self.plan["cenas"]:
            raise ValueError("O roteiro não contém cenas.")
        self.fmt = FORMATS.get(format_name, FORMATS["Vertical 9:16 (Reels/Shorts)"])
        # escala < 1 renderiza em resolução menor (ex.: 0,6667 = 720x1280); todo o layout acompanha
        self.k = max(0.25, min(1.0, float(escala or 1.0)))
        self.W, self.H = (max(2, int(round(v * self.k / 2)) * 2) for v in self.fmt["size"])
        self.fps = fps
        self.ai = bool(backgrounds)          # True = fundo gerado por IA no lugar do fundo por código
        self.apoiado = apoiado and self.ai   # True = produto parado sobre a superfície do cenário
        self.glow_k = 0.35 if self.ai else 0.55
        th = THEMES[self.plan["tema"]]
        self.th = th
        cores = self.plan["cores"]
        self.accent = np.array(cores["accent"], dtype=np.float32)
        self.base_y = int(self.H * self.fmt["base"])
        W, H = self.W, self.H

        # ---- linha do tempo --------------------------------------------------------------
        t = 0.0
        self.cenas = []
        n_fotos = len(image_paths)
        for i, c in enumerate(self.plan["cenas"]):
            self.cenas.append(dict(i=i, ini=t, fim=t + c["duracao"], dur=c["duracao"],
                                   texto=c["texto"], prod=min(i, n_fotos - 1)))
            t += c["duracao"]
        self.total_s = t
        self.total = int(round(self.total_s * fps))
        self.mapa_fotos = mapa_cenas(self.fotos, len(self.cenas))     # [(cena, nome da foto)]

        # ---- produtos recortados ---------------------------------------------------------
        self.produtos = []
        self.modos_usados = []
        usados = sorted({c["prod"] for c in self.cenas})
        for idx in usados:
            rgba, modo = preparar_produto(image_paths[idx], cutout_mode, tolerance)
            self.modos_usados.append(modo)
            self.produtos.append(self._montar_produto(rgba, idx))
        self.por_idx = {p["idx"]: p for p in self.produtos}
        for p in self.produtos:
            p["t0"] = min(c["ini"] for c in self.cenas if c["prod"] == p["idx"])
        maior_ph = max(p["ph"] for p in self.produtos)
        self.ry0 = max(0, self.base_y - int(maior_ph * 1.15) - 40)
        self.rh = min(H - self.ry0, self.base_y + 40 - self.ry0)
        local = self.base_y - self.ry0
        self.refl_h = max(40, min(int(H * 0.19), H - self.base_y, local))

        # ---- fundo estático ----------------------------------------------------------------
        self._montar_fundo(cores)
        if self.ai:
            self._montar_fundos_ia(backgrounds)
        self._montar_efeitos()
        self._montar_textos(cores)

    # -------------------------------------------------------------------------------------
    def _montar_produto(self, rgba: Image.Image, idx: int) -> dict:
        W, H = self.W, self.H
        esc = min(H * self.fmt["prod_h"] / rgba.height, W * self.fmt["prod_w"] / rgba.width)
        pw, ph = max(2, round(rgba.width * esc)), max(2, round(rgba.height * esc))
        grande = rgba.resize((pw, ph), Image.Resampling.LANCZOS)
        nitido = grande.convert("RGB").filter(ImageFilter.UnsharpMask(radius=1.6, percent=70, threshold=2))
        sprite = nitido.convert("RGBA")
        sprite.putalpha(grande.getchannel("A"))
        mascara = Image.new("L", (W, H), 0)
        mascara.paste(sprite.getchannel("A"), ((W - pw) // 2, self.base_y - ph))
        glow = np.asarray(mascara.filter(ImageFilter.GaussianBlur(70 * self.k)), dtype=np.float32)[..., None] / 255.0
        sombra = Image.new("L", (W, H), 0)
        ImageDraw.Draw(sombra).ellipse((W / 2 - pw * 0.52, self.base_y - 22 * self.k, W / 2 + pw * 0.52, self.base_y + 22 * self.k), fill=255)
        sombra = np.asarray(sombra.filter(ImageFilter.GaussianBlur(14 * self.k)), dtype=np.float32)[..., None] / 255.0
        return dict(sombra=sombra, idx=idx, sprite=sprite, pw=pw, ph=ph, glow=glow, t0=0.0)

    def _montar_fundo(self, cores: dict) -> None:
        W, H, base = self.W, self.H, self.base_y
        th = self.th
        ys = np.linspace(0, 1, H, dtype=np.float32)
        grad = np.stack([np.interp(ys, [0, 0.5, 1], [cores["top"][k], cores["mid"][k], cores["bottom"][k]])
                         for k in range(3)], axis=1)
        bg = np.repeat(grad[:, None, :], W, axis=1).astype(np.float32)
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        luz = np.exp(-(((xx - W / 2) / (0.5 * min(W, 1080 * self.k) + 0.1 * W)) ** 2
                       + ((yy - (base - 0.22 * H)) / (0.33 * H)) ** 2))
        bg += luz[..., None] * self.accent * 0.20
        baixo = H - base
        t_chao = (np.arange(baixo, dtype=np.float32) / max(1, baixo))[:, None]
        mid = np.array(cores["mid"], dtype=np.float32)
        bot = np.array(cores["bottom"], dtype=np.float32)
        if th["water"]:
            topo, fundo = mid * 0.9 + self.accent * 0.20, bot * 0.75
        else:
            topo, fundo = mid * 1.15, bot * 0.55
        bg[base:] = (topo * (1 - t_chao ** 0.7) + fundo * t_chao ** 0.7)[:, None, :]
        bg[base:] += luz[base:, :, None] * self.accent * 0.10
        horizonte = np.exp(-(((np.arange(H, dtype=np.float32) - base) / (5.0 * self.k)) ** 2))
        bg += horizonte[:, None, None] * self.accent * (0.55 if th["water"] else 0.25)
        self.bg = bg
        nx, ny = (xx - W / 2) / (W / 2), (yy - H / 2) / (H / 2)
        self.vinheta = (1.0 - 0.22 * np.clip((nx ** 2 + ny ** 2) / 2.0, 0, 1) ** 1.4)[..., None].astype(np.float32)
        self.rng = np.random.default_rng(7)
        self.grao = self.rng.normal(0, 1.5, (H, W, 1)).astype(np.float32)
        ry, rh = self.ry0, self.rh
        self.diag_reg = ((xx[ry:ry + rh] + 0.5 * yy[ry:ry + rh]) / (W + 0.5 * H)).astype(np.float32)

    def _montar_fundos_ia(self, caminhos) -> None:
        """Carrega os fundos gerados por IA, já ampliados com sobra, e prepara a malha de distorção."""
        W, H = self.W, self.H
        self.fundos_ia = []
        for c in caminhos:
            img = Image.open(c).convert("RGB")
            esc = max(W * PAD_IA / img.width, H * PAD_IA / img.height)
            self.fundos_ia.append(img.resize((round(img.width * esc), round(img.height * esc)),
                                             Image.Resampling.LANCZOS))
        xs = np.unique(np.round(np.linspace(0, W, max(2, W // int(120 * self.k) + 1))).astype(int))
        ys = np.unique(np.round(np.linspace(0, H, max(2, H // int(120 * self.k) + 1))).astype(int))
        self.mesh_xs, self.mesh_ys = xs, ys
        self.mesh_X, self.mesh_Y = (a.astype(np.float32) for a in np.meshgrid(xs, ys))
        # escurece o topo e a base para o título, o preço e a chamada continuarem legíveis
        yn = np.linspace(0, 1, H, dtype=np.float32)
        topo = 1 - 0.50 * np.clip(1 - yn / 0.34, 0, 1) ** 1.5
        baixo = 1 - 0.45 * np.clip((yn - 0.70) / 0.30, 0, 1) ** 1.3
        self.escurecer = (topo * baixo)[:, None, None]

    def _fundo_ia_em(self, idx: int, t: float, z: float, panx: float, pany: float) -> np.ndarray:
        """Quadro do fundo de IA: zoom + deslocamento + ondulação, tudo numa única transformação em malha."""
        img = self.fundos_ia[idx]
        bw, bh = img.size
        X, Y = self.mesh_X, self.mesh_Y
        amp = 0.0 if self.apoiado else float(self.th.get("warp", 0.0)) * self.k
        dx = dy = 0.0
        if amp > 0:
            Xr, Yr = X / self.k, Y / self.k
            dx = amp * (np.sin(Yr * 0.011 + t * 1.1) + 0.6 * np.sin(Xr * 0.007 - t * 0.8 + Yr * 0.004))
            dy = amp * 0.7 * (np.sin(Xr * 0.013 + t * 0.9) + 0.5 * np.sin(Yr * 0.009 + t * 1.4))
        sx = np.clip(bw / 2 + panx + (X - self.W / 2) / z + dx, 0, bw - 1)
        sy = np.clip(bh / 2 + pany + (Y - self.H / 2) / z + dy, 0, bh - 1)
        xs, ys = self.mesh_xs, self.mesh_ys
        malha = []
        for j in range(len(ys) - 1):
            for i in range(len(xs) - 1):
                malha.append(((int(xs[i]), int(ys[j]), int(xs[i + 1]), int(ys[j + 1])),
                              (float(sx[j, i]), float(sy[j, i]), float(sx[j + 1, i]), float(sy[j + 1, i]),
                               float(sx[j + 1, i + 1]), float(sy[j + 1, i + 1]),
                               float(sx[j, i + 1]), float(sy[j, i + 1]))))
        out = img.transform((self.W, self.H), Image.Transform.MESH, malha, Image.Resampling.BILINEAR)
        return np.asarray(out, dtype=np.float32)

    def _montar_efeitos(self) -> None:
        W, H, base = self.W, self.H, self.base_y
        th, rng = self.th, self.rng
        self.RWl, self.RHl = W // 4, H // 4
        self.gx, self.gy = (a / self.k for a in np.meshgrid(np.arange(self.RWl, dtype=np.float32),
                                                             np.arange(self.RHl, dtype=np.float32)))
        self.agua_h = max(1, (H - base) // 4)
        self.cx, self.cy = (a / self.k for a in np.meshgrid(np.arange(self.RWl, dtype=np.float32),
                                                             np.arange(self.agua_h, dtype=np.float32)))
        self.prof = np.clip(1 - np.arange(self.agua_h, dtype=np.float32) / self.agua_h, 0, 1)[:, None] ** 1.2
        pc = th["particles"]
        self.pc = dict(pc)
        self.pc["y0v"] = (base + 20 * self.k) if pc["y0"] == "base" else int(H * 1.02)
        self.pc["spanv"] = pc["span"] * H
        n = pc["n"]
        self.P = dict(x=rng.uniform(0, W, n), v=rng.uniform(*pc["speed"], n) * self.k,
                      r=rng.uniform(*pc["size"], n) * self.k,
                      off=rng.uniform(0, 1, n), wob=rng.uniform(8, 34, n) * self.k, ph=rng.uniform(0, 6.28, n))
        # respingos nas aberturas das cenas (só temas com água)
        self.salvas, self.rippl_t = [], [0.35 + 2.0 * j for j in range(int(self.total_s / 2.0) + 1)]
        if th["splash"] and not self.ai:
            produto0 = self.produtos[0]
            for k, c in enumerate(self.cenas):
                ini = 0.35 if k == 0 else c["ini"] + 0.25
                if ini + 1.2 > self.total_s:
                    continue
                qtd, forca = (150, 1.0) if k == 0 else (55, 0.7)
                lado = rng.choice([-1, 1], qtd)
                ang = np.radians(rng.uniform(4, 40, qtd))
                vel = rng.uniform(560, 1250, qtd) * forca * self.k
                self.salvas.append(dict(
                    t0=ini, n=qtd, x0=W / 2 + lado * rng.uniform(30 * self.k, produto0["pw"] * 0.75, qtd),
                    vx=lado * vel * np.sin(ang), vy=-vel * np.cos(ang), r=rng.uniform(3, 11, qtd) * self.k))
                self.rippl_t.append(ini)
        self.GRAV = 1900.0 * self.k

    def _montar_textos(self, cores: dict) -> None:
        plano = self.plan
        accent = tuple(int(c) for c in cores["accent"])
        largura = int(min(self.W / self.k - 160, 1000))      # os sprites nascem em escala 1080 e são reduzidos por k
        n = len(self.cenas)
        # espaço livre entre o topo da tela e o topo do produto (com folga para o push-in e a flutuação)
        topo_produto = self.base_y - max(p["ph"] for p in self.produtos) * 1.08 - 20
        self.altura_titulo = int(max(120, (topo_produto - self.H * self.fmt["title_y"] - 20) / self.k))
        for k, c in enumerate(self.cenas):
            texto = c["texto"]
            if not texto:
                texto = plano["nome"] if k == 0 else (_primeiro_trecho(plano["descricao"]) if k < n - 1 else "")
            texto = _cut(texto, 60)
            sub = plano["nome"] if (k == 0 and plano["nome"] and normalize(plano["nome"]) not in normalize(texto)) else ""
            c["bloco"] = self._esc(sprite_titulo(texto, _cut(sub, 40), accent, largura, self.fmt["title_max"],
                                                 self.fmt["max_lines"], self.altura_titulo))
        preco_no_texto = bool(plano["preco"]) and any(
            plano["preco"].replace(" ", "") in (c["texto"] or "").replace(" ", "") for c in self.cenas)
        self.s_preco = None if preco_no_texto else self._esc(sprite_preco(plano["preco"], accent))
        self.s_cta = self._esc(sprite_cta(_cut(plano["cta"], 28), accent))
        # posição dos elementos finais (preço e chamada)
        W, H, base = self.W, self.H, self.base_y
        self.pos_preco = self.pos_cta = None
        sp, sc = self.s_preco, self.s_cta
        if self.fmt["stacked"]:
            if sp is not None:
                self.pos_preco = ((W - sp.width) // 2, base + int(50 * self.k))
            if sc is not None:
                self.pos_cta = ((W - sc.width) // 2, H - sc.height - int(90 * self.k))
        else:
            alt = max([s.height for s in (sp, sc) if s is not None] or [0])
            gap = int(30 * self.k)
            larg = sum(s.width for s in (sp, sc) if s is not None) + (gap if sp is not None and sc is not None else 0)
            x = (W - larg) // 2
            y = H - alt - int(20 * self.k)
            if sp is not None:
                self.pos_preco = (x, y + (alt - sp.height) // 2)
                x += sp.width + gap
            if sc is not None:
                self.pos_cta = (x, y + (alt - sc.height) // 2)

    # -------------------------------------------------------------------------------------
    def _esc(self, sp):
        """Reduz um sprite de texto (feito em escala 1080) para a resolução de saída."""
        if sp is None or self.k >= 0.999:
            return sp
        return sp.resize((max(1, round(sp.width * self.k)), max(1, round(sp.height * self.k))), Image.Resampling.LANCZOS)

    def _ampliar(self, a: np.ndarray, tam) -> np.ndarray:
        return np.asarray(Image.fromarray(a.astype(np.float32)).resize(tam, Image.Resampling.BILINEAR))

    def _cena_em(self, t: float) -> dict:
        for c in self.cenas:
            if t < c["fim"]:
                return c
        return self.cenas[-1]

    def _desenhar_produto(self, frame: np.ndarray, p: dict, t: float, peso: float, z_glob: float) -> None:
        if peso <= 0.001:
            return
        W, H, base = self.W, self.H, self.base_y
        primeiro = p["idx"] == 0
        e = smooth((t - p["t0"]) / 1.4)
        ent_alpha = smooth((t - p["t0"]) / 0.9) if primeiro else 1.0
        z = z_glob * ((0.90 + 0.10 * e) if primeiro else (0.95 + 0.05 * e))
        dy = 12.0 * self.k * math.sin(2 * math.pi * t / 4.5) * (e if primeiro else 1.0)
        rot = math.radians(1.0 * math.sin(2 * math.pi * t / 7.0))
        if self.apoiado:
            z, dy, rot = 1.0, 0.0, 0.0
        ca, sa = math.cos(rot) / z, math.sin(rot) / z
        ya = base + dy - self.ry0
        ax, ay = p["pw"] / 2, p["ph"]
        coef = (ca, sa, ax - ca * (W / 2) - sa * ya, -sa, ca, ay + sa * (W / 2) - ca * ya)
        cam = p["sprite"].transform((W, self.rh), Image.Transform.AFFINE, coef,
                                    resample=Image.Resampling.BICUBIC, fillcolor=(0, 0, 0, 0))
        arr = np.asarray(cam, dtype=np.float32).copy()
        alfa = arr[..., 3:4] / 255.0
        # brilho que cruza o produto no meio de cada cena
        c = self._cena_em(t)
        pj = (t - (c["ini"] + 0.30 * c["dur"])) / (0.40 * c["dur"])
        if c["dur"] >= 2.4 and 0.0 <= pj <= 1.0:
            pos = -0.2 + 1.4 * smooth(pj)
            banda = np.exp(-(((self.diag_reg - pos) / 0.05) ** 2))[..., None]
            arr[..., :3] += banda * alfa * 85.0
        # brilho (glow) atrás do produto
        frame += p["glow"] * self.accent * (self.glow_k * (0.85 + 0.15 * math.sin(t * 1.6)) * (0.2 + 0.8 * e) * peso)
        if self.apoiado:
            frame *= 1.0 - 0.6 * p["sombra"] * (ent_alpha * peso)      # sombra de contato
        # reflexo (água ondulada ou chão polido); com fundo de IA o produto flutua, sem chão
        if not self.ai:
            local = base - self.ry0
            rh = self.refl_h
            refl = arr[local - rh:local][::-1].copy()
            desv = (np.linspace(1, 0, rh, dtype=np.float32) ** 1.6)[:, None, None]
            if self.th["water"]:
                yy_r = np.arange(rh, dtype=np.float32)
                desloc = np.rint(7 * np.sin(0.05 / self.k * yy_r + t * 3.0) * (0.4 + yy_r / rh)).astype(int)
                cols = (np.arange(W)[None, :] + desloc[:, None]) % W
                refl = refl[np.arange(rh)[:, None], cols]
            ra = refl[..., 3:4] / 255.0 * desv * (0.42 if self.th["water"] else 0.30) * ent_alpha * peso
            zona = frame[base:base + rh]
            zona[:] = zona * (1 - ra) + refl[..., :3] * 0.85 * ra
        # produto
        sub = frame[self.ry0:self.ry0 + self.rh]
        a = alfa * (ent_alpha * peso)
        sub[:] = sub * (1 - a) + arr[..., :3] * a

    def frame(self, i: int) -> Image.Image:
        W, H, base = self.W, self.H, self.base_y
        th, accent = self.th, self.accent
        t = i / self.fps
        tn = i / max(1, self.total - 1)
        cena = self._cena_em(t)
        if self.ai:
            # câmera lenta no fundo (zoom e deslocamento) em ritmo diferente do produto, o que dá profundidade
            z_bg = 1.0 + 0.10 * smooth(tn)
            panx = 0.035 * W * math.sin(2 * math.pi * t / max(6.0, self.total_s * 1.2))
            pany = -0.03 * H * tn + 0.008 * H * math.sin(2 * math.pi * t / 5.0)
            if self.apoiado:                       # fundo parado: o produto não pode "escorregar"
                z_bg, panx, pany = 1.0, 0.0, 0.0
            nb = len(self.fundos_ia)
            bi = min(cena["i"], nb - 1)
            frame = self._fundo_ia_em(bi, t, z_bg, panx, pany)
            wb = smooth((t - cena["ini"]) / 0.6)
            if cena["i"] > 0 and nb > 1 and min(cena["i"] - 1, nb - 1) != bi and wb < 1.0:
                ant_bg = self._fundo_ia_em(min(cena["i"] - 1, nb - 1), t, z_bg, panx, pany)
                frame = ant_bg * (1.0 - wb) + frame * wb
            frame *= self.escurecer * (1.0 + 0.035 * math.sin(2 * math.pi * t / 5.0))   # leve "respiração" da luz
        else:
            frame = self.bg.copy()

        if th["rays"] > 0 and not self.apoiado:
            u = self.gx * 0.92 + self.gy * 0.38
            r = (np.sin(u * 0.035 + t * 0.35) * 0.5 + 0.5) ** 3 * (np.sin(u * 0.013 - t * 0.22 + 1.7) * 0.5 + 0.5)
            r *= np.clip(1 - self.gy / (self.RHl / self.k * 0.85), 0, 1) ** 1.4
            frame += self._ampliar(r, (W, H))[..., None] * accent * (110 * th["rays"] / 255.0 * 1.6
                                                                      * (0.6 if self.ai else 1.0))
        if th["caustics"] > 0 and H - base > 8 and not self.ai:
            n = (np.sin(0.09 * self.cx + 0.7 * np.sin(0.05 * self.cy + t * 1.3) + t * 1.1)
                 + np.sin(0.07 * self.cy + 0.6 * np.sin(0.04 * self.cx - t * 0.9) - t * 0.8))
            c = np.clip(1 - np.abs(n), 0, 1) ** 4 * self.prof
            frame[base:] += self._ampliar(c, (W, H - base))[..., None] * accent * (th["caustics"] * 0.32)

        # câmera: push-in contínuo e leve recuo na última cena
        ultima = self.cenas[-1]
        z_glob = 1.0 + 0.075 * smooth(tn) - 0.03 * smooth((t - ultima["ini"]) / ultima["dur"])

        if self.apoiado:
            z_glob = 1.0
        # produto(s): cruza com o anterior quando a cena troca de foto
        atual = self.por_idx[cena["prod"]]
        ant = self.cenas[cena["i"] - 1] if cena["i"] > 0 else None
        w = smooth((t - cena["ini"]) / 0.6)
        if ant is not None and ant["prod"] != cena["prod"] and w < 1.0:
            self._desenhar_produto(frame, self.por_idx[ant["prod"]], t, 1.0 - w, z_glob)
            self._desenhar_produto(frame, atual, t, w, z_glob)
        else:
            self._desenhar_produto(frame, atual, t, 1.0, z_glob)

        frame *= self.vinheta
        rg = np.random.default_rng(i)      # por quadro: o resultado não depende da ordem nem do processo
        frame += np.roll(self.grao, (int(rg.integers(0, H)), int(rg.integers(0, W))), axis=(0, 1))
        img = Image.fromarray(np.clip(frame, 0, 255).astype(np.uint8)).convert("RGBA")

        # ---- efeitos: ondas, partículas, respingos ---------------------------------------
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)
        if th["water"] and not self.ai:
            for t0 in self.rippl_t:
                tau = t - t0
                if 0 <= tau < 2.6:
                    rx = (70 + 440 * (tau / 2.6) ** 0.8) * self.k
                    al = int(150 * (1 - tau / 2.6) ** 1.5)
                    d.ellipse((W / 2 - rx, base + 8 - rx * 0.11, W / 2 + rx, base + 8 + rx * 0.11),
                              outline=(215, 245, 255, al), width=max(1, round(3 * self.k)))
        pc, P = self.pc, self.P
        cor = tuple(pc["color"])
        for k in range(0 if self.apoiado else pc["n"]):
            vida = pc["spanv"] / P["v"][k]
            fase = (t / vida + P["off"][k]) % 1.0
            y = pc["y0v"] - pc["spanv"] * fase
            x = P["x"][k] + P["wob"][k] * math.sin(P["ph"][k] + t * 1.3 + fase * 6)
            env = math.sin(math.pi * fase) ** 0.6
            rr = P["r"][k]
            if pc["style"] == "bolha":
                a = int(pc["alpha"] * env)
                d.ellipse((x - rr, y - rr, x + rr, y + rr), fill=cor + (int(a * 0.14),), outline=cor + (a,), width=2)
                d.ellipse((x - rr * 0.55, y - rr * 0.6, x - rr * 0.15, y - rr * 0.2), fill=(255, 255, 255, int(a * 0.9)))
            elif pc["style"] == "estrela":
                a = int(pc["alpha"] * env * (0.45 + 0.55 * math.sin(t * 4 + P["ph"][k]) ** 2))
                d.ellipse((x - rr * 0.5, y - rr * 0.5, x + rr * 0.5, y + rr * 0.5), fill=cor + (a,))
                d.line((x - rr * 2.2, y, x + rr * 2.2, y), fill=cor + (a // 2,), width=1)
                d.line((x, y - rr * 2.2, x, y + rr * 2.2), fill=cor + (a // 2,), width=1)
            else:
                a = int(pc["alpha"] * env * (0.6 + 0.4 * math.sin(t * 9 + P["ph"][k])))
                d.ellipse((x - rr * 2, y - rr * 2, x + rr * 2, y + rr * 2), fill=cor + (a // 5,))
                d.ellipse((x - rr, y - rr, x + rr, y + rr), fill=cor + (a,))
        for s in self.salvas:
            tau = t - s["t0"]
            if tau < 0 or tau > 1.9:
                continue
            for k in range(s["n"]):
                x = s["x0"][k] + s["vx"][k] * tau
                y = base - 8 + s["vy"][k] * tau + 0.5 * self.GRAV * tau * tau
                if y > base + 6 or x < -20 or x > W + 20:
                    continue
                tp = max(0.0, tau - 0.03)
                xp = s["x0"][k] + s["vx"][k] * tp
                yp = base - 8 + s["vy"][k] * tp + 0.5 * self.GRAV * tp * tp
                rr = s["r"][k] * (1 - 0.25 * tau / 1.9)
                d.line((xp, yp, x, y), fill=(190, 232, 255, 120), width=max(1, int(rr * 1.3)))
                d.ellipse((x - rr, y - rr, x + rr, y + rr), fill=(228, 247, 255, 235))
        img.alpha_composite(ov)

        # ---- textos da cena, preço e chamada ---------------------------------------------
        bloco = cena.get("bloco")
        if bloco is not None:
            # sai rápido (0,25 s) e o próximo entra logo em seguida: nunca fica um vazio sem texto na troca de cena
            entra = smooth((t - cena["ini"] - 0.04) / 0.38)
            sai = 1.0 if cena["i"] == len(self.cenas) - 1 else 1.0 - smooth((t - (cena["fim"] - 0.25)) / 0.25)
            f = entra * sai
            if f > 0.01:
                sp = bloco.copy()
                sp.putalpha(sp.getchannel("A").point(lambda v, f=f: int(v * f)))
                y = int(H * self.fmt["title_y"] + 34 * self.k * (1 - entra))
                img.alpha_composite(sp, dest=((W - sp.width) // 2, max(0, y)))
        local = t - ultima["ini"]
        esc = min(1.0, ultima["dur"] / 2.5)
        for sprite, pos, atraso in ((self.s_preco, self.pos_preco, 0.4), (self.s_cta, self.pos_cta, 0.9)):
            if sprite is None or pos is None:
                continue
            f = smooth((local - atraso * esc) / 0.6)
            if f > 0.01:
                sp = sprite.copy()
                sp.putalpha(sp.getchannel("A").point(lambda v, f=f: int(v * f)))
                img.alpha_composite(sp, dest=(pos[0], int(pos[1] + 40 * self.k * (1 - f))))

        fade = min(1.0, smooth(t / 0.45), smooth((self.total_s - t) / 0.4))
        out = img.convert("RGB")
        if fade < 0.999:
            out = ImageEnhance.Brightness(out).enhance(fade)
        return out

    # -------------------------------------------------------------------------------------
    def render(self, destino: Path, progress: Callable[[int, int], None] | None = None,
               workers: int = 0) -> Path:
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise RuntimeError("FFmpeg não foi encontrado. Instale-o no sistema antes de renderizar.")
        destino.parent.mkdir(parents=True, exist_ok=True)
        cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
               "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{self.W}x{self.H}", "-r", str(self.fps), "-i", "-",
               "-an", "-c:v", "libx264", "-threads", "1", "-preset", "veryfast", "-crf", "19",
               "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(destino)]
        with tempfile.TemporaryFile() as erro:
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=erro)
            # Até 4 processos quando o chamador pedir.
            n = max(1, min(int(workers or 1), 4, self.total))
            pool = None
            try:
                if n > 1 and "fork" in mp.get_all_start_methods():
                    global _AD
                    _AD = self
                    pool = mp.get_context("fork").Pool(n)       # quadros em paralelo, na ordem certa
                    quadros = pool.imap(_frame_bytes, range(self.total), chunksize=4)
                else:
                    quadros = (self.frame(i).convert("RGB").tobytes() for i in range(self.total))
                for i, dados in enumerate(quadros):
                    proc.stdin.write(dados)
                    if progress and (i % 5 == 0 or i == self.total - 1):
                        progress(i + 1, self.total)
                proc.stdin.close()
            except BrokenPipeError:
                pass
            except BaseException:
                proc.kill()
                raise
            finally:
                if pool is not None:
                    pool.terminate()
            if proc.wait() != 0:
                erro.seek(0)
                raise RuntimeError("O FFmpeg falhou: " + erro.read().decode("utf-8", "replace")[-400:])
        return destino


def render_animated(image_paths, campaign: dict, product: dict, filename: str,
                    format_name: str = "Vertical 9:16 (Reels/Shorts)", fps: int = 30, theme: str = "auto",
                    cutout_mode: str = "auto", tolerance: int = 28,
                    progress: Callable[[int, int], None] | None = None, backgrounds=None,
                    info: dict | None = None, escala: float = 1.0) -> Path:
    """`info` (opcional) recebe 'avisos' e 'mapa' (qual foto cada cena usou) para a interface mostrar."""
    ad = AnimatedAd(image_paths, campaign, product, format_name, fps, theme, cutout_mode, tolerance, backgrounds,
                    escala=escala)
    if info is not None:
        info["avisos"] = list(ad.avisos)
        info["mapa"] = list(ad.mapa_fotos)
    return ad.render(OUTPUT_DIR / filename, progress)
