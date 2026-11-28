"""Recomenda estilos musicais por plataforma usando somente dados textuais."""

import json
import requests

from modules.db import secret, setting
from modules.ai_fallback import generate_json
from modules.video_templates import MODEL

PLATFORMS = {
    "Facebook": {
        "library": "Meta Sound Collection",
        "note": "Verifique se a faixa permite uso comercial no Facebook.",
    },
    "Instagram": {
        "library": "Meta Sound Collection",
        "note": "Verifique a disponibilidade da faixa para Reels comerciais.",
    },
    "TikTok": {
        "library": "TikTok Commercial Music Library",
        "note": "Use músicas liberadas para empresas e para a região da campanha.",
    },
    "YouTube": {
        "library": "YouTube Audio Library",
        "note": "Confira a licença e eventual exigência de atribuição de cada faixa.",
    },
    "WhatsApp Status": {
        "library": "Faixa com licença comercial específica para WhatsApp",
        "note": (
            "Confirme que a licença permite uso comercial em Status do WhatsApp. "
            "Não presuma que a licença de outra plataforma seja válida aqui."
        ),
    },
}


def recommend_music(product, duration=20, goal="Venda"):
    """Retorna recomendações musicais textuais, sem enviar fotos ou arquivos à IA."""
    key = secret("GEMINI_API_KEY") or setting("gemini_api_key", "")
    if not key:
        raise RuntimeError(
            "Configure a chave Gemini para recomendar trilhas musicais."
        )

    fields = {
        "nome": product.get("title"),
        "categoria": product.get("category"),
        "descrição": product.get("description"),
        "cor": product.get("color"),
        "preço": product.get("price"),
        "objetivo": goal,
        "duração": f"{duration} segundos",
    }

    context = "\n".join(
        f"{name}: {value}" for name, value in fields.items() if value
    )

    prompt = f"""
Você é diretor musical de campanhas comerciais de moda e varejo no Brasil.
Recomende um perfil musical diferente para cada plataforma.
Não indique músicas comerciais específicas, artistas ou letras.
Não afirme que uma faixa está licenciada. Recomende somente características
musicais e termos de busca para a biblioteca indicada.

DADOS TEXTUAIS DO PRODUTO:
{context}

PLATAFORMAS:
{json.dumps(PLATFORMS, ensure_ascii=False)}

Para cada plataforma retorne:
genre, mood, bpm, instruments, search_terms.
Use português brasileiro, respostas curtas e específicas.
O BPM deve ser uma faixa aproximada, por exemplo "100–115 BPM".

Responda somente JSON neste formato:
{{
  "Facebook": {{"genre":"","mood":"","bpm":"","instruments":"","search_terms":""}},
  "Instagram": {{"genre":"","mood":"","bpm":"","instruments":"","search_terms":""}},
  "TikTok": {{"genre":"","mood":"","bpm":"","instruments":"","search_terms":""}},
  "YouTube": {{"genre":"","mood":"","bpm":"","instruments":"","search_terms":""}},
  "WhatsApp Status": {{"genre":"","mood":"","bpm":"","instruments":"","search_terms":""}}
}}
"""

    result = generate_json(
        prompt, temperature=0.45, timeout=60, model=MODEL
    )

    recommendations = {}

    for platform, source in PLATFORMS.items():
        rec = result.get(platform)
        if not isinstance(rec, dict):
            raise RuntimeError(
                f"A IA não retornou uma recomendação para {platform}."
            )

        required = ("genre", "mood", "bpm", "instruments", "search_terms")
        if any(not str(rec.get(field) or "").strip() for field in required):
            raise RuntimeError(
                f"A recomendação musical para {platform} está incompleta."
            )

        recommendations[platform] = {
            field: str(rec[field]).strip()
            for field in required
        }
        recommendations[platform]["library"] = source["library"]
        recommendations[platform]["license_note"] = source["note"]

    return recommendations
