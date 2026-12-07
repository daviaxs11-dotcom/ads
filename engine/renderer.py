from pathlib import Path
import shutil, subprocess, tempfile
from PIL import Image, ImageDraw, ImageFont, ImageOps
from config import OUTPUT_DIR

def _font(size=54, bold=True):
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf"
    ]
    for p in candidates:
        if Path(p).exists():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()

def make_card(image_path, scene, campaign, product, index, size=(1080,1920)):
    W,H=size
    img=Image.open(image_path).convert("RGB")
    img=ImageOps.fit(img, (W, int(H*0.72)), method=Image.Resampling.LANCZOS, centering=(0.5,0.5))
    canvas=Image.new("RGB",(W,H), "#111827")
    canvas.paste(img,(0,0))
    draw=ImageDraw.Draw(canvas)
    palette=campaign.get("color_palette") or ["#FFFFFF"]
    accent=palette[0] if palette and isinstance(palette[0],str) else (palette[0].get("hex", "#FFFFFF") if palette and isinstance(palette[0],dict) else "#FFFFFF")
    # Contraste e hierarquia simples para um render inicial robusto.
    draw.rectangle((0,int(H*.72),W,H), fill="#111827")
    title=scene.get("on_screen_text") or product.get("name","")
    draw.text((70,int(H*.76)), title[:60], font=_font(62), fill=accent)
    desc=scene.get("purpose","")
    draw.text((70,int(H*.83)), desc[:85], font=_font(34,False), fill="#F3F4F6")
    price=product.get("price","")
    if price:
        draw.text((70,int(H*.90)), str(price), font=_font(68), fill="#FFFFFF")
    cta=campaign.get("call_to_action","")
    draw.text((70,int(H*.96)), cta[:55], font=_font(30,False), fill="#D1D5DB")
    return canvas

def render_slideshow(image_paths, campaign, product, filename, format_name="Vertical 9:16 (Reels/Shorts)", fps=24):
    if not shutil.which("ffmpeg"):
        raise RuntimeError("FFmpeg não foi encontrado. Instale-o no sistema antes de renderizar.")
    if not image_paths:
        raise ValueError("Adicione ao menos uma foto do produto.")
    scenes=campaign.get("scenes") or []
    if not scenes:
        raise ValueError("O roteiro não contém cenas.")
    sizes = {
        "Vertical 9:16 (Reels/Shorts)": (1080, 1920),
        "Quadrado 1:1": (1080, 1080),
        "Horizontal 16:9": (1920, 1080),
    }
    width, height = sizes.get(format_name, (1080, 1920))
    out=OUTPUT_DIR/filename
    with tempfile.TemporaryDirectory(prefix="estudio_ia_") as tmp:
        tmp=Path(tmp)
        clips=[]
        for i, scene in enumerate(scenes):
            source=Path(image_paths[min(i,len(image_paths)-1)])
            card=make_card(source,scene,campaign,product,i,size=(width,height))
            png=tmp/f"scene_{i:02d}.png"
            card.save(png)
            duration=max(1.0,float(scene.get("duration_seconds",3)))
            clip=tmp/f"clip_{i:02d}.mp4"
            cmd=["ffmpeg","-y","-loop","1","-i",str(png),"-t",str(duration),
                 "-vf",f"scale={width}:{height},zoompan=z='min(zoom+0.0005,1.04)':d={int(duration*fps)}:s={width}x{height}:fps={fps},format=yuv420p",
                 "-r",str(fps),"-an","-c:v","libx264","-preset","ultrafast","-crf","23",str(clip)]
            subprocess.run(cmd,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
            clips.append(clip)
        concat=tmp/"concat.txt"
        concat.write_text("".join(f"file '{p.as_posix()}'\n" for p in clips),encoding="utf-8")
        subprocess.run(["ffmpeg","-y","-f","concat","-safe","0","-i",str(concat),"-c","copy",str(out)],
                       check=True,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
    return out
