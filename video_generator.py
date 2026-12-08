"""Geração local de vídeos promocionais verticais com FFmpeg."""
import os
import logging
import random
import shutil
import time
import subprocess
import tempfile
import uuid
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from modules.images import split_images

VIDEO_DIR = Path(__file__).resolve().parents[1] / "data" / "videos"

WIDTH = 1080
HEIGHT = 1920
FPS = 30


def _font(size, bold=False):
    path = (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
        if bold else
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    )
    if Path(path).is_file():
        return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def _short_text(value, limit):
    text = " ".join(str(value or "").split())
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(" .,;:-") + "…"


def _wrap(draw, text, font, max_width, max_lines=2):
    words = str(text).split()
    lines = []
    current = ""

    for word in words:
        candidate = f"{current} {word}".strip()
        if draw.textbbox((0, 0), candidate, font=font)[2] <= max_width:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word

            if len(lines) >= max_lines:
                break

    if current and len(lines) < max_lines:
        lines.append(current)

    if len(lines) == max_lines and words:
        displayed = " ".join(lines)
        original = " ".join(words)
        if len(displayed) < len(original):
            last = lines[-1]
            while last and draw.textbbox(
                (0, 0), last + "…", font=font
            )[2] > max_width:
                last = last[:-1]
            lines[-1] = last.rstrip() + "…"

    return lines


def _draw_lines(draw, text, font, x, y, max_width, fill,
                max_lines=2, spacing=12):
    for line in _wrap(draw, text, font, max_width, max_lines):
        draw.text((x, y), line, font=font, fill=fill)
        y += font.size + spacing
    return y


