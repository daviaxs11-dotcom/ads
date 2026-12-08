"""Áudio em alta para o anúncio: a IA escolhe a faixa, o yt-dlp baixa só 20 s e o vídeo recebe o trecho.

Só entram faixas que o YouTube marca com licença Creative Commons (reutilização permitida). Música comercial
comum não é baixada: o uso dela em anúncio pago exige licença, e Meta e TikTok silenciam ou derrubam o vídeo.
"Em alta" aqui = a faixa mais vista entre as liberadas que combinam com o produto.

Fluxo:
  1. termos de busca  -> recomendador de música (IA) ou, se falhar, termos padrão
  2. busca no YouTube -> só resultados com o filtro de Creative Commons
  3. confere a licença -> descarta o que não for CC; ordena por visualizações
  4. a IA escolhe entre as 5 mais vistas (título x produto); sem IA, vale a mais vista
  5. baixa o trecho (padrão 20 s, a partir de ~25% da faixa) em MP3 e guarda em data/Music/viral/
  6. grava o crédito (CC BY exige atribuição) para a legenda

Qualquer falha levanta ViralAudioError; o chamador segue com a música local.
"""
from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path

from config import MUSIC_DIR

logger = logging.getLogger(__name__)

PASTA = Path(MUSIC_DIR) / "viral"
FILTRO_CC = "&sp=EgIwAQ%253D%253D"          # filtro "Creative Commons" da busca do YouTube
TERMOS_PADRAO = ("upbeat background music no copyright", "chill tropical house no copyright", "energetic pop instrumental")
DURACAO_MIN_S, DURACAO_MAX_S = 60, 600


class ViralAudioError(RuntimeError):
    pass


def licenca_liberada(info: dict) -> bool:
    """True só para licença Creative Commons declarada pelo YouTube (campo `license` do yt-dlp)."""
    return "creative commons" in str(info.get("license") or "").lower()


def ordenar_por_alcance(candidatos: list[dict]) -> list[dict]:
    """Descarta o que não é liberado ou tem duração fora do esperado e põe as mais vistas primeiro."""
    uteis = []
    for c in candidatos:
        dur = c.get("duration") or 0
        if licenca_liberada(c) and DURACAO_MIN_S <= dur <= DURACAO_MAX_S:
            uteis.append(c)
    return sorted(uteis, key=lambda c: -(c.get("view_count") or 0))


def inicio_do_trecho(duracao_faixa: float, trecho: int = 20) -> int:
    """Começa ~25% adentro (pula a introdução, onde costuma estar o refrão/beat) sem passar do fim."""
    return int(max(0, min(duracao_faixa * 0.25, duracao_faixa - trecho - 1)))


def credito(info: dict) -> str:
    autor = info.get("uploader") or info.get("channel") or "autor desconhecido"
    return f"Música: {info.get('title', '')} — {autor} (Creative Commons BY). {info.get('webpage_url', '')}".strip()


def _termos(produto: dict, duracao: int) -> list[str]:
    """Termos de busca da IA (recomendador de música); cai nos padrões se a IA não responder."""
    try:
        from modules.music_recommender import recommend_music
        rec = recommend_music(produto, duracao)
        termos = []
        for plataforma in ("TikTok", "Instagram", "Facebook"):
            t = str(rec.get(plataforma, {}).get("search_terms", "")).strip()
            if t and t not in termos:
                termos.append(t)
        if termos:
            return termos[:3]
    except Exception as e:                          # IA fora do ar, chave ausente etc.
        logger.warning("Termos de música pela IA indisponíveis: %s", e)
    return list(TERMOS_PADRAO)


def _buscar(ydl, termo: str, limite: int = 8) -> list[dict]:
    """Busca com o filtro de CC e devolve o info completo (com licença) de cada resultado."""
    consulta = "https://www.youtube.com/results?search_query=" + re.sub(r"\s+", "+", termo.strip()) + FILTRO_CC
    try:
        lista = ydl.extract_info(consulta, download=False, process=False)
    except Exception:
        lista = ydl.extract_info(f"ytsearch{limite}:{termo} creative commons", download=False, process=False)
    saida = []
    for i, e in enumerate(lista.get("entries") or []):
        if i >= limite:
            break
        url = e.get("url") or e.get("webpage_url")
        if not url:
            continue
        try:
            saida.append(ydl.extract_info(url, download=False))
        except Exception as erro:
            logger.info("Pulei %s: %s", url, str(erro)[:100])
    return saida


