"""Biblioteca de layouts publicitários e seleção textual por Gemini."""
import json
import requests

from modules.db import secret, setting
from modules.ai_fallback import generate_json

MODEL = "gemini-3.5-flash"

TEMPLATES = {
    "editorial": {
        "name": "Editorial elegante",
        "description": "Visual sofisticado, fundo claro e tipografia elegante.",
        "tags": ["moda", "elegante", "sofisticado", "premium"],
    },
    "flash": {
        "name": "Oferta relâmpago",
        "description": "Contraste forte, preço destacado e chamada comercial.",
        "tags": ["oferta", "promoção", "desconto", "venda"],
    },
    "minimal": {
        "name": "Minimalista",
        "description": "Design limpo, poucos elementos e destaque ao produto.",
        "tags": ["minimalista", "moderno", "clean"],
    },
    "collage": {
        "name": "Colagem dinâmica",
        "description": "Estética jovem, cores marcantes e composição dinâmica.",
        "tags": ["jovem", "criativo", "dinâmico", "tiktok"],
    },
    "launch": {
        "name": "Nova coleção",
        "description": "Visual de lançamento, elegante e contemporâneo.",
        "tags": ["lançamento", "coleção", "novidade", "fashion"],
    },
}


# Modelos externos adaptados para anúncios verticais KedaStore.
# Os componentes originais e seus créditos MIT permanecem em resources/.
TEMPLATES.update({
    "remotion_editorial": {
        "name": "Editorial sofisticado",
        "description": "Moda elegante, composição editorial e tons neutros.",
        "tags": ["moda", "elegante", "premium", "editorial", "sofisticado"],
    },
    "remotion_flash": {
        "name": "Oferta relâmpago animada",
        "description": "Alto contraste, destaque de preço e chamada promocional.",
        "tags": ["oferta", "promoção", "desconto", "venda", "urgência"],
    },
    "remotion_minimal": {
        "name": "Minimalista contemporâneo",
        "description": "Design limpo, sofisticado e foco no produto.",
        "tags": ["minimalista", "clean", "moderno", "elegante"],
    },
    "remotion_collage": {
        "name": "Fashion collage",
        "description": "Composição jovem, recortes visuais e cores marcantes.",
        "tags": ["jovem", "criativo", "colagem", "dinâmico", "tiktok"],
    },
    "remotion_launch": {
        "name": "Lançamento de coleção",
        "description": "Visual de coleção nova, com destaque editorial.",
        "tags": ["lançamento", "coleção", "novidade", "fashion"],
    },
    "remotion_luxury": {
        "name": "Luxo e exclusividade",
        "description": "Fundo escuro, detalhes dourados e aparência premium.",
        "tags": ["luxo", "premium", "exclusivo", "sofisticado"],
    },
    "remotion_bokeh": {
        "name": "Fashion bokeh",
        "description": "Fundo com luzes suaves e atmosfera de campanha.",
        "tags": ["fashion", "criativo", "campanha", "moderno"],
    },
    "remotion_glass": {
        "name": "Glass fashion",
        "description": "Painéis translúcidos, brilho e estética tecnológica.",
        "tags": ["moderno", "tecnológico", "elegante", "glass"],
    },
    "remotion_street": {
        "name": "Streetwear urbano",
        "description": "Visual urbano, cores fortes e estilo jovem.",
        "tags": ["streetwear", "urbano", "jovem", "casual"],
    },
    "remotion_catalog": {
        "name": "Catálogo de produtos",
        "description": "Composição clara para apresentar produto e preço.",
        "tags": ["catálogo", "produto", "vitrine", "comercial"],
    },
    "remotion_sunset": {
        "name": "Sunset fashion",
        "description": "Paleta quente e atmosfera de campanha de moda.",
        "tags": ["fashion", "coleção", "feminino", "criativo"],
    },
    "remotion_mono": {
        "name": "Monocromático",
        "description": "Preto, branco e contraste para uma apresentação atemporal.",
        "tags": ["monocromático", "minimalista", "moderno", "atemporal"],
    },
})

def list_templates():
    return TEMPLATES


def recommend_template(product, goal="Venda", style="Automático"):
    """Escolhe um template usando exclusivamente informações textuais."""
    key = secret("GEMINI_API_KEY") or setting("gemini_api_key", "")
    if not key:
        raise RuntimeError(
            "Configure a chave Gemini em Configurações para usar a seleção por IA."
        )

    fields = {
        "produto": product.get("title"),
        "categoria": product.get("category"),
        "descrição": product.get("description"),
        "cor": product.get("color"),
        "preço": product.get("price"),
        "objetivo": goal,
        "estilo solicitado": style,
    }

    # Não incluir imagens, caminhos, arquivos ou dados binários.
    context = "\n".join(
        f"{name}: {value}"
        for name, value in fields.items()
        if value
    )

    catalog = {
        key: {
            "nome": value["name"],
            "descrição": value["description"],
            "estilos": value["tags"],
        }
        for key, value in TEMPLATES.items()
    }

    prompt = f"""
Escolha o melhor layout para um anúncio comercial de moda.
Considere a categoria, o produto, o objetivo e o estilo.
Escolha somente um dos IDs disponíveis.

DADOS TEXTUAIS:
{context}

BIBLIOTECA:
{json.dumps(catalog, ensure_ascii=False)}

Responda somente JSON:
{{"template_id":"ID","reason":"justificativa curta em português"}}
"""

    result = generate_json(
        prompt, temperature=0.2, timeout=60, model=MODEL
    )

    template_id = result.get("template_id")
    if template_id not in TEMPLATES:
        raise RuntimeError("A IA retornou um template inexistente.")

    return {
        "template_id": template_id,
        "reason": str(result.get("reason") or ""),
    }
