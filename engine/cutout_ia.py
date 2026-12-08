"""Máscara do produto com IA local (rembg), para fundos complexos e branco preso em vãos.

Opcional: sem o rembg instalado, com FASHION_RECORTE_IA=0 ou em caso de erro, devolve None e o recorte
tradicional continua valendo. O modelo é baixado para ~/.u2net no primeiro uso.
"""
from __future__ import annotations

import hashlib
import logging
import os

import numpy as np
from PIL import Image

MODELO = os.getenv("FASHION_RECORTE_MODELO", "isnet-general-use")
logger = logging.getLogger(__name__)
_sessao = None
_cache: dict[str, Image.Image] = {}


def _nova_sessao(new_session):
    """Sessão do rembg limitada a poucos núcleos (por padrão ele usa todos e trava a máquina)."""
    try:
        from config import RECORTE_THREADS as n
    except ImportError:
        n = 3
    os.environ.setdefault("OMP_NUM_THREADS", str(n))
    try:
        import onnxruntime as ort
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = n
        opts.inter_op_num_threads = 1
        return new_session(MODELO, sess_opts=opts)
    except TypeError:                       # versão do rembg sem sess_opts: vale o OMP_NUM_THREADS
        return new_session(MODELO)


def mascara(img: Image.Image) -> Image.Image | None:
    """Máscara 'L' do tamanho da imagem (255 = produto) ou None se a IA não estiver disponível."""
    global _sessao
    if os.getenv("FASHION_RECORTE_IA", "1") == "0":
        return None
    rgb = img.convert("RGB")
    chave = hashlib.sha1(rgb.tobytes() + str(rgb.size).encode()).hexdigest()
    if chave in _cache:
        return _cache[chave]
    try:
        from rembg import new_session, remove
        if _sessao is None:
            _sessao = _nova_sessao(new_session)
        saida = remove(rgb, session=_sessao, only_mask=True).convert("L")
    except (Exception, SystemExit) as e:       # rembg encerra o processo se faltar o onnxruntime
        logger.warning("Recorte com IA indisponível: %s", e)
        return None
    if len(_cache) >= 16:
        _cache.pop(next(iter(_cache)))
    _cache[chave] = saida
    return saida


def mascara_confiavel(m: Image.Image) -> bool:
    """Rejeita máscara quase vazia, quase cheia, indecisa ou de objeto cortado pela borda da foto."""
    a = np.asarray(m, dtype=np.uint8)
    solido = a > 128
    area = solido.mean()
    if not 0.04 <= area <= 0.85:
        return False
    visivel = a > 24
    if ((a > 24) & (a < 230)).sum() > 0.30 * visivel.sum():
        return False
    # topo e laterais: pernas, bustos e cenas cortadas ficariam "decepados" sobre o cenário novo
    return max(solido[0].mean(), solido[:, 0].mean(), solido[:, -1].mean()) <= 0.08