def _luminance(color):
    r, g, b = color[:3]
    return (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255


def _ink_for(color):
    """Cor de texto legível sobre `color` (escuro em fundos claros, branco em escuros)."""
    return (22, 22, 28, 255) if _luminance(color) > 0.55 else (255, 255, 255, 255)


def _text_width(draw, text, font):
    box = draw.textbbox((0, 0), text, font=font)
    return box[2] - box[0]


def _fit_font(draw, text, max_width, start, minimum=18, bold=True):
    """Maior fonte (de `start` até `minimum`) em que o texto cabe na largura."""
    size = start
    while size > minimum and _text_width(draw, text, _font(size, bold)) > max_width:
        size -= 2
    return _font(size, bold)


def _draw_centered(draw, text, font, x0, x1, y, fill):
    width = _text_width(draw, text, font)
    draw.text((x0 + (x1 - x0 - width) / 2, y), text, font=font, fill=fill)


def _draw_coupon_footer(draw, theme, template_id, price, coupon):
    """Rodapé de anúncio com cupom: preço, ticket destacado (valor + código) e chamada."""
    panel, accent, text = theme["panel"], theme["accent"], theme["text"]
    ink = _ink_for(accent)

    if price:
        font = _fit_font(draw, price, 880, 56, 34)
        draw.text((95, 1478), price, font=font, fill=accent)

    # Ticket com picote: valor à esquerda, código à direita.
    top, bottom, left, right, split = 1560, 1738, 75, 1005, 365
    draw.rounded_rectangle((left, top, right, bottom), radius=26, fill=accent)
    for cy in (top, bottom):
        draw.ellipse((split - 18, cy - 18, split + 18, cy + 18), fill=panel)
    for y in range(top + 24, bottom - 20, 18):
        draw.line((split, y, split, y + 9), fill=ink[:3] + (150,), width=3)

    off = " ".join(str(coupon.get("off") or "").split()).upper()
    main, sub = (off[:-4].strip(), "OFF") if off.endswith(" OFF") else (off, "")
    if sub and main:
        font = _fit_font(draw, main, 250, 84, 40)
        sub_font = _font(36, True)
        main_h = font.size
        y = top + (bottom - top - main_h - 40) / 2 - 6
        _draw_centered(draw, main, font, left, split, y, ink)
        _draw_centered(draw, sub, sub_font, left, split, y + main_h + 8, ink)
    else:
        lines = _wrap(draw, main or "CUPOM", _font(44, True), 250, max_lines=2)
        font = _font(44 if len(lines) > 1 else 52, True)
        block = len(lines) * (font.size + 8)
        y = top + (bottom - top - block) / 2
        for line in lines:
            _draw_centered(draw, line, font, left, split, y, ink)
            y += font.size + 8

    x0, x1 = split + 32, right - 28
    link_only = bool(coupon.get("link_only"))
    _draw_centered(draw, "COMO RESGATAR" if link_only else "USE O CUPOM",
                   _font(24, True), x0, x1, top + 16, ink)
    code = "RESGATE PELO LINK" if link_only else str(coupon.get("code") or "").strip()
    box = (x0, top + 52, x1, top + 126)
    draw.rounded_rectangle(box, radius=16, fill=ink)
    code_font = _fit_font(draw, code, x1 - x0 - 36, 60 if not link_only else 40, 28)
    _draw_centered(draw, code, code_font, x0, x1,
                   box[1] + (box[3] - box[1] - code_font.size) / 2 - 3, accent)

    note = " ".join(str(coupon.get("note") or "").split())
    if note:
        note = ("Válido " + note) if note.startswith("até") else note
        note_font = _fit_font(draw, note, x1 - x0, 24, 16, bold=False)
        _draw_centered(draw, note, note_font, x0, x1, top + 138, ink)

    cta = " ".join(str(coupon.get("cta") or "COMPRE COM DESCONTO").split()).upper()
    cta_font = _fit_font(draw, cta, 880, 40, 26)
    _draw_centered(draw, cta, cta_font, 55, 1025, 1760, text)


def _make_overlay(product, caption, destination, template_id="editorial", coupon=None):
    """Cria a identidade visual do anúncio localmente com Pillow."""
    image = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)

    themes = {
        "editorial": {
            "panel": (24, 23, 31, 232),
            "accent": (235, 198, 125, 255),
            "text": (255, 255, 255, 255),
            "muted": (230, 225, 216, 255),
        },
        "flash": {
            "panel": (112, 15, 37, 242),
            "accent": (255, 220, 55, 255),
            "text": (255, 255, 255, 255),
            "muted": (255, 239, 220, 255),
        },
        "minimal": {
            "panel": (246, 244, 239, 238),
            "accent": (30, 30, 30, 255),
            "text": (25, 25, 25, 255),
            "muted": (65, 65, 65, 255),
        },
        "collage": {
            "panel": (31, 23, 73, 238),
            "accent": (255, 115, 190, 255),
            "text": (255, 255, 255, 255),
            "muted": (229, 218, 255, 255),
        },
        "launch": {
            "panel": (20, 54, 48, 238),
            "accent": (166, 225, 190, 255),
            "text": (255, 255, 255, 255),
            "muted": (222, 241, 229, 255),
        },
    }

    if template_id not in themes:
        raise ValueError("Modelo de anúncio desconhecido.")

    theme = themes[template_id]
    panel = theme["panel"]
    accent = theme["accent"]
    white = theme["text"]
    muted = theme["muted"]

    title = _short_text(product.get("title"), 58) or "Confira este produto"
    description = _short_text(caption, 85)
    price = str(product.get("price") or "").strip()

    # Elementos decorativos diferentes para cada modelo.
    if template_id == "flash":
        draw.rectangle((0, 0, WIDTH, 18), fill=accent)
        draw.polygon(
            [(850, 0), (1080, 0), (1080, 220)],
            fill=(255, 220, 55, 210),
        )
    elif template_id == "collage":
        draw.rounded_rectangle(
            (20, 45, 42, 405), radius=10, fill=accent
        )
        draw.ellipse((930, 350, 1100, 520), fill=accent)
    elif template_id == "launch":
        draw.line((55, 165, 1025, 165), fill=accent, width=4)
    elif template_id == "minimal":
        draw.line((55, 75, 1025, 75), fill=accent, width=3)
        draw.line((55, 1820, 1025, 1820), fill=accent, width=3)

    # Cabeçalho
    draw.rounded_rectangle(
        (55, 75, 1025, 155),
        radius=18 if template_id == "minimal" else 28,
        fill=panel,
    )
    draw.text(
        (88, 96), "KEDASTORE",
        font=_font(32, True), fill=white,
    )

    labels = {
        "editorial": "CURADORIA",
        "flash": "OFERTA ESPECIAL",
        "minimal": "NOVIDADES",
        "collage": "SEU NOVO LOOK",
        "launch": "NOVA COLEÇÃO",
    }
    label = labels[template_id]
    if coupon:
        label = " ".join(str(coupon.get("badge") or "CUPOM DE DESCONTO").split()).upper()
    bbox = draw.textbbox((0, 0), label, font=_font(23, True))
    label_width = bbox[2] - bbox[0]
    draw.text(
        (990 - label_width, 101),
        label,
        font=_font(23, True),
        fill=accent,
    )

    # Título
    title_box = (55, 195, 1025, 420)
    draw.rounded_rectangle(
        title_box,
        radius=18 if template_id == "minimal" else 30,
        fill=panel,
    )

    if template_id == "collage":
        draw.rectangle((55, 195, 72, 420), fill=accent)

    title_font_size = 43 if len(title) > 38 else 47 if len(title) > 27 else 49
    _draw_lines(
        draw, title, _font(title_font_size, True),
        90, 228, 890, white,
        max_lines=2, spacing=8,
    )
    if coupon and coupon.get("text"):
        _draw_lines(
            draw, coupon["text"], _font(27), 90, 362, 890, muted,
            max_lines=1, spacing=0,
        )

    # Rodapé comercial
    footer = (55, 1460, 1025, 1825)
    draw.rounded_rectangle(
        footer,
        radius=18 if template_id == "minimal" else 34,
        fill=panel,
    )

    if coupon:
        _draw_coupon_footer(draw, theme, template_id, price, coupon)
    else:
        if template_id == "flash":
            draw.rounded_rectangle(
                (75, 1485, 1005, 1590),
                radius=20,
                fill=accent,
            )

        if price:
            price_color = (
                (112, 15, 37, 255)
                if template_id == "flash" else accent
            )
            draw.text(
                (95, 1510),
                _short_text(price, 32),
                font=_font(56 if len(price) > 13 else 65, True),
                fill=price_color,
            )

        cta_y = 1635 if price else 1530
        draw.text(
            (95, cta_y),
            "COMPRE AGORA",
            font=_font(47, True),
            fill=white,
        )
        if description:
            _draw_lines(
                draw, description, _font(25),
                95, 1710 if price else 1610, 850,
                muted,
                max_lines=2, spacing=5,
            )

    image.save(destination)



