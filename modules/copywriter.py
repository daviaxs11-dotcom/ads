"""Geração de anúncios com fallback para a descrição original do produto."""
import base64
import json
import re
import mimetypes
import logging
from pathlib import Path

import requests

from modules.db import secret, setting
from modules.images import split_images

MODEL = 'gemini-3.5-flash'
logger = logging.getLogger(__name__)
PLATFORMS = ('Facebook', 'Instagram', 'TikTok', 'stores', 'YouTube')


def _api_key():
    return secret('GEMINI_API_KEY') or setting('gemini_api_key', '')


def _product_context(product):
    fields = {
        'Nome': product.get('title'),
        'Descrição completa do anúncio no Mercado Livre (principal base do texto)': product.get('description'),
        'Preço': product.get('price'),
        'Categoria': product.get('category'),
        'Cor': product.get('color'),
        'Tamanhos, modelos ou variações disponíveis': product.get('sizes'),
        'Link do produto': product.get('ml_url'),
    }
    return '\n'.join(f'{k}: {v}' for k, v in fields.items() if v)


def _fallback_platform_captions(product, include_price=True, hashtags=True):
    """Cria anúncios usando os dados cadastrados, preservando integralmente a descrição do ML."""
    title = (product.get('title') or 'Confira este produto').strip()
    description = (product.get('description') or '').strip()
    if not description:
        description = 'Confira os detalhes do produto e entre em contato para mais informações.'

    details = []
    if product.get('color'):
        details.append('Cor: ' + str(product['color']).strip())
    if product.get('sizes'):
        details.append('Variações: ' + str(product['sizes']).strip())
    if include_price and product.get('price'):
        details.append('Preço: ' + str(product['price']).strip())
    if product.get('ml_url'):
        details.append('Veja o anúncio original: ' + str(product['ml_url']).strip())

    tags = []
    if hashtags:
        category = (product.get('category') or '').strip()
        if category and category.lower() != 'outros':
            safe = ''.join(w.capitalize() for w in re.findall(r'\w+', category))
            if safe:
                tags.append('#' + safe)
        tags.extend(['#Oferta', '#Achadinhos'])

    extra_parts = []
    if details:
        extra_parts.append('\n'.join(details))
    if tags:
        extra_parts.append(' '.join(tags))
    extra = '\n\n'.join(extra_parts)

    intros = {
        'Facebook': f'🛍️ {title}\n\n',
        'Instagram': f'✨ {title}\n\n',
        'TikTok': f'🔥 {title}\n\n',
        'stores': f'🛒 {title}\n\n',
        'YouTube': f'{title}\n\n',
    }
    calls = {
        'Facebook': 'Gostou? Acesse o link e confira os detalhes.',
        'Instagram': 'Confira os detalhes e aproveite!',
        'TikTok': 'Confira o produto pelo link!',
        'stores': 'Responda esta mensagem para saber mais.',
        'YouTube': f'Confira o produto e seus detalhes: {title}.',
    }
    captions = {}
    for channel in PLATFORMS:
        sections = [intros[channel] + description, calls[channel]]
        if extra:
            sections.append(extra)
        captions[channel] = '\n\n'.join(sections).strip()
    return captions


