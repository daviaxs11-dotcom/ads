"""Geração local de vídeos promocionais verticais com FFmpeg."""
import shutil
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


def _make_overlay(product, caption, destination, template_id="editorial"):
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

    _draw_lines(
        draw, title, _font(49, True),
        90, 235, 890, white,
        max_lines=2, spacing=10,
    )

    # Rodapé comercial
    footer = (55, 1460, 1025, 1825)
    draw.rounded_rectangle(
        footer,
        radius=18 if template_id == "minimal" else 34,
        fill=panel,
    )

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
            font=_font(65, True),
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


def generate_product_video(product, caption="", duration=20, output=None, template_id="editorial"):
    """Gera vídeo MP4 vertical com FFmpeg ou Remotion, conforme o modelo."""

    # Modelos Remotion usam o renderizador externo e mantêm o fluxo de fotos local.
    if str(template_id).startswith("remotion_"):
        from modules.remotion_video import generate_remotion_product_video

        return generate_remotion_product_video(
            product=product,
            caption=caption,
            duration=duration,
            output=output,
            template_id=template_id,
        )

    # Os cinco modelos originais continuam usando FFmpeg.
    if not shutil.which("ffmpeg"):
        raise RuntimeError("FFmpeg não está instalado.")

    try:
        duration = int(duration)
    except (TypeError, ValueError):
        raise ValueError("A duração deve ser um número inteiro.")

    if not 15 <= duration <= 30:
        raise ValueError("A duração deve estar entre 15 e 30 segundos.")

    photos = [
        Path(p)
        for p in split_images(product.get("images"))
        if Path(p).is_file()
    ][:8]

    if not photos:
        raise RuntimeError("O produto não possui fotos válidas.")

    VIDEO_DIR.mkdir(parents=True, exist_ok=True)

    if output is None:
        output = VIDEO_DIR / f"video_{uuid.uuid4().hex}.mp4"
    else:
        output = Path(output)
        output.parent.mkdir(parents=True, exist_ok=True)

    segment = duration / len(photos)

    with tempfile.TemporaryDirectory(prefix="fashion_video_") as temp:
        overlay = Path(temp) / "overlay.png"
        _make_overlay(product, caption, overlay, template_id)

        command = [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y"
        ]

        for photo in photos:
            command += [
                "-loop", "1",
                "-framerate", str(FPS),
                "-t", str(segment),
                "-i", str(photo),
            ]

        overlay_index = len(photos)
        command += ["-loop", "1", "-i", str(overlay)]

        filters = []

        for index in range(len(photos)):
            filters.append(
                f"[{index}:v]"
                f"scale=940:1050:force_original_aspect_ratio=decrease,"
                f"pad={WIDTH}:{HEIGHT}:(ow-iw)/2:(oh-ih)/2:color=0x11131a,"
                f"setsar=1,"
                f"trim=duration={segment},"
                f"setpts=PTS-STARTPTS[v{index}]"
            )

        inputs = "".join(f"[v{i}]" for i in range(len(photos)))
        filters.append(
            f"{inputs}concat=n={len(photos)}:v=1:a=0[base]"
        )
        filters.append(f"[{overlay_index}:v]format=rgba[ov]")
        filters.append(
            "[base][ov]overlay=0:0:shortest=1,"
            "format=yuv420p[out]"
        )

        command += [
            "-filter_complex", ";".join(filters),
            "-map", "[out]",
            "-an",
            "-t", str(duration),
            "-r", str(FPS),
            "-c:v", "libx264",
            "-preset", "medium",
            "-crf", "21",
            "-pix_fmt", "yuv420p",
            "-movflags", "+faststart",
            str(output),
        ]

        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=600,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(
                "A geração do vídeo excedeu 10 minutos."
            ) from exc

        if result.returncode != 0:
            raise RuntimeError(
                "Erro ao gerar vídeo com FFmpeg: "
                + (result.stderr or "erro desconhecido")[-2500:]
            )

    if not output.is_file() or output.stat().st_size == 0:
        raise RuntimeError("O arquivo de vídeo não foi criado corretamente.")

    return str(output)
