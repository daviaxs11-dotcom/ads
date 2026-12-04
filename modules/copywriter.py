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
PLATFORMS = ('Facebook', 'Instagram', 'YouTube')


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
    """Gera anúncios comerciais sem inventar características."""
    title = (product.get('title') or 'Confira este produto').strip()
    description = (product.get('description') or '').strip()
    if not description:
        description = 'Entre em contato para conhecer os detalhes deste produto.'

    category = (product.get('category') or '').strip()
    details = []

    if product.get('color'):
        details.append('Cor: ' + str(product['color']).strip())
    if product.get('sizes'):
        details.append('Tamanhos e variações: ' + str(product['sizes']).strip())
    if include_price and product.get('price'):
        details.append('Preço: ' + str(product['price']).strip())

    link = (product.get('ml_url') or '').strip()

    tags = []
    if hashtags:
        words = re.findall(r'\w+', f'{category} {title}', flags=re.UNICODE)
        seen = set()
        for word in words:
            normalized = word.lower()
            if len(normalized) < 4 or normalized in seen:
                continue
            seen.add(normalized)
            tags.append('#' + word.capitalize())
            if len(tags) >= 5:
                break
        tags.extend(['#ComprarOnline', '#Oferta'])

    captions = {
        'Facebook': (
            f'🛍️ {title}\n\n{description}\n\n'
            f'Confira os detalhes e veja se este produto atende ao que você procura.'
        ),
        'Instagram': (
            f'✨ {title}\n\n{description}\n\n'
            'Gostou? Confira os detalhes do produto!'
        ),
        'YouTube': (
            f'{title}\n\n{description}\n\n'
            'Confira os detalhes deste produto e acesse o anúncio para saber mais.'
        ),
    }

    for channel in PLATFORMS:
        if details:
            captions[channel] += '\n\n' + '\n'.join(details)
        if link:
            captions[channel] += '\n\nConfira o produto: ' + link
        if tags and channel in ('Instagram', 'YouTube'):
            captions[channel] += '\n\n' + ' '.join(tags)

    return captions


def generate_platform_captions(product, include_price=True, hashtags=True):
    """Gera textos comerciais para Facebook, Instagram e YouTube."""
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
    prompt = f'''Você é um estrategista de marketing de performance e copywriter especializado em comércio eletrônico no Brasil.

Seu objetivo é atrair pessoas com intenção real de comprar o produto, não apenas pessoas que interagem por curiosidade.

ANALISE O PRODUTO ANTES DE ESCREVER:
1. Identifique o produto e sua categoria.
2. Identifique o perfil provável de comprador usando somente informações disponíveis.
3. Identifique necessidades, desejos e ocasiões de uso comprovadamente relacionados ao produto.
4. Identifique como consumidores brasileiros pesquisariam esse produto quando desejam comprá-lo.
5. Selecione palavras-chave específicas e expressões de intenção de compra.

DADOS DO PRODUTO:
{facts}

PALAVRAS-CHAVE:
- Priorize o nome do produto e termos específicos de sua categoria.
- Use expressões de intenção comercial, como comprar, preço, modelo, tamanho e cor, quando forem relevantes.
- Considere sinônimos e pesquisas de cauda longa.
- Utilize termos relacionados à finalidade e ao uso real do produto.
- Evite palavras genéricas que atraiam visitantes sem interesse naquele produto.
- Distribua as palavras-chave naturalmente, sem repetições artificiais.
- Não utilize palavras-chave que não correspondam ao produto.

REGRAS DE CONFIABILIDADE:
- A descrição do Mercado Livre é a principal referência, complementada pelos demais campos.
- Utilize somente informações fornecidas.
- Não invente material, composição, especificações, medidas, voltagem, compatibilidade, estoque, descontos, frete, garantia ou benefícios.
- Não invente avaliações, depoimentos, escassez, urgência ou promoções.
- Não presuma características pessoais do comprador sem evidência.
- Não mencione informações ausentes.

OBJETIVO COMERCIAL:
- Deixar claro o que está sendo vendido logo no início.
- Destacar características e vantagens comprovadas.
- Atrair consumidores que procuram aquele tipo específico de produto.
- Explicar por que vale a pena conferir o produto.
- Encerrar com chamada para ação objetiva, incentivando a consulta dos detalhes e a compra.
- Priorizar intenção de compra e relevância, não curtidas ou comentários.

FACEBOOK:
- Crie um anúncio comercial claro e convincente.
- Comece pelo nome do produto ou por uma necessidade relacionada a ele.
- Utilize palavras-chave específicas naturalmente.
- Apresente características e benefícios comprovados.
- Inclua o preço quando permitido e informado.
- Termine incentivando o acesso ao produto.

INSTAGRAM:
- Crie uma legenda envolvente, objetiva e fácil de ler.
- Utilize o nome do produto e termos de pesquisa relevantes logo no início.
- Use emojis moderadamente.
- Utilize hashtags específicas do produto e da categoria, sem excesso.
- Incentive a consulta dos detalhes e o acesso ao produto.

YOUTUBE:
- Crie um título descritivo e pesquisável, com o nome do produto.
- Evite títulos vagos e sensacionalistas.
- Crie uma descrição própria para vídeo com palavras-chave relevantes.
- Inclua chamada para ação e hashtags específicas quando pertinentes.

PREFERÊNCIAS:
{preferences}

Responda SOMENTE com JSON válido, sem markdown, exatamente neste formato:
{{"Facebook":"texto do anúncio","Instagram":"texto do anúncio","YouTube":"título e descrição do vídeo"}}'''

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
                    'temperature': 0.5,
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
