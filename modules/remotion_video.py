"""Renderização local de anúncios KedaStore com Remotion."""
import json
import os
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

from PIL import Image, ImageOps

from modules.images import split_images

BASE = Path(__file__).resolve().parents[1]
REMOTION_DIR = BASE / "resources" / "free-remotion-templates"
PUBLIC_DIR = REMOTION_DIR / "public"
VIDEO_DIR = BASE / "data" / "videos"

REMOTION_TEMPLATE_IDS = {
    "remotion_editorial",
    "remotion_flash",
    "remotion_minimal",
    "remotion_collage",
    "remotion_launch",
    "remotion_luxury",
    "remotion_bokeh",
    "remotion_glass",
    "remotion_street",
    "remotion_catalog",
    "remotion_sunset",
    "remotion_mono",
}

BADGES = {
    "remotion_editorial": "CURADORIA ESPECIAL",
    "remotion_flash": "OFERTA ESPECIAL",
    "remotion_minimal": "NOVOS PRODUTOS",
    "remotion_collage": "SEU NOVO LOOK",
    "remotion_launch": "NOVA COLEÇÃO",
    "remotion_luxury": "SELEÇÃO PREMIUM",
    "remotion_bokeh": "DESTAQUE DA VEZ",
    "remotion_glass": "ESTILO E SOFISTICAÇÃO",
    "remotion_street": "FASHION STREET",
    "remotion_catalog": "ESCOLHA SEU LOOK",
    "remotion_sunset": "COLEÇÃO ESPECIAL",
    "remotion_mono": "DESIGN ATEMPORAL",
}


def _node_binary():
    """Localiza Node.js mesmo quando o Streamlit foi iniciado sem PATH do shell."""
    candidates = [
        shutil.which("node"),
        str(Path.home() / ".local" / "bin" / "node"),
        str(
            Path.home()
            / ".local" / "opt"
            / "node-v24.22.3-linux-x64" / "bin" / "node"
        ),
    ]

    for candidate in candidates:
        if candidate:
            path = Path(candidate).expanduser()
            if path.is_file() and os.access(path, os.X_OK):
                return str(path)

    raise RuntimeError(
        "Node.js não encontrado. Verifique a instalação em ~/.local/bin/node."
    )


def _clean_text(value, limit=160):
    text = " ".join(str(value or "").split())
    if len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0].rstrip(" .,;:-") + "…"
    return text


def _prepare_photo(source, destination):
    """Normaliza a foto localmente para JPEG compatível com o navegador."""
    try:
        with Image.open(source) as original:
            image = ImageOps.exif_transpose(original)

            if image.mode in ("RGBA", "LA") or "transparency" in image.info:
                rgba = image.convert("RGBA")
                background = Image.new("RGB", rgba.size, "white")
                background.paste(rgba, mask=rgba.getchannel("A"))
                image = background
            else:
                image = image.convert("RGB")

            image.thumbnail((2400, 2400))
            image.save(
                destination,
                format="JPEG",
                quality=90,
                optimize=True,
            )
    except Exception as exc:
        raise RuntimeError(
            f"Não foi possível preparar a foto {Path(source).name}: {exc}"
        ) from exc


