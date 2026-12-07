"""Gera o cenário de fundo com FLUX.1-schnell quantizado, chamando o `sd-cli` do stable-diffusion.cpp.

Roda 100% local, em CPU. O produto NUNCA entra no prompt: o FLUX só cria o cenário e o produto real
(recortado da sua foto) é colocado por cima pelo renderizador, para marca e rótulo ficarem fiéis.
"""
from __future__ import annotations

import functools
import hashlib
import os
import re
import shlex
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np
from PIL import Image

from config import BACKGROUNDS_DIR, FLUX_EXTRA_ARGS, FLUX_MODELS_DIR, FLUX_THREADS, SD_CLI

# Tamanhos (largura, altura) por formato. Todos múltiplos de 16, como o FLUX exige.
# "teste" serve para medir o tempo na sua CPU; "final" é a qualidade de uso.
TAMANHOS = {
    "Vertical 9:16 (Reels/Shorts)": {"teste": (512, 896), "final": (720, 1280)},
    "Quadrado 1:1": {"teste": (512, 512), "final": (768, 768)},
    "Horizontal 16:9": {"teste": (896, 512), "final": (1280, 720)},
}

_CANDIDATOS_CLI = ("sd-cli", "sd")
_PASTAS_CLI = ("~/stable-diffusion.cpp/build/bin", "~/Downloads/stable-diffusion.cpp/build/bin",
               "~/Downloads/estudio_ia_publicitaria/stable-diffusion.cpp/build/bin")
_PASTAS_MODELOS = ("~/stable-diffusion.cpp/models", "~/Downloads/stable-diffusion.cpp/models",
                   "~/Downloads/estudio_ia_publicitaria/stable-diffusion.cpp/models",
                   "~/Downloads/estudio_ia_publicitaria/models/flux", "~/models/flux")


def threads_otimas() -> int:
    """Núcleos FÍSICOS (hyper-threading costuma piorar o tempo no ggml). Cai para os lógicos se não souber."""
    try:
        pares = set()
        fis = cor = None
        for linha in Path("/proc/cpuinfo").read_text().splitlines() + [""]:
            if linha.startswith("physical id"):
                fis = linha.split(":")[1].strip()
            elif linha.startswith("core id"):
                cor = linha.split(":")[1].strip()
            elif not linha.strip():
                if cor is not None:
                    pares.add((fis, cor))
                fis = cor = None
        if pares:
            return len(pares)
    except OSError:
        pass
    return os.cpu_count() or 4


@functools.lru_cache(maxsize=8)
def suporta_flag(cli: str, flag: str) -> bool:
    """True se o sd-cli instalado lista `flag` na ajuda (evita passar argumento que a versão rejeita)."""
    try:
        r = subprocess.run([cli, "--help"], capture_output=True, text=True, timeout=20, errors="replace")
        return flag in (r.stdout + r.stderr)
    except (OSError, subprocess.SubprocessError):
        return False


class FluxError(RuntimeError):
    pass


@dataclass
class FluxConfig:
    cli: str
    diffusion: str
    vae: str
    clip_l: str
    t5xxl: str
    threads: int = 0
    extra_args: str = ""


# --------------------------------------------------------------------------------------
# Localização dos arquivos
# --------------------------------------------------------------------------------------
def achar_cli(informado: str = "") -> str:
    """Devolve o caminho do sd-cli (ou sd), ou '' se não achar."""
    for cand in (informado, SD_CLI):
        if cand:
            p = Path(cand).expanduser()
            if p.is_file():
                return str(p)
            achado = shutil.which(cand)
            if achado:
                return achado
    for nome in _CANDIDATOS_CLI:
        achado = shutil.which(nome)
        if achado:
            return achado
    for pasta in _PASTAS_CLI:
        for nome in _CANDIDATOS_CLI:
            p = Path(pasta).expanduser() / nome
            if p.is_file():
                return str(p)
    return ""


def _primeiro(pasta: Path, padroes: list[str]) -> str:
    for padrao in padroes:
        achados = sorted(pasta.rglob(padrao)) if pasta.is_dir() else []
        if achados:
            return str(achados[0])
    return ""


def achar_modelos(pasta: str = "") -> dict[str, str]:
    """Procura os 4 arquivos do FLUX numa pasta (e subpastas). Valores vazios = não encontrado."""
    candidatas = [pasta, FLUX_MODELS_DIR, *_PASTAS_MODELOS]
    melhor: dict[str, str] = {}
    for c in candidatas:
        if not c:
            continue
        base = Path(c).expanduser()
        achados = dict(
            diffusion=_primeiro(base, ["flux1-schnell*.gguf", "flux*schnell*.gguf"]),
            vae=_primeiro(base, ["ae.safetensors", "ae.sft"]),
            clip_l=_primeiro(base, ["clip_l.safetensors"]),
            t5xxl=_primeiro(base, ["t5xxl*.gguf", "t5xxl*.safetensors"]),
        )
        if sum(bool(v) for v in achados.values()) > sum(bool(v) for v in melhor.values()):
            melhor = achados
        if all(achados.values()):
            break
    return melhor or dict(diffusion="", vae="", clip_l="", t5xxl="")


