"""Anúncio pronto em um clique: fotos + dados do produto entram, MP4 final com áudio, capa e legenda saem.

Etapas (cada uma com plano B, para o processo nunca parar no meio):
  1. fotos      valida, remove duplicadas e recorta o fundo (e o reflexo de estúdio) da foto
  2. roteiro    Qwen escreve; o que vier ruim é trocado por texto local. Sem Ollama, roteiro local
  3. cenário    FLUX (opcional); se não estiver instalado ou falhar, usa o cenário animado por código
  4. plano      checagem de texto/preço/botão ANTES de gastar tempo renderizando; corrige sozinho
  5. render     quadros em paralelo -> FFmpeg
  6. áudio      música sua (assets/music) ou trilha ambiente sintética, normalizada
  7. QA         confere arquivo, resolução, duração, áudio, quadros pretos/congelados; 1 nova tentativa
  8. entrega    pasta com anuncio.mp4, capa.jpg, legenda.txt, roteiro.json e relatorio.json
"""
from __future__ import annotations

import json
import os
import logging
import random
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from config import OUTPUT_DIR
from engine import audio, qa, roteiro
from engine.animated_renderer import FORMATS, AnimatedAd, plan
from engine.assets import resolver_fotos, slug
from engine.cutout import cor_dominante, preparar_produto

Progresso = Callable[[float, str], None]


@dataclass
class Resultado:
    pasta: Path
    video: Path
    capa: Path | None
    legenda: Path
    roteiro: dict
    origem_roteiro: str
    avisos: list[str] = field(default_factory=list)
    relatorio: dict = field(default_factory=dict)
    aprovado: bool = False
    segundos: float = 0.0


def _nada(_p: float, _m: str) -> None:
    pass


def _faixa(progresso: Progresso, ini: float, fim: float) -> Callable[[int, int], None]:
    """Converte o (feito, total) do renderizador em uma faixa [ini, fim] do progresso geral."""
    def cb(feito: int, total: int) -> None:
        progresso(ini + (fim - ini) * feito / max(1, total), f"Renderizando quadros {feito}/{total}")
    return cb


def _fundos_flux(tema: str, cores: dict, formato: str, n_cenas: int, cor_prod, progresso: Progresso,
                 avisos: list[str], cenas_apoio: tuple[str, ...] = ()) -> list[str] | None:
    """Gera o cenário com FLUX. Qualquer problema vira aviso e o chamador segue com o cenário por código."""
    try:
        from ai import acervo, flux_client as fx
        from ai.cenario_produto import prompt_apoio
        from ai.background_prompt import montar_prompt, sortear_cenario
        cli, mods = fx.achar_cli(), fx.achar_modelos()
        cfg = fx.FluxConfig(cli=cli, diffusion=mods["diffusion"], vae=mods["vae"], clip_l=mods["clip_l"],
                            t5xxl=mods["t5xxl"])
        problemas = fx.verificar(cfg)
        if problemas:
            avisos.append("FLUX não configurado (" + " ".join(problemas) + ") — usei o cenário animado padrão.")
            return None
        w, h = fx.TAMANHOS.get(formato, fx.TAMANHOS["Vertical 9:16 (Reels/Shorts)"])["final"]
        cena_apoio = random.choice(cenas_apoio) if cenas_apoio else ""
        indice = fx.BACKGROUNDS_DIR / "acervo.json"
        chave = f"{w}x{h}|{cena_apoio or tema}"
        caminho = acervo.sortear_pronto(indice, chave)
        if caminho is None:
            if cena_apoio:
                prompt = prompt_apoio(cena_apoio, formato_largo=w > h)
            else:
                cenario = sortear_cenario(tema, fx.BACKGROUNDS_DIR / "historico_cenarios.json")
                prompt = montar_prompt(tema, cores, formato_largo=w > h, cor_produto=cor_prod, cenario=cenario)

            def log(linha: str, passo, total) -> None:
                if passo and total:
                    progresso(0.30 + 0.20 * passo / total, f"FLUX gerando cenário {passo}/{total}")

            caminho, segundos = fx.gerar_fundo(cfg, prompt, w, h, steps=4, seed=random.randrange(1, 2**31),
                                               escala=float(os.getenv("FASHION_FLUX_ESCALA", "0.5")), progress=log)
            logging.getLogger(__name__).warning("FLUX levou %.0f s", segundos)
            acervo.guardar(indice, chave, caminho)
        caminho = Path(caminho)
        extras = [] if cenas_apoio else fx.derivar_variacoes(caminho, max(0, n_cenas - 1))  # recorte moveria a mesa
        return [str(caminho)] + [str(e) for e in extras]
    except Exception as e:
        avisos.append(f"Cenário FLUX falhou ({str(e).splitlines()[0][:140]}) — usei o cenário animado padrão.")
        return None


