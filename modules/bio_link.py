"""Destaque "Link na Bio" nas legendas de todos os anúncios.

O bloco entra no TOPO da legenda (a parte que aparece antes do "mais..." no Instagram) e é
aplicado na hora do envio, então vale para anúncios novos, já aprovados e agendados, e para
os 10 destinos (Meta 1-5 → Facebook/Instagram e YouTube 1-5) de uma vez só.

Configurações (tabela settings, editáveis em Configurações > Link na Bio):
  bio_link_enabled   "1" (padrão) liga, "0" desliga
  bio_link_text      texto do destaque (padrão abaixo)
  bio_link_channels  canais que recebem o destaque, separados por vírgula
"""
from __future__ import annotations

import re

from modules.db import setting

DEFAULT_TEXT = "🔗 LINK NA BIO 🔗\n👆 Toque no link da bio e garanta a sua oferta!"
DEFAULT_CHANNELS = ("Instagram", "Facebook", "Página do Facebook", "YouTube")
MARKER = "link na bio"  # usado para não duplicar o destaque
LIMITS = {"Instagram": 2200, "YouTube": 5000}


def enabled() -> bool:
    return str(setting("bio_link_enabled", "1")).strip() != "0"


def block_text() -> str:
    text = (setting("bio_link_text", "") or "").strip()
    return text or DEFAULT_TEXT


def channels() -> tuple:
    raw = (setting("bio_link_channels", "") or "").strip()
    if not raw:
        return DEFAULT_CHANNELS
    return tuple(x.strip() for x in raw.split(",") if x.strip())


def _has_highlight(caption: str) -> bool:
    head = re.sub(r"\s+", " ", (caption or "")[:300]).lower()
    return MARKER in head


def apply(caption, channel) -> str:
    """Devolve a legenda com o destaque "Link na Bio" no topo (sem duplicar).

    Canais fora da lista (ex.: grupos de WhatsApp) e o recurso desligado não alteram o texto.
    No Instagram o texto final respeita o limite de 2200 caracteres, cortando o fim da legenda
    e nunca o destaque.
    """
    caption = (caption or "").strip()
    if not enabled() or channel not in channels():
        return caption
    if not _has_highlight(caption):
        block = block_text()
        caption = f"{block}\n\n{caption}" if caption else block
    limit = LIMITS.get(channel)
    if limit and len(caption) > limit:
        caption = caption[: limit - 1].rstrip() + "…"
    return caption
