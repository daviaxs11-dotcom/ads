"""Preparação da foto do produto: remove o fundo branco e apara reflexos de estúdio."""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps

from engine import cutout_ia

MODOS_RECORTE = {
    "Automático (detecta fundo branco)": "auto",
    "Sempre remover o fundo branco": "sempre",
    "Não remover (usar a foto inteira)": "nao",
}


def recortar_produto(img: Image.Image, tolerancia: int = 28) -> Image.Image:
    """Devolve RGBA com o fundo branco removido e cortado rente ao produto."""
    if img.mode == "RGBA" and img.getchannel("A").getextrema()[0] < 250:
        rgba = img.copy()                      # PNG que já tem transparência
    else:
        rgb = img.convert("RGB")
        w, h = rgb.size
        marcador = (255, 0, 255)
        trabalho = rgb.copy()
        sementes = [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1),
                    (w // 2, 0), (w // 2, h - 1), (0, h // 2), (w - 1, h // 2)]
        for s in sementes:
            px = trabalho.getpixel(s)
            if px != marcador and min(px) >= 200:
                ImageDraw.floodfill(trabalho, s, marcador, thresh=tolerancia)
        arr = np.asarray(trabalho)
        fundo = (arr[..., 0] == 255) & (arr[..., 1] == 0) & (arr[..., 2] == 255)
        alpha = Image.fromarray(np.where(fundo, 0, 255).astype(np.uint8))
        alpha = alpha.filter(ImageFilter.MinFilter(3))          # tira o contorno branco
        alpha = alpha.filter(ImageFilter.GaussianBlur(0.8))     # suaviza a borda
        rgba = rgb.convert("RGBA")
        rgba.putalpha(alpha)
    caixa = rgba.getchannel("A").point(lambda v: 255 if v > 24 else 0).getbbox()
    if not caixa:
        raise RuntimeError("Não encontrei o produto na imagem (o fundo foi removido por completo). "
                           "Aumente a tolerância ou confira se o fundo é branco.")
    return rgba.crop(caixa)


def aparar_reflexo_base(rgba: Image.Image) -> Image.Image:
    """Muitas fotos de e-commerce têm um reflexo claro sob o produto. Se a base do recorte
    for uma faixa clara logo abaixo de uma base escura, corta essa faixa."""
    arr = np.asarray(rgba, dtype=np.float32)
    solido = arr[..., 3] > 128
    lum = arr[..., :3] @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
    h = rgba.height
    medias = []
    for k in range(1, int(h * 0.2) + 1):
        linha = solido[h - k]
        medias.append(lum[h - k][linha].mean() if linha.sum() >= 3 else 255.0)
    escura = next((k for k, m in enumerate(medias) if m < 150), None)
    if escura is None or escura < 3:
        return rgba
    if np.mean(medias[:escura]) < 175:
        return rgba
    return rgba.crop((0, 0, rgba.width, h - escura + 2))


def aparar_reflexo_claro(rgba: Image.Image) -> Image.Image:
    """Fotos de e-commerce de vidro/embalagem clara trazem um reflexo de estúdio embutido logo abaixo do
    produto. Depois de remover o fundo branco, esse reflexo vira 'pés' serrilhados e fragmentados.

    Detecta o fim do corpo real pela cobertura horizontal de cada linha (o corpo é sólido e largo; o reflexo
    é rasgado e some aos poucos) e corta ali, com a borda suavizada. Só age se o trecho removido for pequeno
    (<= 25% da altura), claro e visivelmente fragmentado, para nunca comer a base de um produto de verdade."""
    arr = np.asarray(rgba, dtype=np.float32)
    h, w = arr.shape[:2]
    if h < 80:
        return rgba
    solido = arr[..., 3] > 128
    cobertura = solido.sum(axis=1) / float(max(1, w))
    ref = float(np.median(cobertura[int(h * 0.35):int(h * 0.65)]))
    if ref < 0.25:
        return rgba                        # silhueta estreita/irregular (ferramenta, frasco fino): não mexe

    def corridas(linha: np.ndarray) -> int:
        d = np.diff(linha.astype(np.int8))
        return int((d == 1).sum() + (1 if linha[0] else 0))

    limite = 0.80 * ref
    fim = None
    for y in range(h - 1, int(h * 0.60), -1):
        if cobertura[y] >= limite and corridas(solido[y]) <= 2:
            fim = y
            break
    if fim is None:
        return rgba
    removido = h - 1 - fim
    if removido < max(6, int(h * 0.03)) or removido > h * 0.25:
        return rgba
    zona = slice(fim + 1, h)
    lum = arr[zona, :, :3] @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
    mask = solido[zona]
    if mask.sum() < 20 or float(lum[mask].mean()) < 150:
        return rgba                        # o trecho removido não é um reflexo claro
    fragmentadas = np.mean([corridas(solido[y]) > 2 or cobertura[y] < limite for y in range(fim + 1, h)])
    if fragmentadas < 0.5:
        return rgba
    corte = rgba.crop((0, 0, w, fim + 1)).copy()
    a = np.asarray(corte.getchannel("A"), dtype=np.float32)
    n = min(5, a.shape[0])
    a[-n:] *= np.linspace(1.0, 0.0, n + 2, dtype=np.float32)[1:-1][:, None]   # borda inferior suave
    corte.putalpha(Image.fromarray(a.astype(np.uint8)))
    return corte


def fundo_parece_branco(img: Image.Image, limite: float = 232.0) -> bool:
    """True se os quatro cantos da foto são (quase) brancos e uniformes, ou se a imagem já é transparente."""
    if img.mode == "RGBA" and img.getchannel("A").getextrema()[0] < 250:
        return True
    rgb = img.convert("RGB")
    w, h = rgb.size
    n = max(4, min(w, h) // 20)
    cantos = [(0, 0, n, n), (w - n, 0, w, n), (0, h - n, n, h), (w - n, h - n, w, h)]
    for caixa in cantos:
        patch = np.asarray(rgb.crop(caixa), dtype=np.float32)
        if patch.mean() < limite or patch.std() > 14:
            return False
    return True


def foto_arredondada(img: Image.Image, raio_frac: float = 0.05) -> Image.Image:
    """Usa a foto inteira com cantos arredondados (para fotos sem fundo branco)."""
    rgba = img.convert("RGBA")
    s = 4
    mascara = Image.new("L", (rgba.width * s, rgba.height * s), 0)
    raio = int(min(rgba.size) * raio_frac * s)
    ImageDraw.Draw(mascara).rounded_rectangle((0, 0, mascara.width - 1, mascara.height - 1), radius=raio, fill=255)
    rgba.putalpha(mascara.resize(rgba.size, Image.Resampling.LANCZOS))
    return rgba


def limpar_vaos(rgba: Image.Image) -> Image.Image:
    """Apaga o branco preso em vãos (arco de fone, entre as pernas), que o preenchimento pelas bordas não
    alcança. Só some o que é branco puro E a IA considera fundo, para não furar produto branco."""
    arr = np.asarray(rgba)
    opaco = arr[..., 3] > 200
    branco = opaco & (arr[..., :3].min(axis=2) >= 244)
    if branco.sum() < 0.03 * max(1, opaco.sum()):
        return rgba
    m = cutout_ia.mascara(rgba)
    if m is None:
        return rgba
    furos = branco & (np.asarray(m) < 64)
    alfa = arr[..., 3].copy()
    alfa[furos] = 0
    saida = rgba.copy()
    saida.putalpha(Image.fromarray(alfa))
    return saida


def recortar_com_ia(img: Image.Image) -> Image.Image | None:
    """Recorte de foto com fundo complexo; None se a IA não estiver disponível ou o resultado for ruim."""
    m = cutout_ia.mascara(img)
    if m is None or not cutout_ia.mascara_confiavel(m):
        return None
    rgba = img.convert("RGBA")
    rgba.putalpha(m)
    return rgba.crop(m.point(lambda v: 255 if v > 24 else 0).getbbox())


def recortar_por_cor(img: Image.Image) -> Image.Image | None:
    """Plano B sem IA para foto com fundo colorido/cenário (ex.: neon azul) quando o rembg não está disponível.

    Usa GrabCut (OpenCV) com sementes: o centro é produto; borda, branco de estúdio e a cor dominante da borda
    são fundo. Fica com o maior bloco, preenche buracos internos (tela, vidro) e confere se a máscara é plausível.
    Devolve None se o OpenCV não existir (FASHION_RECORTE_GRABCUT=0 também desliga) ou se o resultado for ruim.
    """
    import os
    if os.getenv("FASHION_RECORTE_GRABCUT", "1") == "0":
        return None
    try:
        import cv2
    except ImportError:
        return None
    rgb = img.convert("RGB")
    esc = min(1.0, 640 / max(rgb.size))
    pq = rgb.resize((max(32, round(rgb.width * esc)), max(32, round(rgb.height * esc))), Image.Resampling.LANCZOS)
    bgr = cv2.cvtColor(np.asarray(pq), cv2.COLOR_RGB2BGR)
    h, w = bgr.shape[:2]
    m = int(min(h, w) * 0.025) + 1
    faixa = np.zeros((h, w), bool)
    faixa[:m * 3], faixa[-m * 3:], faixa[:, :m * 3], faixa[:, -m * 3:] = True, True, True, True
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
    # cor típica do fundo = agrupamento das cores da borda (neon, degradê, mesa...)
    amostra = lab[faixa].reshape(-1, 3)
    k = 3
    _, rot, centros = cv2.kmeans(amostra, k, None, (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 10, 1.0),
                                 2, cv2.KMEANS_PP_CENTERS)
    dist = np.min([np.linalg.norm(lab - c, axis=2) for c in centros], axis=0)
    mascara = np.full((h, w), cv2.GC_PR_FGD, np.uint8)
    mascara[dist < 22] = cv2.GC_PR_BGD
    mascara[faixa] = cv2.GC_PR_BGD
    branco = bgr.min(axis=2) >= 238
    mascara[branco] = cv2.GC_PR_BGD
    mascara[:m, :], mascara[-m:, :], mascara[:, :m], mascara[:, -m:] = (cv2.GC_BGD,) * 4
    mascara[branco & faixa] = cv2.GC_BGD
    miolo = np.zeros((h, w), bool)
    miolo[int(h * 0.25):int(h * 0.75), int(w * 0.25):int(w * 0.75)] = True
    mascara[miolo & (dist >= 22) & ~branco] = cv2.GC_FGD
    try:
        cv2.grabCut(bgr, mascara, None, np.zeros((1, 65)), np.zeros((1, 65)), 4, cv2.GC_INIT_WITH_MASK)
    except cv2.error:
        return None
    fg = np.where((mascara == cv2.GC_FGD) | (mascara == cv2.GC_PR_FGD), 255, 0).astype(np.uint8)
    # resto do cenário: se a borda da foto é azul/ciano vivo (neon), tira esse tom do recorte; o que estiver
    # cercado pelo produto (tela de celular) volta no preenchimento de buracos mais abaixo
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    ref = np.median(hsv[faixa].reshape(-1, 3), axis=0)
    if ref[1] > 120 and ref[2] > 40:
        tom = np.abs(hsv[..., 0].astype(int) - int(ref[0])) <= 12
        vivo = tom & (hsv[..., 1] > 150) & (hsv[..., 2] > 110)
        vivo = cv2.dilate(vivo.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
        fg[vivo] = 0
    fg = cv2.morphologyEx(fg, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    n, rot, st, _ = cv2.connectedComponentsWithStats(fg)
    if n < 2:
        return None
    areas = st[1:, cv2.CC_STAT_AREA]
    # mantém o maior bloco e os que têm tamanho de peça do produto (celular + suporte + controle); some o lixo
    manter = 1 + np.flatnonzero(areas >= 0.06 * areas.max())
    fg = np.where(np.isin(rot, manter), 255, 0).astype(np.uint8)
    # preenche buracos internos (tela do celular, vidro), mas não vãos abertos para fora
    fora = fg.copy()
    cv2.floodFill(fora, np.zeros((h + 2, w + 2), np.uint8), (0, 0), 255)
    fg = fg | cv2.bitwise_not(fora)
    area = (fg > 0).mean()
    if not 0.04 <= area <= 0.85:
        return None
    if max((fg[0] > 0).mean(), (fg[:, 0] > 0).mean(), (fg[:, -1] > 0).mean()) > 0.08:
        return None
    alfa = Image.fromarray(fg).resize(rgb.size, Image.Resampling.LANCZOS)
    alfa = alfa.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.GaussianBlur(1.0))
    rgba = rgb.convert("RGBA")
    rgba.putalpha(alfa)
    caixa = alfa.point(lambda v: 255 if v > 24 else 0).getbbox()
    return rgba.crop(caixa) if caixa else None


def preparar_produto(caminho: str | Path, modo: str = "auto", tolerancia: int = 28) -> tuple[Image.Image, str]:
    """Devolve (imagem RGBA do produto, 'recorte' ou 'foto' conforme o que foi usado)."""
    img = ImageOps.exif_transpose(Image.open(caminho))
    img.thumbnail((2400, 2400), Image.Resampling.LANCZOS)
    if modo == "nao":
        return foto_arredondada(img), "foto"
    if modo == "sempre" or fundo_parece_branco(img):
        try:
            rgba = aparar_reflexo_claro(aparar_reflexo_base(recortar_produto(img, tolerancia)))
            return limpar_vaos(rgba), "recorte"
        except RuntimeError:
            if modo == "sempre":
                raise
    if modo == "auto":
        rgba = recortar_com_ia(img)
        if rgba is None:
            rgba = recortar_por_cor(img)          # plano B sem IA (OpenCV)
        if rgba is not None:
            return rgba, "recorte"
    return foto_arredondada(img), "foto"


def cor_dominante(rgba: Image.Image) -> tuple[int, int, int] | None:
    """Cor predominante do produto (ignora transparência, branco de estúdio e preto quase puro).
    Serve para o cenário gerado por IA combinar com a cor real do produto."""
    pequeno = rgba.convert("RGBA")
    pequeno.thumbnail((96, 96), Image.Resampling.BILINEAR)
    arr = np.asarray(pequeno, dtype=np.float32)
    pixels = arr[arr[..., 3] > 200][:, :3]
    if len(pixels) == 0:
        return None
    mx, mn = pixels.max(axis=1), pixels.min(axis=1)
    sat = (mx - mn) / np.maximum(mx, 1.0)
    uteis = pixels[(mx > 45) & (mn < 235) & (sat > 0.18)]     # cor de verdade, não branco/cinza/preto
    if len(uteis) < 20:
        uteis = pixels[(mx > 45) & (mn < 235)]
    if len(uteis) == 0:
        return None
    quant = (uteis // 32).astype(np.int32)                      # agrupa em caixas de cor
    chaves = quant[:, 0] * 64 + quant[:, 1] * 8 + quant[:, 2]
    mais = np.bincount(chaves).argmax()
    cor = uteis[chaves == mais].mean(axis=0)
    return int(cor[0]), int(cor[1]), int(cor[2])
