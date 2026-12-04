"""Biblioteca musical local e seleção automática por perfil do anúncio."""

import re
import unicodedata
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
MUSIC_DIR = BASE / "data" / "Music"

PROFILES = {
    "believe": {
        "tags": "tropical house uplifting positivo energetic energia alegre animado",
    },
    "fresh time": {
        "tags": "tropical house happy feliz upbeat animado alegre promoção energia",
    },
    "sunrise": {
        "tags": "chill guitar tropical house relax suave leve tranquilo solar",
    },
    "relax": {
        "tags": "chill tropical house relax suave calmo tranquilo leve",
    },
    "enliven": {
        "tags": "uplifting chill electronic dance moderno sofisticado elegante",
    },
    "shine": {
        "tags": "chill electronic dance elegante sofisticado moderno brilho leve",
    },
    "cat walk": {
        "tags": "happy upbeat electronic dance fashion moda desfile runway elegante dinamico",
    },
}

SYNONYMS = {
    "elegante": "elegante sofisticado fashion desfile",
    "sofisticado": "sofisticado elegante chill",
    "luxuoso": "sofisticado elegante",
    "moderno": "moderno electronic dance",
    "dinamico": "upbeat energetic animado",
    "animado": "happy upbeat energetic",
    "energia": "energetic upbeat uplifting",
    "promocao": "upbeat happy energetic",
    "oferta": "upbeat happy energetic",
    "relaxante": "chill relax suave",
    "tranquilo": "chill relax suave",
    "suave": "chill relax leve",
    "verao": "tropical sunny happy",
    "alegre": "happy upbeat positive",
    "jovem": "upbeat electronic dance",
    "desfile": "fashion runway cat walk",
}


def _normalize(value):
    value = unicodedata.normalize("NFKD", str(value or ""))
    value = "".join(c for c in value if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()


def available_tracks():
    """Localiza arquivos de áudio sem depender de maiúsculas/minúsculas."""
    folders = [MUSIC_DIR, BASE / "data" / "music"]
    found = {}
    for folder in folders:
        if folder.is_dir():
            for path in folder.iterdir():
                if path.is_file() and path.suffix.lower() in {
                    ".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"
                }:
                    found[str(path.resolve())] = path.resolve()
    return sorted(found.values(), key=lambda item: item.name.lower())


def select_music(recommendations, channels):
    """Seleciona a faixa local com maior compatibilidade textual com a IA."""
    tracks = available_tracks()
    if not tracks:
        raise RuntimeError(
            "Nenhuma música encontrada. Coloque os arquivos em data/Music."
        )

    texts = []
    if isinstance(recommendations, dict):
        selected = [recommendations.get(channel) for channel in channels or []]
        if not any(isinstance(item, dict) for item in selected):
            selected = list(recommendations.values())

        for rec in selected:
            if isinstance(rec, dict):
                texts.extend(str(rec.get(key, "")) for key in (
                    "genre", "mood", "bpm", "instruments", "search_terms"
                ))

    description = _normalize(" ".join(texts))
    expanded = description + " " + " ".join(
        value for key, value in SYNONYMS.items()
        if key in description.split()
    )
    words = set(expanded.split())

    ranked = []
    for path in tracks:
        normalized_name = _normalize(path.stem)
        profile = next(
            (value for key, value in PROFILES.items()
             if key in normalized_name),
            {"tags": ""},
        )
        tags = set(_normalize(profile["tags"]).split())
        score = len(words & tags)

        # Preferências adicionais para melhorar a escolha em empates.
        if "cat walk" in normalized_name and any(
            word in words for word in ("fashion", "moda", "desfile", "runway")
        ):
            score += 3
        if "sunrise" in normalized_name and any(
            word in words for word in ("guitar", "violao", "instrumental")
        ):
            score += 2

        ranked.append((score, path))

    ranked.sort(key=lambda item: (-item[0], item[1].name.lower()))
    best_score, best_path = ranked[0]

    # Em caso de recomendação sem correspondência, usa uma faixa animada
    # como padrão, sem impedir a geração do vídeo.
    if best_score == 0:
        default = next(
            (path for _, path in ranked if "cat walk" in _normalize(path.stem)),
            None,
        )
        if default:
            best_path = default

    return {
        "path": str(best_path),
        "name": best_path.stem.split("｜")[0].strip(),
        "score": best_score,
    }
