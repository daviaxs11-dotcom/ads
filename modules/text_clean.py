"""Limpeza de textos copiados de páginas de marketplace."""
import re

# Frases padrão que o Mercado Livre coloca na meta description (SEO), sem informação do produto.
_BOILERPLATE = [
    r'Acessar a página do produto e encontrar todos os produtos de [^.!?\n]*[.!?]?',
    r'Compre agora e aproveite a qualidade e estilo!?',
    r'Compre agora e aproveite [^.!?\n]*[.!?]?',
    r'Encontre (?:mais )?(?:produtos|ofertas) [^.!?\n]*Mercado Li[vb]re[^.!?\n]*[.!?]?',
    r'Frete gr[aá]tis [^.!?\n]*[.!?]?',
]


def strip_marketplace_boilerplate(text, title=''):
    """Remove frases genéricas de SEO e o 'Título - R$ preço.' do início.

    Devolve '' quando sobra só o título (ou nada), para que o gerador de anúncios
    saiba que não há descrição real em vez de repetir o texto de SEO.
    """
    text = str(text or '').strip()
    if not text:
        return ''
    cleaned = text
    for pattern in _BOILERPLATE:
        cleaned = re.sub(pattern, '', cleaned, flags=re.I)
    if cleaned != text:
        # "Título do produto - R$ 38,70." no começo é metadado, não descrição.
        cleaned = re.sub(r'^\s*[^\n]*?[-–]\s*R\$\s*[\d.]+(?:,\d{2})?\s*[.!]?\s*', '', cleaned)
    cleaned = re.sub(r'[ \t]+', ' ', cleaned).strip(' \n-–|')
    norm = lambda v: re.sub(r'\W+', '', str(v).lower())
    if not cleaned or (title and norm(cleaned) == norm(title)):
        return ''
    return cleaned