def verificar(cfg: FluxConfig) -> list[str]:
    """Lista de problemas encontrados (vazia = tudo certo)."""
    problemas = []
    if not cfg.cli or not Path(cfg.cli).is_file():
        problemas.append("Executável sd-cli não encontrado.")
    rotulos = dict(diffusion="modelo FLUX (flux1-schnell-*.gguf)", vae="ae.safetensors",
                   clip_l="clip_l.safetensors", t5xxl="T5 (t5xxl-*.gguf)")
    for campo, rotulo in rotulos.items():
        caminho = getattr(cfg, campo)
        if not caminho or not Path(caminho).is_file():
            problemas.append(f"Arquivo não encontrado: {rotulo}.")
    return problemas


# --------------------------------------------------------------------------------------
# Geração
# --------------------------------------------------------------------------------------
def _nome_cache(prompt: str, w: int, h: int, steps: int, seed: int, cfg: FluxConfig) -> str:
    chave = (f"{prompt}|{w}x{h}|{steps}|{seed}|{Path(cfg.diffusion).name}|{Path(cfg.t5xxl).name}|"
             f"{Path(cfg.vae).name}|{Path(cfg.clip_l).name}")
    return "flux_" + hashlib.sha1(chave.encode("utf-8")).hexdigest()[:12] + ".png"


def imagem_ok(caminho: Path, largura: int, altura: int) -> str | None:
    """None se o PNG gerado serve de fundo; senão, o motivo. Evita usar (ou guardar em cache) um arquivo
    corrompido, com tamanho trocado ou praticamente uniforme (preto/branco), que viraria o 'fundo errado'."""
    try:
        with Image.open(caminho) as im:
            im.load()
            if im.size != (largura, altura):
                return f"tamanho {im.size[0]}x{im.size[1]} em vez de {largura}x{altura}"
            amostra = np.asarray(im.convert("L").resize((64, 64)), dtype=np.float32)
    except Exception as e:
        return f"arquivo ilegível ({e.__class__.__name__})"
    if float(amostra.std()) < 2.0:
        return "imagem praticamente uniforme (sem conteúdo)"
    return None


def montar_comando(cfg: FluxConfig, prompt: str, w: int, h: int, steps: int, seed: int, destino: Path) -> list[str]:
    cmd = [cfg.cli,
           "--diffusion-model", cfg.diffusion, "--vae", cfg.vae,
           "--clip_l", cfg.clip_l, "--t5xxl", cfg.t5xxl,
           "-p", prompt,
           "--cfg-scale", "1.0", "--sampling-method", "euler", "--steps", str(steps),
           "-W", str(w), "-H", str(h), "--seed", str(seed),
           "-o", str(destino), "-v"]
    threads = cfg.threads or FLUX_THREADS or threads_otimas()
    cmd += ["-t", str(threads)]
    extras = cfg.extra_args or FLUX_EXTRA_ARGS
    if "--diffusion-fa" not in extras and suporta_flag(cfg.cli, "--diffusion-fa"):
        cmd.append("--diffusion-fa")                  # flash attention: menos memória e mais rápido na CPU
    if extras.strip():
        cmd += shlex.split(extras)
    return cmd


def _explicar_falha(codigo: int, linhas: list[str], cmd: list[str]) -> str:
    """Mensagem útil: a linha de erro de verdade (não o final da ajuda) + o comando executado."""
    achou_ajuda = any(l.lower().startswith(("usage", "arguments:", "options:")) or "--list-builtins" in l
                      for l in linhas)
    suspeitas = [l for l in linhas if not l.startswith("-") and
                 re.search(r"error|invalid|unknown|unrecogni[sz]ed|unexpected|require|missing|not found|failed|"
                           r"cannot|can't|alloc", l, re.I)]
    corpo = suspeitas[:6] or [l for l in linhas if not l.startswith("-")][:8]
    texto = f"O sd-cli terminou com código {codigo}.\n" + "\n".join(corpo)
    if achou_ajuda:
        texto += ("\n(O sd-cli imprimiu a tela de ajuda: ele rejeitou algum argumento. "
                  "Confira a linha de erro acima e o comando abaixo.)")
    if any("alloc" in l.lower() or "out of memory" in l.lower() for l in linhas) or codigo in (-9, 137):
        texto += "\n(Parece falta de memória: feche o Ollama/navegador ou use o T5 menor, t5xxl-Q3_K.gguf.)"
    return texto + "\nComando executado:\n" + shlex.join(cmd)


def _mult16(v: float) -> int:
    return max(16, int(round(v / 16.0)) * 16)