def _capa(video: Path, destino: Path, instante: float) -> Path | None:
    exe = shutil.which("ffmpeg")
    if not exe:
        return None
    r = subprocess.run([exe, "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{instante:.2f}", "-i", str(video),
                        "-frames:v", "1", "-q:v", "2", str(destino)], capture_output=True)
    return destino if r.returncode == 0 and destino.is_file() else None


def gerar_anuncio_pronto(fotos: list[str], produto: dict, duracao: int = 10,
                         formato: str = "Vertical 9:16 (Reels/Shorts)", tema: str = "auto",
                         usar_ia_roteiro: bool = True, usar_flux: bool = False, com_audio: bool = True,
                         musica: str = "", cta: str = "", fps: int = 30, progresso: Progresso = _nada,
                         pasta_saida: Path | None = None) -> Resultado:
    """`produto` = dict(name, description, price). Levanta ValueError só para erro do usuário (sem foto etc.)."""
    t0 = time.time()
    avisos: list[str] = []
    if formato not in FORMATS:
        formato = "Vertical 9:16 (Reels/Shorts)"
    nome = " ".join(str(produto.get("name", "")).split())
    if not nome:
        raise ValueError("Informe o nome do produto.")
    produto = dict(name=nome, description=str(produto.get("description", "")), price=str(produto.get("price", "") or ""))

    # 1. fotos ------------------------------------------------------------------------------------
    progresso(0.02, "Conferindo as fotos...")
    fotos_ok, av = resolver_fotos(fotos)
    avisos += av
    if not fotos_ok:
        raise ValueError("Nenhuma foto utilizável. Envie ao menos uma imagem PNG, JPG ou WEBP do produto.")
    try:
        rgba0, modo0 = preparar_produto(fotos_ok[0])
        cor_prod = cor_dominante(rgba0)
        if modo0 == "foto":
            avisos.append("A foto não tem fundo branco; usei a foto inteira com cantos arredondados. "
                          "Para um resultado melhor, use uma foto com fundo branco ou transparente.")
    except Exception as e:
        raise ValueError(f"Não consegui preparar a foto do produto: {e}") from e

    # 2. roteiro ----------------------------------------------------------------------------------
    progresso(0.08, "Escrevendo o roteiro...")
    campanha, origem, av = roteiro.gerar_roteiro(produto, duracao, formato, usar_ia_roteiro,
                                                 log=lambda m: progresso(0.10, m))
    avisos += av
    if cta.strip():
        campanha["call_to_action"] = cta.strip()

    # 3. cenário ----------------------------------------------------------------------------------
    p = plan(campanha, produto, tema)
    fundos = None
    if usar_flux:
        progresso(0.30, "Gerando o cenário com FLUX (pode demorar vários minutos em CPU)...")
        fundos = _fundos_flux(p["tema"], p["cores"], formato, len(campanha["scenes"]), cor_prod, progresso, avisos)

    # 4. plano + autocorreção -----------------------------------------------------------------------
    progresso(0.52, "Montando a cena e conferindo textos...")
    ad = AnimatedAd(fotos_ok, campanha, produto, formato, fps=fps, theme=tema, backgrounds=fundos)
    avisos += [a for a in ad.avisos if a not in avisos]
    rel_plano = qa.checar_plano(ad)
    if not rel_plano.aprovado:
        # corrige o que dá para corrigir sozinho: textos mais curtos nas cenas
        for c in campanha["scenes"]:
            c["on_screen_text"] = roteiro._corta(c["on_screen_text"], 34)
        avisos.append("Alguns textos estouravam o espaço; encurtei automaticamente.")
        ad = AnimatedAd(fotos_ok, campanha, produto, formato, fps=fps, theme=tema, backgrounds=fundos)
        rel_plano = qa.checar_plano(ad)

    # 5-7. render + áudio + QA (até 2 tentativas) ---------------------------------------------------
    pasta = pasta_saida or (OUTPUT_DIR / "pronto" / f"{slug(nome)}_{time.strftime('%Y%m%d_%H%M%S')}")
    pasta.mkdir(parents=True, exist_ok=True)
    final = pasta / "anuncio.mp4"
    rel_video = qa.Relatorio()
    origem_audio = ""
    for tentativa in (1, 2):
        with tempfile.TemporaryDirectory(prefix="anuncio_") as tmp:
            tmp = Path(tmp)
            mudo = tmp / "mudo.mp4"
            ad.render(mudo, _faixa(progresso, 0.55, 0.88), workers=0 if tentativa == 1 else 1)
            if com_audio:
                progresso(0.90, "Criando a trilha sonora...")
                try:
                    faixa, origem_audio = audio.preparar_trilha(ad.total_s, p["tema"], tmp, musica)
                    audio.mixar(mudo, faixa, final, ad.total_s)
                except audio.AudioError as e:
                    avisos.append(f"Áudio falhou ({e}); o anúncio saiu sem som.")
                    com_audio = False
                    shutil.copy(mudo, final)
            else:
                shutil.copy(mudo, final)
        progresso(0.95, "Conferindo o vídeo final...")
        rel_video = qa.checar_video(final, ad.W, ad.H, ad.total_s, com_audio)
        if rel_video.aprovado:
            break
        avisos.append(f"Verificação reprovou na tentativa {tentativa}: " +
                      "; ".join(f"{i.nome} ({i.detalhe})" for i in rel_video.falhas if i.grave))

    # 8. entrega ----------------------------------------------------------------------------------
    capa = _capa(final, pasta / "capa.jpg", min(ad.total_s - 0.5, ad.cenas[0]["ini"] + 1.4))
    legenda = pasta / "legenda.txt"
    tags = " ".join(campanha.get("hashtags") or [])
    legenda.write_text((campanha.get("social_caption", "") + ("\n\n" + tags if tags else "")).strip() + "\n",
                       encoding="utf-8")
    (pasta / "roteiro.json").write_text(json.dumps(campanha, ensure_ascii=False, indent=2), encoding="utf-8")
    itens = rel_plano.como_dict()["itens"] + rel_video.como_dict()["itens"]
    aprovado = rel_plano.aprovado and rel_video.aprovado
    relatorio = dict(aprovado=aprovado, tema=p["tema"], origem_roteiro=origem, cenario="FLUX" if fundos else "animado",
                     audio=origem_audio if com_audio else "sem áudio", avisos=avisos, itens=itens,
                     fotos_por_cena=list(ad.mapa_fotos), segundos=round(time.time() - t0, 1))
    (pasta / "relatorio.json").write_text(json.dumps(relatorio, ensure_ascii=False, indent=2), encoding="utf-8")
    progresso(1.0, "Anúncio pronto!")
    return Resultado(pasta=pasta, video=final, capa=capa, legenda=legenda, roteiro=campanha,
                     origem_roteiro=origem, avisos=avisos, relatorio=relatorio, aprovado=aprovado,
                     segundos=time.time() - t0)