def _add_music_to_video(video_path, music_path, duration):
    """Incorpora uma faixa local ao MP4, com volume reduzido e fades."""
    import os

    video_path = Path(video_path).resolve()
    music_path = Path(music_path).expanduser().resolve()
    duration = int(duration)

    if not shutil.which("ffmpeg"):
        raise RuntimeError("FFmpeg não está instalado.")
    if not video_path.is_file():
        raise RuntimeError("Vídeo para incorporar música não encontrado.")
    if not music_path.is_file():
        raise RuntimeError("Arquivo de música selecionado não encontrado.")

    temporary = video_path.with_name(
        f".{video_path.stem}_audio_{uuid.uuid4().hex}.mp4"
    )

    command = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(video_path),
        "-stream_loop", "-1", "-i", str(music_path),
        "-map", "0:v:0",
        "-map", "1:a:0",
        "-c:v", "copy",
        "-c:a", "aac",
        "-b:a", "192k",
        "-af",
        f"volume=0.18,afade=t=in:st=0:d=1,"
        f"afade=t=out:st={max(0, duration - 2)}:d=2",
        "-t", str(duration),
        "-movflags", "+faststart",
        str(temporary),
    ]

    try:
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=300
        )
        if result.returncode != 0:
            raise RuntimeError(
                "Erro ao incorporar música: "
                + (result.stderr or "erro desconhecido")[-2500:]
            )
        if not temporary.is_file() or temporary.stat().st_size == 0:
            raise RuntimeError("O MP4 com música não foi criado.")
        os.replace(temporary, video_path)
    finally:
        temporary.unlink(missing_ok=True)

    return str(video_path)



