"""Geração de anúncios com fallback para a descrição original do produto."""
import base64
import re
import mimetypes
import unicodedata
import logging
from pathlib import Path

from modules import llm, trends
from modules.text_clean import strip_marketplace_boilerplate
from modules.images import split_images

MODEL = llm.GEMINI_MODEL
logger = logging.getLogger(__name__)
PLATFORMS = ('Facebook', 'Instagram', 'YouTube')


# Motivo pelo qual a última geração não usou IA (None = IA funcionou).
# As páginas leem este valor para avisar o usuário.
LAST_AI_WARNING = None
LAST_AI_PROVIDER = None

SCHEMA = {
    'type': 'object',
    'properties': {name: {'type': 'string'} for name in PLATFORMS},
    'required': list(PLATFORMS),
}


def _norm_key(value):
    text = unicodedata.normalize('NFKD', str(value)).encode('ascii', 'ignore').decode('ascii')
    return re.sub(r'[^a-z0-9]', '', text.lower())


def _coerce_text(value):
    """Converte texto, dict ou lista devolvidos pelo modelo em um texto único."""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        return '\n\n'.join(x for x in (_coerce_text(v) for v in value.values()) if x)
    if isinstance(value, (list, tuple)):
        return '\n'.join(x for x in (_coerce_text(v) for v in value) if x)
    return '' if value is None else str(value).strip()


def _normalize_captions(data):
    """Aceita chaves em qualquer caixa e valores em texto, dict ou lista."""
    if not isinstance(data, dict):
        raise llm.LLMError('A IA não devolveu um objeto JSON.', retryable=True)
    lookup = {_norm_key(k): v for k, v in data.items()}
    if not any(_norm_key(n) in lookup for n in PLATFORMS) and len(data) == 1:
        inner = next(iter(data.values()))
        if isinstance(inner, dict):
            lookup = {_norm_key(k): v for k, v in inner.items()}
    out = {name: _coerce_text(lookup.get(_norm_key(name))) for name in PLATFORMS}
    missing = [n for n in PLATFORMS if not out[n]]
    if missing:
        raise llm.LLMError('Resposta incompleta da IA para: ' + ', '.join(missing), retryable=True)
    return out


def _real_description(product):
    return strip_marketplace_boilerplate(product.get('description'), product.get('title') or '')


def _product_context(product):
    description = _real_description(product)
    fields = {
        'Nome': product.get('title'),
        'Descrição completa do anúncio no Mercado Livre (principal base do texto)': description,
        'Preço': product.get('price'),
        'Categoria': product.get('category'),
        'Cor': product.get('color'),
        'Tamanhos, modelos ou variações disponíveis': product.get('sizes'),
        'Link do produto': product.get('ml_url'),
    }
    lines = [f'{k}: {v}' for k, v in fields.items() if v]
    if not description:
        lines.append(
            'Observação: este produto NÃO tem descrição detalhada. Escreva textos curtos usando '
            'somente o nome, o preço, a cor e os tamanhos acima, sem inventar nenhuma característica.'
        )
    return '\n'.join(lines)


def _fallback_platform_captions(product, include_price=True, hashtags=True):
    """Gera anúncios comerciais sem inventar características."""
    title = (product.get('title') or 'Confira este produto').strip()
    description = _real_description(product)
    if not description:
        description = 'Confira os detalhes, cores e tamanhos disponíveis.'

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


def _ensure_essentials(captions, product, include_price=True):
    """Garante preço e link no texto, mesmo quando o modelo (principalmente um Llama pequeno) os omite."""
    link = (product.get('ml_url') or '').strip()
    price = (product.get('price') or '').strip()
    digits = lambda v: re.sub(r'\D', '', v)
    out = {}
    for name, text in captions.items():
        text = text.strip()
        extra = []
        if include_price and price and digits(price) and digits(price) not in digits(text):
            extra.append('💰 Preço: ' + price)
        if link and link not in text:
            extra.append('🛍️ Confira o produto: ' + link)
        if extra:
            lines = text.split('\n')
            tags = []
            # mantém as hashtags como última linha do texto
            while lines and lines[-1].strip() and all(w.startswith('#') for w in lines[-1].split()):
                tags.insert(0, lines.pop())
            text = '\n'.join(lines).rstrip() + '\n\n' + '\n'.join(extra)
            if tags:
                text += '\n\n' + '\n'.join(tags)
        out[name] = text
    return out


