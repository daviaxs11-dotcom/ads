"""Controle de qualidade automático: o que antes você descobria assistindo ao vídeo, agora é checado em código.

1. `checar_plano`: antes de renderizar. Texto cortado/estourando, textos sobre o produto, preço e botão fora da
   tela ou se sobrepondo.
2. `checar_video`: depois de renderizar. Arquivo, resolução, duração, codecs, áudio, quadros pretos/congelados
   e produto realmente visível no centro do quadro.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np


@dataclass
class Item:
    nome: str
    ok: bool
    detalhe: str = ""
    grave: bool = True            # grave=False vira aviso (não reprova o anúncio)


@dataclass
class Relatorio:
    itens: list[Item] = field(default_factory=list)

    def add(self, nome: str, ok: bool, detalhe: str = "", grave: bool = True) -> None:
        self.itens.append(Item(nome, bool(ok), detalhe, grave))

    @property
    def aprovado(self) -> bool:
        return all(i.ok or not i.grave for i in self.itens)

    @property
    def falhas(self) -> list[Item]:
        return [i for i in self.itens if not i.ok]

    def como_dict(self) -> dict:
        return dict(aprovado=self.aprovado,
                    itens=[dict(nome=i.nome, ok=i.ok, detalhe=i.detalhe, grave=i.grave) for i in self.itens])


# --------------------------------------------------------------------------------------
# Antes de renderizar
# --------------------------------------------------------------------------------------
def checar_plano(ad) -> Relatorio:
    """`ad` é um engine.animated_renderer.AnimatedAd já montado."""
    r = Relatorio()
    W, H = ad.W, ad.H
    topo_titulo = int(H * ad.fmt["title_y"])
    topo_produto = ad.base_y - max(p["ph"] for p in ad.produtos)
    for c in ad.cenas:
        b = c.get("bloco")
        if b is None:
            r.add(f"Cena {c['i'] + 1}: só o produto em destaque (sem texto)", True)
            continue
        r.add(f"Cena {c['i'] + 1}: cabe acima do produto", topo_titulo + b.height <= topo_produto + 8,
              f"texto termina em y={topo_titulo + b.height}, produto começa em y={topo_produto}")
        r.add(f"Cena {c['i'] + 1}: texto não foi truncado", "…" not in (c.get("texto") or "") and
              not str(c.get("texto") or "").endswith("..."), c.get("texto") or "")
    for nome, spr, pos in (("preço", ad.s_preco, ad.pos_preco), ("botão de chamada", ad.s_cta, ad.pos_cta)):
        if spr is None or pos is None:
            continue
        x, y = pos
        r.add(f"{nome.capitalize()} dentro da tela", x >= 0 and y >= 0 and x + spr.width <= W and y + spr.height <= H,
              f"posição {x},{y} tamanho {spr.width}x{spr.height} em {W}x{H}")
    if ad.s_preco is not None and ad.s_cta is not None and ad.pos_preco and ad.pos_cta:
        (x1, y1), (x2, y2) = ad.pos_preco, ad.pos_cta
        sobrepoe = not (x1 + ad.s_preco.width <= x2 or x2 + ad.s_cta.width <= x1 or
                        y1 + ad.s_preco.height <= y2 or y2 + ad.s_cta.height <= y1)
        r.add("Preço e botão não se sobrepõem", not sobrepoe)
    if ad.fmt["stacked"] and ad.s_preco is not None and ad.pos_preco:
        r.add("Preço abaixo do produto", ad.pos_preco[1] >= ad.base_y, f"preço em y={ad.pos_preco[1]}")
    return r


# --------------------------------------------------------------------------------------
# Depois de renderizar
# --------------------------------------------------------------------------------------
def _ffprobe(video: Path) -> dict:
    exe = shutil.which("ffprobe")
    if not exe:
        raise RuntimeError("ffprobe não encontrado (vem junto com o FFmpeg).")
    r = subprocess.run([exe, "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(video)],
                       capture_output=True, text=True, errors="replace")
    if r.returncode != 0:
        raise RuntimeError("ffprobe não conseguiu ler o vídeo: " + r.stderr[-200:])
    return json.loads(r.stdout)


def _amostras(video: Path, fps: float = 2.0, largura: int = 108, altura: int = 192) -> np.ndarray:
    ffmpeg = shutil.which("ffmpeg")
    r = subprocess.run([ffmpeg, "-v", "error", "-i", str(video), "-vf", f"fps={fps},scale={largura}:{altura}",
                        "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True)
    dados = np.frombuffer(r.stdout, dtype=np.uint8)
    n = dados.size // (largura * altura)
    return dados[: n * largura * altura].reshape(n, altura, largura).astype(np.float32)


def checar_video(video: Path, largura: int, altura: int, duracao: float, com_audio: bool) -> Relatorio:
    r = Relatorio()
    video = Path(video)
    r.add("Arquivo gerado", video.is_file() and video.stat().st_size > 200_000,
          f"{video.stat().st_size / 1e6:.1f} MB" if video.is_file() else "não existe")
    if not video.is_file():
        return r
    try:
        info = _ffprobe(video)
    except RuntimeError as e:
        r.add("Vídeo legível", False, str(e))
        return r
    vs = next((s for s in info["streams"] if s.get("codec_type") == "video"), None)
    au = next((s for s in info["streams"] if s.get("codec_type") == "audio"), None)
    r.add("Tem vídeo", vs is not None)
    if vs is None:
        return r
    r.add(f"Resolução {largura}x{altura}", (vs.get("width"), vs.get("height")) == (largura, altura),
          f"{vs.get('width')}x{vs.get('height')}")
    r.add("Codec H.264 / yuv420p (toca em qualquer rede social)",
          vs.get("codec_name") == "h264" and vs.get("pix_fmt") == "yuv420p",
          f"{vs.get('codec_name')} / {vs.get('pix_fmt')}")
    dur = float(info["format"].get("duration", 0) or 0)
    r.add("Duração correta", abs(dur - duracao) <= 0.35, f"{dur:.2f}s (esperado {duracao:.2f}s)")
    r.add("Tem áudio" if com_audio else "Sem áudio (como pedido)", (au is not None) == com_audio,
          au.get("codec_name", "") if au else "")
    try:
        q = _amostras(video)
    except Exception as e:                      # ffmpeg falhou na amostragem
        r.add("Quadros analisáveis", False, str(e), grave=False)
        return r
    if len(q) < 4:
        r.add("Quadros analisáveis", False, f"só {len(q)} amostras", grave=False)
        return r
    meio = q[1:-1]
    brilho = meio.reshape(len(meio), -1).mean(axis=1)
    r.add("Sem quadros pretos no meio do vídeo", float(brilho.min()) > 10.0, f"brilho mínimo {brilho.min():.0f}/255")
    mov = np.abs(np.diff(q.reshape(len(q), -1), axis=0)).mean(axis=1)
    r.add("Vídeo não está congelado", float((mov > 0.12).mean()) >= 0.8, f"{(mov > 0.12).mean() * 100:.0f}% dos intervalos têm movimento")
    h, w = q.shape[1:]
    centro = meio[:, int(h * 0.30):int(h * 0.70), int(w * 0.22):int(w * 0.78)]
    contraste = float(centro.reshape(len(centro), -1).std(axis=1).mean())
    r.add("Produto visível no centro", contraste > 14.0, f"contraste local {contraste:.0f}", grave=False)
    return r