def _ia_escolhe(produto: dict, top: list[dict]) -> dict:
    """Entre as mais vistas, a IA escolhe a que combina melhor com o produto. Sem IA: a mais vista."""
    if len(top) == 1:
        return top[0]
    try:
        from modules.ai_fallback import generate_json
        opcoes = [{"n": i, "titulo": c.get("title"), "visualizacoes": c.get("view_count")} for i, c in enumerate(top)]
        prompt = (
            "Você escolhe a trilha de um anúncio em vídeo vertical de 20 s para redes sociais no Brasil.\n"
            f"Produto: {produto.get('title') or produto.get('name')} — {str(produto.get('description') or '')[:200]}\n"
            f"Opções (todas com licença liberada): {json.dumps(opcoes, ensure_ascii=False)}\n"
            'Responda só JSON: {"n": <número da melhor opção>}'
        )
        n = int(generate_json(prompt, temperature=0.2, timeout=45)["n"])
        return top[n]
    except Exception as e:
        logger.info("IA não escolheu a faixa (%s); usando a mais vista.", e)
        return top[0]


def escolher_e_baixar(produto: dict, duracao: int = 20, destino: Path | None = None) -> dict:
    """Devolve {path, titulo, autor, url, licenca, credito}. Levanta ViralAudioError se não achar faixa liberada."""
    try:
        import yt_dlp
        from yt_dlp.utils import download_range_func
    except ImportError as e:
        raise ViralAudioError("yt-dlp não está instalado (pip install -U yt-dlp).") from e

    destino = Path(destino or PASTA)
    destino.mkdir(parents=True, exist_ok=True)
    base = {"quiet": True, "no_warnings": True, "skip_download": True, "noplaylist": True,
            "extract_flat": False, "socket_timeout": 20}
    achadas: dict[str, dict] = {}
    with yt_dlp.YoutubeDL({**base, "extract_flat": "in_playlist"}) as ydl:
        for termo in _termos(produto, duracao):
            try:
                for info in _buscar(ydl, termo):
                    achadas.setdefault(info["id"], info)
            except Exception as e:
                logger.warning("Busca '%s' falhou: %s", termo, e)
    ranking = ordenar_por_alcance(list(achadas.values()))
    if not ranking:
        raise ViralAudioError("Nenhuma faixa com licença Creative Commons encontrada para esse produto.")
    escolhida = _ia_escolhe(produto, ranking[:5])

    arquivo = destino / f"{escolhida['id']}_{duracao}s.mp3"
    if not arquivo.is_file():
        ini = inicio_do_trecho(escolhida["duration"], duracao)
        opcoes = {**base, "skip_download": False, "format": "bestaudio/best",
                  "outtmpl": str(destino / f"{escolhida['id']}_{duracao}s.%(ext)s"),
                  "download_ranges": download_range_func(None, [(ini, ini + duracao)]),
                  "force_keyframes_at_cuts": True,
                  "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}]}
        try:
            with yt_dlp.YoutubeDL(opcoes) as ydl:
                ydl.download([escolhida["webpage_url"]])
        except Exception as e:
            raise ViralAudioError(f"Não consegui baixar o trecho: {str(e)[:200]}") from e
    if not arquivo.is_file():
        raise ViralAudioError("O download terminou, mas o MP3 não foi criado.")

    texto = credito(escolhida)
    arquivo.with_suffix(".creditos.txt").write_text(texto + "\n", encoding="utf-8")
    return {"path": str(arquivo), "titulo": escolhida.get("title", ""), "autor": escolhida.get("uploader", ""),
            "url": escolhida.get("webpage_url", ""), "licenca": escolhida.get("license", ""), "credito": texto}


def habilitado() -> bool:
    return os.getenv("FASHION_AUDIO_VIRAL", "0") == "1"
