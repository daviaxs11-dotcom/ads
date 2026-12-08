"""Acervo de fundos: gera com o FLUX só até juntar alguns por tipo de cenário; depois sorteia um pronto."""
import json
import os
import random
from pathlib import Path

TAMANHO = max(1, int(os.getenv("FASHION_FLUX_ACERVO", "3")))


def _ler(indice: Path) -> dict:
    try:
        return json.loads(indice.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def sortear_pronto(indice: Path, chave: str) -> str | None:
    """Um fundo já gerado, ou None enquanto o acervo desse tipo não estiver completo."""
    prontos = [p for p in _ler(indice).get(chave, []) if Path(p).is_file()]
    return random.choice(prontos) if len(prontos) >= TAMANHO else None


def guardar(indice: Path, chave: str, caminho: str) -> None:
    dados = _ler(indice)
    dados[chave] = [p for p in dados.get(chave, []) if Path(p).is_file()] + [str(caminho)]
    indice.write_text(json.dumps(dados), encoding="utf-8")