def gerar_fundo(cfg: FluxConfig, prompt: str, largura: int, altura: int, steps: int = 4, seed: int = 42,
                usar_cache: bool = True, timeout_s: int = 3 * 3600, escala: float = 1.0,
                progress: Callable[[str, int | None, int | None], None] | None = None) -> tuple[Path, float]:
    """Gera uma imagem e devolve (caminho do PNG, segundos gastos; 0.0 se veio do cache).

    `escala` < 1 gera em resolução menor e amplia (Lanczos) até largura x altura: o custo do FLUX cai
    quase com o quadrado da escala, e cenários de luz/bokeh quase não perdem com a ampliação.
    `progress(linha, passo, total)` é chamado a cada linha que o sd-cli imprime;
    passo/total vêm preenchidos quando a linha mostra o andamento da difusão (ex.: 2/4).
    """
    problemas = verificar(cfg)
    if problemas:
        raise FluxError(" ".join(problemas))
    if largura % 16 or altura % 16:
        raise FluxError("Largura e altura precisam ser múltiplos de 16.")
    prompt = " ".join(prompt.split())
    if not prompt:
        raise FluxError("O prompt do fundo está vazio.")

    BACKGROUNDS_DIR.mkdir(parents=True, exist_ok=True)
    escala = min(1.0, max(0.4, float(escala)))
    gw, gh = (largura, altura) if escala >= 1.0 else (_mult16(largura * escala), _mult16(altura * escala))
    destino = BACKGROUNDS_DIR / _nome_cache(prompt + (f"|esc{escala:.2f}" if escala < 1.0 else ""),
                                            largura, altura, steps, seed, cfg)
    if usar_cache and destino.is_file() and destino.stat().st_size > 0:
        if imagem_ok(destino, largura, altura) is None:
            return destino, 0.0
        destino.unlink(missing_ok=True)      # cache ruim: gera de novo

    tmp = destino.with_suffix(".parcial.png")
    tmp.unlink(missing_ok=True)
    cmd = montar_comando(cfg, prompt, gw, gh, steps, seed, tmp)
    inicio = time.time()
    ultimas: list[str] = []
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                encoding="utf-8", errors="replace", bufsize=1)
    except OSError as e:
        raise FluxError(f"Não consegui iniciar o sd-cli: {e}") from e
    try:
        assert proc.stdout is not None
        for linha in proc.stdout:           # modo texto: \r vira \n, então a barra de progresso chega linha a linha
            linha = linha.strip()
            if not linha:
                continue
            ultimas = (ultimas + [linha])[-400:]
            if progress:
                m = re.search(r"(\d+)\s*/\s*(\d+)\s*-", linha)
                progress(linha, int(m.group(1)) if m else None, int(m.group(2)) if m else None)
            if time.time() - inicio > timeout_s:
                proc.kill()
                raise FluxError(f"A geração passou de {timeout_s // 60} min e foi interrompida.")
        codigo = proc.wait()
    except BaseException:
        proc.kill()
        tmp.unlink(missing_ok=True)
        raise
    if codigo != 0 or not tmp.is_file() or tmp.stat().st_size == 0:
        tmp.unlink(missing_ok=True)
        raise FluxError(_explicar_falha(codigo, ultimas, cmd))
    problema = imagem_ok(tmp, gw, gh)
    if problema:
        tmp.unlink(missing_ok=True)
        raise FluxError(f"O sd-cli terminou, mas a imagem gerada não serve: {problema}.\n"
                        "Comando executado:\n" + shlex.join(cmd))
    if (gw, gh) != (largura, altura):
        with Image.open(tmp) as im:
            im.convert("RGB").resize((largura, altura), Image.Resampling.LANCZOS).save(tmp, "PNG")
    tmp.replace(destino)
    return destino, time.time() - inicio


def derivar_variacoes(base: Path, n: int = 2) -> list[Path]:
    """Cria n fundos extras a partir de UM fundo gerado (espelho + zoom/recorte diferentes), em fração de
    segundo. Serve para o vídeo com um fundo por cena sem pagar 3 gerações do FLUX."""
    caixas = [(0.10, 0.04, True), (0.16, 0.10, False), (0.22, 0.02, True)]
    saidas = []
    with Image.open(base) as im:
        im = im.convert("RGB")
        w, h = im.size
        for k in range(n):
            z, dy, espelho = caixas[k % len(caixas)]
            cw, ch = int(w * (1 - z)), int(h * (1 - z))
            x0 = int((w - cw) * (0.3 if k % 2 == 0 else 0.7))
            y0 = int((h - ch) * (0.5 + dy))
            v = im.crop((x0, y0, x0 + cw, y0 + ch)).resize((w, h), Image.Resampling.LANCZOS)
            if espelho:
                v = v.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            destino = base.with_name(f"{base.stem}_v{k + 1}.png")
            v.save(destino, "PNG")
            saidas.append(destino)
    return saidas