def preview_frame(product, caption="", template_id="editorial", coupon=None):
    """Monta uma prévia estática do primeiro quadro com o mesmo overlay do MP4."""
    photos = [
        Path(p) for p in split_images(product.get("images")) if Path(p).is_file()
    ]
    if not photos:
        raise RuntimeError("O produto não possui foto válida para prévia.")
    frame = Image.new("RGB", (WIDTH, HEIGHT), (17, 19, 26))
    with Image.open(photos[0]) as source:
        photo = source.convert("RGB")
        photo.thumbnail((940, 1050), Image.Resampling.LANCZOS)
        x = (WIDTH - photo.width) // 2
        y = (HEIGHT - photo.height) // 2
        frame.paste(photo, (x, y))
    with tempfile.TemporaryDirectory(prefix="fashion_preview_") as temp:
        overlay_path = Path(temp) / "overlay.png"
        _make_overlay(product, caption, overlay_path, template_id, coupon=coupon)
        with Image.open(overlay_path) as overlay:
            frame = Image.alpha_composite(frame.convert("RGBA"), overlay.convert("RGBA"))
    return frame.convert("RGB")



_EXT_FUNDO = {".jpg", ".jpeg", ".png", ".webp"}


def _fundo_foto_pronta(n_cenas):
    """Fundo a partir de uma foto pronta da pasta data/video_backgrounds/fotos (sem esperar o FLUX).

    Devolve (lista de fundos, False) ou None quando a pasta está vazia ou FASHION_FUNDO_FOTO=0.
    A foto é ajustada ao 9:16 e levemente desfocada uma única vez; o resultado fica em cache.
    """
    if os.getenv("FASHION_FUNDO_FOTO", "1") == "0":
        return None
    from PIL import Image, ImageFilter, ImageOps
    from ai import flux_client as fx
    from config import BACKGROUNDS_DIR

    pasta = Path(BACKGROUNDS_DIR) / "fotos"
    fotos = sorted(p for p in pasta.glob("*") if p.suffix.lower() in _EXT_FUNDO) if pasta.is_dir() else []
    if not fotos:
        return None
    w, h = fx.TAMANHOS["Vertical 9:16 (Reels/Shorts)"]["final"]
    origem = random.choice(fotos)
    cache = pasta / "_prontos"
    cache.mkdir(exist_ok=True)
    destino = cache / f"{origem.stem}_{w}x{h}_{int(origem.stat().st_mtime)}.png"
    if not destino.is_file():
        try:
            with Image.open(origem) as im:
                base = ImageOps.fit(ImageOps.exif_transpose(im).convert("RGB"), (w, h), Image.Resampling.LANCZOS)
            base.filter(ImageFilter.GaussianBlur(4)).save(destino, "PNG")
        except Exception as e:
            logging.getLogger(__name__).warning("Foto de fundo %s não pôde ser usada: %s", origem.name, e)
            return None
    extras = fx.derivar_variacoes(destino, max(0, n_cenas - 1))
    return [str(destino)] + [str(e) for e in extras], False


def _cenario_flux(photos, campaign, product, warnings):
    """(fundos, apoiado). Usa uma foto pronta se houver; senão o FLUX. FASHION_FLUX=0 e sem foto: (None, False)."""
    pronto = _fundo_foto_pronta(len(campaign["scenes"]))
    if pronto is not None:
        return pronto
    if os.getenv("FASHION_FLUX", "1") == "0":
        return None, False
    from ai.cenario_produto import cenarios_de_apoio
    from engine.animated_renderer import plan
    from engine.cutout import cor_dominante, preparar_produto
    from engine.pronto import _fundos_flux

    usadas = [preparar_produto(f) for f in photos[:len(campaign["scenes"])]]
    # só apoia na superfície se todas as fotos usadas foram recortadas (foto retangular ficaria estranha)
    cenas = cenarios_de_apoio(product["name"]) if all(m == "recorte" for _, m in usadas) else ()
    p = plan(campaign, product, "auto")
    fundos = _fundos_flux(p["tema"], p["cores"], "Vertical 9:16 (Reels/Shorts)", len(campaign["scenes"]),
                          cor_dominante(usadas[0][0]), lambda *_: None, warnings, cenas)
    if fundos is None and warnings:
        logging.getLogger(__name__).warning(warnings[-1])
    return fundos, bool(fundos and cenas)