def generate_platform_captions(product, include_price=True, hashtags=True):
    """Gera cinco textos com Gemini; se falhar, usa a descrição original do Mercado Livre."""
    def fallback(reason):
        logger.warning('Gemini indisponível; usando descrição original do produto como fallback: %s', reason)
        return _fallback_platform_captions(product, include_price, hashtags)

    key = _api_key()
    if not key:
        return fallback('chave GEMINI_API_KEY não configurada')

    facts = _product_context(product)
    preferences = (
        f'Preço: {"incluir quando informado" if include_price else "não mencionar"}. '
        f'Hashtags: {"usar quando fizer sentido" if hashtags else "não usar"}.'
    )
    prompt = f'''Você é um copywriter especialista em comércio eletrônico e marketing de produtos no Brasil, capaz de adaptar o tom ao tipo de produto (moda, eletrônicos, casa, beleza, esporte, alimentos, serviços etc.).
Crie cinco anúncios diferentes para o mesmo produto, em português brasileiro, um para cada plataforma: Facebook, Instagram, TikTok, stores e YouTube.

DADOS DO PRODUTO (use a descrição do Mercado Livre como base principal, complemente com os outros campos e use somente fatos fornecidos; não invente material, composição, especificações técnicas, medidas, voltagem, compatibilidade, estoque, desconto, frete, garantia ou benefícios não informados):
{facts}

REGRAS GERAIS:
- Seja persuasivo, natural, claro e comercial, sem promessas falsas ou urgência inventada.
- Não invente informações. Se faltar um dado, simplesmente não o mencione.
- Não chame a plataforma stores de WhatsApp no texto ou nos títulos.
- {preferences}

REGRAS POR PLATAFORMA:
- Facebook: texto de venda um pouco mais completo, benefícios comprovados, preço (se permitido) e chamada para ação.
- Instagram: legenda envolvente, visual, emojis moderados e hashtags relevantes.
- TikTok: gancho forte nas primeiras palavras, tom espontâneo e conciso, adequado a vídeo curto.
- stores: mensagem muito curta e direta, fácil de ler em uma imagem/status, com chamada para responder ou comprar. Este canal usará somente a PRIMEIRA foto do produto.
- YouTube: crie um título chamativo e uma descrição própria para vídeo, com palavras-chave naturais, chamada para ação e hashtags quando apropriado.

Responda SOMENTE com JSON válido, sem markdown, exatamente neste formato:
{{"Facebook":"...","Instagram":"...","TikTok":"...","stores":"...","YouTube":"..."}}'''

    parts = [{'text': prompt}]
    for path in split_images(product.get('images'))[:4]:
        fp = Path(path)
        if not fp.is_file() or fp.stat().st_size > 5 * 1024 * 1024:
            continue
        mime = mimetypes.guess_type(fp.name)[0] or 'image/jpeg'
        if mime not in ('image/jpeg', 'image/png', 'image/webp'):
            continue
        parts.append({'inline_data': {'mime_type': mime, 'data': base64.b64encode(fp.read_bytes()).decode('ascii')}})

    url = f'https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent'
    try:
        response = requests.post(
            url,
            params={'key': key},
            json={
                'contents': [{'parts': parts}],
                'generationConfig': {
                    'temperature': 0.8,
                    'responseMimeType': 'application/json',
                },
            },
            timeout=120,
        )
        if not response.ok:
            try:
                detail = response.json().get('error', {}).get('message', response.text)
            except (ValueError, AttributeError):
                detail = response.text
            return fallback(f'HTTP {response.status_code}: {detail}')

        data = response.json()
        raw = data['candidates'][0]['content']['parts'][0]['text']
        captions = json.loads(raw)
        missing = [
            name for name in PLATFORMS
            if not isinstance(captions.get(name), str) or not captions[name].strip()
        ]
        if missing:
            return fallback('resposta incompleta para: ' + ', '.join(missing))
        return {name: captions[name].strip() for name in PLATFORMS}
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
        return fallback(str(exc))

def make_caption(p, include_price=True, hashtags=True):
    """Fallback simples mantido para os fluxos antigos do aplicativo."""
    out = [f"✨ {p.get('title', 'Confira este produto')}"]
    if p.get('description'):
        out += ['', p['description']]
    details = []
    if p.get('color'):
        details.append('Cor: ' + p['color'])
    if p.get('sizes'):
        details.append('Variações: ' + p['sizes'])
    if details:
        out += ['', ' | '.join(details)]
    if include_price and p.get('price'):
        out += ['', '💰 ' + p['price']]
    if p.get('ml_url'):
        out += ['', '🛍️ Confira no Mercado Livre:', p['ml_url']]
    if hashtags:
        tags = ['#Oferta', '#Novidade', '#Achadinhos']
        cat = (p.get('category') or '').strip()
        if cat and cat != 'Outros':
            tags.insert(0, '#' + ''.join(w.capitalize() for w in re.findall(r'\w+', cat)))
        out += ['', ' '.join(tags)]
    return '\n'.join(out)