def _gemini_parts(product, prompt):
    parts = [{'text': prompt}]
    for path in split_images(product.get('images'))[:4]:
        fp = Path(path)
        if not fp.is_file() or fp.stat().st_size > 5 * 1024 * 1024:
            continue
        mime = mimetypes.guess_type(fp.name)[0] or 'image/jpeg'
        if mime not in ('image/jpeg', 'image/png', 'image/webp'):
            continue
        parts.append({'inline_data': {'mime_type': mime, 'data': base64.b64encode(fp.read_bytes()).decode('ascii')}})
    return parts


def generate_platform_captions(product, include_price=True, hashtags=True, provider=None):
    """Gera textos comerciais para Facebook, Instagram e YouTube.

    provider: 'ollama' (Llama local) ou 'gemini'. Sem valor, usa o padrão das Configurações.
    Se o provedor falhar, tenta o outro (quando disponível) e, por fim, usa a descrição original.
    O motivo de qualquer falha fica em LAST_AI_WARNING.
    """
    global LAST_AI_WARNING, LAST_AI_PROVIDER
    LAST_AI_WARNING = None
    LAST_AI_PROVIDER = None

    provider = (provider or llm.default_provider()).strip().lower()
    if provider not in llm.PROVIDERS:
        raise ValueError('Provedor de IA inválido: use ollama ou gemini.')

    facts = _product_context(product)
    preferences = (
        f'Preço: {"incluir quando informado" if include_price else "não mencionar"}. '
        f'Hashtags: {"usar quando fizer sentido" if hashtags else "não usar"}.'
    )
    if (product.get('ml_url') or '').strip():
        preferences += (' Inclua em cada texto o link do produto, copiado exatamente como informado '
                        '(sem alterar nenhum caractere), perto do final.')
    tendencias = trends.bloco_prompt(product.get('title') or '', PLATFORMS)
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

{tendencias}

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

    order = [provider]
    other = 'gemini' if provider == 'ollama' else 'ollama'
    if other == 'ollama' or llm.gemini_key():
        order.append(other)

    errors = []
    for name in order:
        try:
            if name == 'ollama':
                attempts = [prompt, prompt + (
                    '\n\nATENÇÃO: responda com um objeto JSON cujas chaves "Facebook", "Instagram" '
                    'e "YouTube" contenham TEXTO simples (string), nunca objetos ou listas.')]
                captions = None
                for i, text in enumerate(attempts):
                    try:
                        captions = _normalize_captions(
                            llm.ollama_json(text, temperature=0.5, timeout=300, schema=SCHEMA))
                        break
                    except llm.LLMError as exc:
                        if not exc.retryable or i == len(attempts) - 1:
                            raise
                LAST_AI_PROVIDER = 'ollama'
                return _ensure_essentials(captions, product, include_price)
            captions = _normalize_captions(
                llm.gemini_json(prompt, temperature=0.5, timeout=120, model=MODEL,
                                parts=_gemini_parts(product, prompt)))
            LAST_AI_PROVIDER = 'gemini'
            return _ensure_essentials(captions, product, include_price)
        except llm.LLMError as exc:
            errors.append(f'{"Llama local (Ollama)" if name == "ollama" else "Gemini"}: {exc}')
            logger.warning('Falha na IA (%s): %s', name, exc)

    LAST_AI_WARNING = ' | '.join(errors)
    logger.warning('IA indisponível; usando descrição original do produto: %s', LAST_AI_WARNING)
    return _fallback_platform_captions(product, include_price, hashtags)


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
