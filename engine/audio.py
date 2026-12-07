"""Trilha sonora do anúncio, 100% com FFmpeg (sem baixar nada, sem direitos autorais).

- Se houver músicas em assets/music (mp3/wav/m4a/ogg/flac), usa uma delas (corta no tamanho do vídeo).
- Senão, sintetiza uma trilha ambiente discreta (acordes suaves + pulso leve), com cara de vídeo de publi.
- Em todos os casos: entrada suave, saída suave e volume normalizado (-16 LUFS, padrão de Reels/Shorts).
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from config import MUSIC_DIR

EXT_MUSICA = (".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac")

# Perfis por tema: notas dos acordes (Hz), andamento (bpm; 0 = sem pulso) e força do pulso.
PERFIS = {
    "aquatico":   dict(notas=(146.83, 220.00, 261.63, 329.63), bpm=0,   pulso=0.0),    # Dm9 aberto, sem batida
    "natureza":   dict(notas=(130.81, 196.00, 261.63, 329.63), bpm=0,   pulso=0.0),    # C maior suave
    "luxo":       dict(notas=(110.00, 164.81, 220.00, 261.63), bpm=84,  pulso=0.35),   # Am, batida lenta
    "tecnologia": dict(notas=(110.00, 164.81, 220.00, 277.18), bpm=110, pulso=0.55),   # Am com pulso
    "industrial": dict(notas=(98.00, 146.83, 196.00, 233.08),  bpm=100, pulso=0.65),   # Gm, batida firme
    "neutro":     dict(notas=(130.81, 196.00, 246.94, 329.63), bpm=96,  pulso=0.30),
}


class AudioError(RuntimeError):
    pass


def _ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if not exe:
        raise AudioError("FFmpeg não foi encontrado.")
    return exe


def _rodar(cmd: list[str]) -> None:
    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    if r.returncode != 0:
        raise AudioError("FFmpeg falhou no áudio: " + (r.stderr or "")[-400:])


def listar_musicas() -> list[Path]:
    if not MUSIC_DIR.is_dir():
        return []
    return sorted(p for p in MUSIC_DIR.iterdir() if p.is_file() and p.suffix.lower() in EXT_MUSICA)


def sintetizar_trilha(duracao: float, tema: str, destino: Path) -> Path:
    """Trilha ambiente sintética, `duracao` segundos, WAV estéreo 44,1 kHz."""
    perfil = PERFIS.get(tema, PERFIS["neutro"])
    d = f"{duracao + 1.0:.2f}"
    cmd = [_ffmpeg(), "-y", "-hide_banner", "-loglevel", "error"]
    filtros, rotulos = [], []
    for k, f in enumerate(perfil["notas"]):                       # camadas do acorde, cada uma com leve "respiração"
        cmd += ["-f", "lavfi", "-i", f"sine=frequency={f}:sample_rate=44100:duration={d}"]
        filtros.append(f"[{k}:a]tremolo=f={0.11 + 0.05 * k:.2f}:d=0.55,volume={0.30 - 0.04 * k:.2f}[n{k}]")
        rotulos.append(f"[n{k}]")
    n = len(perfil["notas"])
    filtros.append("".join(rotulos) + f"amix=inputs={n}:normalize=0,lowpass=f=1400[pad]")
    saida = "[pad]"
    if perfil["bpm"] and perfil["pulso"] > 0:
        per = 60.0 / perfil["bpm"]
        # bumbo suave (seno grave com decaimento) e chimbal fino (ruído filtrado), em compasso com o andamento
        kick = (f"aevalsrc='sin(2*PI*(52+40*exp(-30*mod(t,{per:.4f})))*t)*exp(-9*mod(t,{per:.4f}))*{perfil['pulso']:.2f}'"
                f":s=44100:d={d}[kick]")
        hat = (f"aevalsrc='(random(0)*2-1)*exp(-38*mod(t+{per / 2:.4f},{per / 2:.4f}))*{perfil['pulso'] * 0.16:.3f}'"
               f":s=44100:d={d},highpass=f=6500[hat]")
        filtros += [kick, hat, "[pad][kick][hat]amix=inputs=3:normalize=0[mix]"]
        saida = "[mix]"
    filtros.append(f"{saida}aecho=0.7:0.6:380|760:0.25|0.15,aformat=sample_fmts=fltp:channel_layouts=stereo[out]")
    cmd += ["-filter_complex", ";".join(filtros), "-map", "[out]", "-t", d, "-ar", "44100", str(destino)]
    _rodar(cmd)
    return destino


def preparar_trilha(duracao: float, tema: str, pasta_tmp: Path, escolhida: str = "") -> tuple[Path, str]:
    """Devolve (arquivo de áudio, descrição da origem)."""
    pasta_tmp.mkdir(parents=True, exist_ok=True)
    if escolhida and Path(escolhida).is_file():
        return Path(escolhida), f"música: {Path(escolhida).name}"
    musicas = listar_musicas()
    if musicas:
        return musicas[0], f"música: {musicas[0].name}"
    wav = pasta_tmp / "trilha_ambiente.wav"
    sintetizar_trilha(duracao, tema, wav)
    return wav, "trilha ambiente sintética (coloque um .mp3 em assets/music para usar a sua)"


def mixar(video: Path, audio: Path, destino: Path, duracao: float) -> Path:
    """Junta vídeo e áudio sem recodificar o vídeo; áudio com fade e volume normalizado."""
    fade_out = max(0.5, min(1.2, duracao * 0.12))
    af = (f"atrim=0:{duracao:.3f},asetpts=PTS-STARTPTS,afade=t=in:st=0:d=0.6,"
          f"afade=t=out:st={max(0.0, duracao - fade_out):.3f}:d={fade_out:.3f},"
          "loudnorm=I=-16:TP=-1.5:LRA=9")
    cmd = [_ffmpeg(), "-y", "-hide_banner", "-loglevel", "error", "-i", str(video), "-stream_loop", "-1",
           "-i", str(audio), "-map", "0:v:0", "-map", "1:a:0", "-af", af, "-c:v", "copy",
           "-c:a", "aac", "-b:a", "160k", "-ar", "44100", "-t", f"{duracao:.3f}", "-movflags", "+faststart",
           str(destino)]
    _rodar(cmd)
    return destino