def generate_product_video(product, caption="", duration=20, output=None,
                           template_id="editorial", music_path=None, coupon=None, audio_viral=None):
    """Gera o vídeo com o motor animado do Estúdio IA; áudio continua sob controle do Fashion Ads."""
    from engine.animated_renderer import AnimatedAd
    from engine.roteiro import gerar_roteiro

    if not shutil.which("ffmpeg"):
        raise RuntimeError("FFmpeg não está instalado.")
    try:
        duration = int(duration)
    except (TypeError, ValueError):
        raise ValueError("A duração deve ser um número inteiro.")
    if not 15 <= duration <= 30:
        raise ValueError("A duração deve estar entre 15 e 30 segundos.")

    photos = [
        str(Path(path).expanduser().resolve())
        for path in split_images(product.get("images"))
        if Path(path).expanduser().is_file()
    ][:8]
    if not photos:
        raise RuntimeError("O produto não possui fotos válidas.")

    VIDEO_DIR.mkdir(parents=True, exist_ok=True)
    if output is None:
        output = VIDEO_DIR / f"video_{uuid.uuid4().hex}.mp4"
    else:
        output = Path(output).expanduser().resolve()
        output.parent.mkdir(parents=True, exist_ok=True)

    studio_product = {
        "name": str(product.get("title") or product.get("name") or "Produto"),
        "description": str(product.get("description") or ""),
        "price": str(product.get("price") or ""),
    }

    marca = [time.time()]

    def etapa(nome):
        print(f"[tempo] {nome}: {time.time() - marca[0]:.0f} s", flush=True)
        marca[0] = time.time()

    # Qwen3:4b decide nicho, público, conceito, direção visual, paleta e cenas.
    campaign, origin, warnings = gerar_roteiro(
        studio_product,
        duration,
        "Vertical 9:16 (Reels/Shorts)",
        usar_ia=True,
        tentativas=1,
    )
    if caption:
        campaign["social_caption"] = str(caption)

    etapa(f"roteiro ({origin})")
    fundos, apoio = _cenario_flux(photos, campaign, studio_product, warnings)
    etapa("recorte e cenário")

    ad = AnimatedAd(
        photos,
        campaign,
        studio_product,
        "Vertical 9:16 (Reels/Shorts)",
        fps=24,
        theme="auto",
        cutout_mode="auto",
        backgrounds=fundos,
        apoiado=apoio,
        escala=float(os.getenv("FASHION_VIDEO_ESCALA", "0.6667")),   # 0,6667 = 720x1280; 1 = 1080x1920
    )
    etapa("preparo das fotos")
    ad.render(output, workers=min(4, os.cpu_count() or 1))
    etapa("renderização dos quadros")

    if not output.is_file() or output.stat().st_size == 0:
        raise RuntimeError("O novo motor não criou um MP4 válido.")

    # Áudio em alta: a IA escolhe uma faixa Creative Commons popular e o yt-dlp baixa 20 s dela.
    # Se algo falhar, segue com a música local (music_path) como antes.
    from modules import viral_audio
    if audio_viral is None:
        audio_viral = viral_audio.habilitado()
    if audio_viral:
        try:
            faixa = viral_audio.escolher_e_baixar(studio_product, duration=min(duration, 20))
            music_path = faixa["path"]
            Path(str(output) + ".creditos.txt").write_text(faixa["credito"] + "\n", encoding="utf-8")
            etapa(f"áudio em alta: {faixa['titulo'][:50]}")
        except Exception as e:
            logging.getLogger(__name__).warning("Áudio em alta indisponível (%s); usando a música local.", e)

    # Importante: o Estúdio entrega vídeo mudo. A escolha e a mixagem musical
    # pertencem exclusivamente ao Fashion Ads Manager.
    if music_path:
        final = _add_music_to_video(output, music_path, duration)
        etapa("música")
        return final
    return str(output)