def generate_remotion_product_video(
    product,
    caption="",
    duration=20,
    output=None,
    template_id="remotion_editorial",
    coupon=None,
):
    """Gera MP4 vertical usando fotos e dados locais do produto."""
    if template_id not in REMOTION_TEMPLATE_IDS:
        raise ValueError("Modelo Remotion desconhecido.")

    try:
        duration = int(duration)
    except (TypeError, ValueError):
        raise ValueError("A duração deve ser um número inteiro.")

    if not 15 <= duration <= 30:
        raise ValueError("A duração deve estar entre 15 e 30 segundos.")

    cli = REMOTION_DIR / "node_modules" / "@remotion" / "cli" / "remotion-cli.js"
    if not cli.is_file():
        raise RuntimeError(
            "Remotion não encontrado. Verifique a pasta da biblioteca externa."
        )

    if not (REMOTION_DIR / "src" / "index.ts").is_file():
        raise RuntimeError("Arquivo de entrada do Remotion não encontrado.")

    raw_images = split_images(product.get("images"))
    photos = []

    for raw in raw_images:
        path = Path(raw).expanduser()
        if not path.is_absolute():
            path = BASE / path
        if path.is_file():
            photos.append(path)

    photos = photos[:8]
    if not photos:
        raise RuntimeError("O produto não possui fotos válidas.")

    VIDEO_DIR.mkdir(parents=True, exist_ok=True)
    if output is None:
        output = VIDEO_DIR / f"kedastore_{uuid.uuid4().hex}.mp4"
    else:
        output = Path(output).expanduser()
        if not output.is_absolute():
            output = BASE / output
        output.parent.mkdir(parents=True, exist_ok=True)

    job_id = uuid.uuid4().hex
    job_public_dir = PUBLIC_DIR / "kedastore-products" / job_id
    job_public_dir.mkdir(parents=True, exist_ok=False)

    props_path = None

    try:
        image_names = []

        for index, photo in enumerate(photos, start=1):
            filename = f"produto_{index:02d}.jpg"
            _prepare_photo(photo, job_public_dir / filename)
            image_names.append(f"kedastore-products/{job_id}/{filename}")

        old_price = (
            product.get("old_price")
            or product.get("compare_at_price")
            or ""
        )

        props = {
            "templateId": template_id,
            "brand": "KEDASTORE",
            "title": _clean_text(product.get("title"), 105)
                or "Confira este produto",
            "description": _clean_text(
                caption or product.get("description"), 105
            ),
            "price": _clean_text(product.get("price"), 45),
            "oldPrice": _clean_text(old_price, 35),
            "badge": BADGES[template_id],
            "cta": "COMPRE AGORA",
            "couponLabel": (
                "RESGATE PELO LINK"
                if coupon and coupon.get("link_only")
                else f"CÓDIGO: {coupon.get('code')}"
                if coupon and coupon.get("code")
                else ""
            ),
            "couponOff": coupon.get("off", "") if coupon else "",
            "couponNote": coupon.get("note", "") if coupon else "",
            "images": image_names,
            "durationSeconds": duration,
        }

        out_dir = REMOTION_DIR / "out"
        out_dir.mkdir(parents=True, exist_ok=True)

        fd, props_path = tempfile.mkstemp(
            prefix="kedastore_props_",
            suffix=".json",
            dir=out_dir,
        )
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(props, handle, ensure_ascii=False)

        node = _node_binary()
        env = os.environ.copy()
        env["PATH"] = (
            str(Path(node).parent)
            + os.pathsep
            + str(Path.home() / ".local" / "bin")
            + os.pathsep
            + env.get("PATH", "")
        )

        last_frame = duration * 30 - 1
        command = [
            node,
            str(cli),
            "render",
            "src/index.ts",
            "kedastore-product-ad",
            str(output),
            f"--props={props_path}",
            f"--frames=0-{last_frame}",
            "--codec=h264",
            "--concurrency=2",
        ]

        try:
            result = subprocess.run(
                command,
                cwd=str(REMOTION_DIR),
                env=env,
                capture_output=True,
                text=True,
                timeout=900,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(
                "A renderização Remotion excedeu 15 minutos."
            ) from exc
        except OSError as exc:
            raise RuntimeError(
                f"Não foi possível iniciar o Remotion: {exc}"
            ) from exc

        if result.returncode != 0:
            details = (result.stderr or result.stdout or "")[-4000:]
            raise RuntimeError(
                "Erro ao renderizar o anúncio com Remotion:\n" + details
            )

        if not output.is_file() or output.stat().st_size == 0:
            raise RuntimeError("O MP4 não foi criado corretamente.")

        return str(output)

    finally:
        shutil.rmtree(job_public_dir, ignore_errors=True)

        try:
            (PUBLIC_DIR / "kedastore-products").rmdir()
        except OSError:
            pass

        if props_path:
            try:
                Path(props_path).unlink(missing_ok=True)
            except OSError:
                pass
