"""Importa dados públicos de uma página de produto do Mercado Livre, incluindo a descrição visível na página, quando disponibilizada pelo Mercado Livre."""
import html as htmllib
from html.parser import HTMLParser
import io
import json
import re
import unicodedata
import uuid
from urllib.parse import urlparse, urljoin

import requests

from modules.browser import BrowserUnavailable
from modules.text_clean import strip_marketplace_boilerplate
from modules.images import IMG_DIR

PAGE_HOSTS = ('mercadolivre.com.br', 'mercadolivre.com', 'mercadolibre.com', 'meli.la')
IMAGE_HOSTS = ('mlstatic.com',)
MAX_IMAGES = 10   # Instagram (carrossel) e Facebook aceitam até 10 fotos
MIN_SIDE = 300    # descarta ícones e miniaturas minúsculas
HEADERS = {
    'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64; rv:125.0) Gecko/20100101 Firefox/125.0',
    'Accept-Language': 'pt-BR,pt;q=0.9',
    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8',
    'Referer': 'https://www.google.com/',
    'Upgrade-Insecure-Requests': '1',
    'Sec-Fetch-Dest': 'document',
    'Sec-Fetch-Mode': 'navigate',
    'Sec-Fetch-Site': 'cross-site',
}
DEBUG_HTML = IMG_DIR.parent / 'debug_ml_page.html'
IMG_HEADERS = {
    'User-Agent': HEADERS['User-Agent'],
    'Accept': 'image/webp,image/jpeg,image/png,image/*;q=0.8,*/*;q=0.5',
    'Referer': 'https://www.mercadolivre.com.br/',
}


class FetchError(RuntimeError):
    def __init__(self, msg, debug=None):
        super().__init__(msg)
        self.debug = debug or {}


def _page_title(text):
    m = re.search(r'<title[^>]*>(.*?)</title>', text or '', re.S | re.I)
    return _strip(m.group(1))[:120] if m else ''


def _save_debug(text):
    try:
        DEBUG_HTML.write_text(text, encoding='utf-8')
        return str(DEBUG_HTML)
    except OSError:
        return ''


# palavras-chave -> categoria do app (a ordem importa: a primeira que casar vence)
CATEGORY_RULES = [
    ('Eletrônicos', ['celular', 'smartphone', 'fone de ouvido', 'headset', 'notebook', 'tablet', 'smart tv', 'televisão',
                     'câmera', 'carregador', 'bluetooth', 'console', 'monitor', 'teclado', 'mouse', 'caixa de som',
                     'smartwatch', 'eletrônic', 'informática', 'videogame']),
    ('Casa e decoração', ['sofá', 'colchão', 'travesseiro', 'decoração', 'tapete', 'cortina', 'luminária', 'panela',
                          'utensíli', 'cozinha', 'toalha', 'organizador', 'armário', 'estante', 'ventilador']),
    ('Beleza e cuidados', ['perfume', 'maquiagem', 'batom', 'shampoo', 'condicionador', 'skincare', 'hidratante',
                           'esmalte', 'beleza', 'cosmétic', 'cuidado pessoal']),
    ('Infantil e bebê', ['bebê', 'bebe ', 'infantil', 'brinquedo', 'fralda', 'criança']),
    ('Alimentos e bebidas', ['café', 'chocolate', 'suplemento', 'whey', 'vinho', 'cerveja', 'alimento', 'bebida']),
    ('Automotivo', ['automotiv', 'carro', 'moto ', 'pneu', 'automóvel', 'veicular']),
    ('Esporte e lazer', ['bicicleta', 'halter', 'yoga', 'camping', 'barraca', 'skate', 'patins', 'esporte', 'fitness',
                         'academia', 'musculação', 'pesca']),
    ('Calçados', ['tênis', 'tenis', 'sandália', 'sandalia', 'sapato', 'sapatilha', 'bota', 'chinelo', 'rasteirinha', 'calçado']),
    ('Moda e vestuário', ['vestido', 'macacão', 'macaquinho', 'saia', 'jaqueta', 'casaco', 'blazer', 'moletom', 'cardigan',
                          'colete', 'sobretudo', 'camiseta', 'camisa', 'regata', 'polo', 't-shirt', 'blusa', 'cropped',
                          'body', 'tricô', 'suéter', 'calça', 'jeans', 'bermuda', 'short', 'jogger', 'pantalona',
                          'legging', 'roupa', 'vestuário', 'pijama', 'lingerie']),
    ('Acessórios', ['bolsa', 'cinto', 'relógio', 'colar', 'brinco', 'óculos', 'boné', 'chapéu', 'mochila', 'lenço',
                    'pulseira', 'carteira', 'anel']),
]


def _host_ok(url, hosts):
    h = (urlparse(url).hostname or '').lower()
    return any(h == d or h.endswith('.' + d) for d in hosts)


def format_price(value):
    try:
        v = float(str(value).replace(',', '.')) if not isinstance(value, (int, float)) else float(value)
    except (TypeError, ValueError):
        return ''
    s = f'{v:,.2f}'.replace(',', 'X').replace('.', ',').replace('X', '.')
    return 'R$ ' + s


def guess_category(title, breadcrumb):
    # ignora o 1º nível do breadcrumb (ex.: "Calçados, Roupas e Bolsas"), que casaria com tudo
    text = ' '.join([title] + breadcrumb[1:][-3:]).lower()
    for cat, words in CATEGORY_RULES:
        if any(w in text for w in words):
            return cat
    return 'Outros'


def _strip(s):
    return re.sub(r'\s+', ' ', htmllib.unescape(re.sub(r'<[^>]+>', ' ', str(s or '')))).strip()


def _clean_description(value):
    """Preserva parágrafos da descrição do anúncio e remove marcação HTML."""
    if not isinstance(value, str):
        return ''
    value = htmllib.unescape(value)
    value = re.sub(r'<\s*(br|/p|/div|/li)\b[^>]*>', '\n', value, flags=re.I)
    value = re.sub(r'<\s*(p|div|li)\b[^>]*>', '', value, flags=re.I)
    value = re.sub(r'<(script|style)\b[^>]*>.*?</\1>', '', value, flags=re.I | re.S)
    value = re.sub(r'<[^>]+>', ' ', value)
    lines = [re.sub(r'\s+', ' ', line).strip() for line in value.splitlines()]
    return '\n'.join(line for line in lines if line).strip()


class _MLDescriptionParser(HTMLParser):
    """Captura o texto do bloco de descrição renderizado no HTML do produto."""
    VOID_TAGS = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'track', 'wbr'}
    TARGET_CLASSES = {'ui-pdp-description__content', 'ui-pdp-description', 'item-description'}
    TARGET_TEST_IDS = {'description', 'item-description', 'product-description'}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = set((attrs.get('class') or '').split())
        test_id = (attrs.get('data-testid') or '').strip().lower()
        is_description = bool(classes.intersection(self.TARGET_CLASSES)) or test_id in self.TARGET_TEST_IDS
        if self.depth == 0 and is_description:
            self.depth = 1
        elif self.depth and tag not in self.VOID_TAGS:
            self.depth += 1
        if self.depth and tag in {'br', 'p', 'li'}:
            self.parts.append('\n')

    def handle_endtag(self, tag):
        if self.depth:
            if tag in {'p', 'li'}:
                self.parts.append('\n')
            self.depth -= 1

    def handle_data(self, data):
        if self.depth and data.strip():
            self.parts.append(data)


def _description_from_html(page):
    parser = _MLDescriptionParser()
    try:
        parser.feed(page or '')
    except Exception:
        return ''
    return _clean_description(''.join(parser.parts))


def _normaliza(s):
    s = unicodedata.normalize('NFD', str(s or '').lower())
    return ''.join(c for c in s if unicodedata.category(c) != 'Mn')


def _jsonld(page):
    out = []
    for m in re.finditer(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', page, re.S | re.I):
        try:
            data = json.loads(m.group(1))
        except (ValueError, TypeError):
            continue
        for node in data if isinstance(data, list) else [data]:
            if isinstance(node, dict):
                out += node['@graph'] if isinstance(node.get('@graph'), list) else [node]
    return [n for n in out if isinstance(n, dict)]


def _description_from_embedded_data(page):
    """Procura a descrição do anúncio em JSON de hidratação embutido no HTML público."""
    candidates = []
    description_keys = {
        'description', 'item_description', 'description_text', 'description_html',
        'plain_text', 'long_description', 'descriptions'
    }
    text_keys = {'text', 'content', 'plain_text', 'html', 'value'}

    def add(value):
        if isinstance(value, str):
            cleaned = _clean_description(value)
            if 20 <= len(cleaned) <= 12000 and not re.search(
                    r'captcha|acesso negado|verifique se você é humano', cleaned, re.I):
                if cleaned not in candidates:
                    candidates.append(cleaned)

    def walk(value, in_description=False, depth=0):
        if depth > 14:
            return
        if isinstance(value, dict):
            for key, child in value.items():
                key_norm = _normaliza(key).replace('-', '_')
                is_desc = key_norm in description_keys or 'item_description' in key_norm
                if is_desc and isinstance(child, str):
                    add(child)
                elif in_description and key_norm in text_keys and isinstance(child, str):
                    add(child)
                elif isinstance(child, (dict, list)):
                    walk(child, in_description=is_desc or in_description, depth=depth + 1)
        elif isinstance(value, list):
            for child in value[:500]:
                walk(child, in_description=in_description, depth=depth + 1)

    scripts = re.findall(r'<script\b[^>]*>(.*?)</script\s*>', page or '', re.I | re.S)
    decoder = json.JSONDecoder()
    for script in scripts:
        raw = script.strip()
        if not raw:
            continue
        try:
            walk(json.loads(raw))
        except (ValueError, TypeError):
            for match in re.finditer(
                r'["\'](plain_text|item_description|description_text|description_html|description|long_description)["\']\s*:\s*',
                raw, re.I
            ):
                try:
                    value, _ = decoder.raw_decode(raw[match.end():].lstrip())
                except (ValueError, TypeError):
                    continue
                if isinstance(value, str):
                    add(value)
                else:
                    walk(value, in_description=True)

    return max(candidates, key=len) if candidates else ''


def _type_is(node, name):
    t = node.get('@type')
    return t == name or (isinstance(t, list) and name in t)


def _meta(page):
    meta = {}
    for tag in re.findall(r'<meta\b[^>]*>', page, re.I):
        key = re.search(r'(?:property|name|itemprop)=["\']([^"\']+)["\']', tag, re.I)
        val = re.search(r'content=["\']([^"\']*)["\']', tag, re.I)
        if key and val:
            meta.setdefault(key.group(1).lower(), htmllib.unescape(val.group(1)))
    return meta


def _pickers(page):
    out = []
    dec = json.JSONDecoder()
    for m in re.finditer(r'"pickers"\s*:\s*', page):
        try:
            val, _ = dec.raw_decode(page[m.end():])
        except (ValueError, json.JSONDecodeError):
            continue
        if isinstance(val, list):
            out += [x for x in val if isinstance(x, dict)]
    return out


STOP_VALUES = {'escolha', 'selecione', 'escolher', 'ver mais', 'selecione uma opção', ''}
SIZE_TOKEN = re.compile(
    r'(?:XXXS|XXS|XS|PP|P|M|G|GG|XG|XGG|EXG|EXGG|G1|G2|G3|U|ÚNICO|UNICO|\d{1,3}(?:/\d{1,3})?)',
    re.I,
)


def _add_unique(values, value):
    """Inclui texto limpo sem duplicar por diferença de maiúsculas/minúsculas."""
    if not isinstance(value, (str, int, float)):
        return
    value = _strip(str(value))
    if not value or _normaliza(value) in {_normaliza(x) for x in STOP_VALUES}:
        return
    if not any(_normaliza(value) == _normaliza(old) for old in values):
        values.append(value)


def _option_values(obj, out, depth=0):
    """Extrai rótulos de opções, incluindo formatos text/accessibility_text do ML."""
    if depth > 8:
        return
    if isinstance(obj, str):
        _add_unique(out, obj)
        return
    if isinstance(obj, list):
        for item in obj:
            _option_values(item, out, depth + 1)
        return
    if not isinstance(obj, dict):
        return

    # Os campos text e accessibility_text são usados pelo HTML atual do Mercado Livre.
    for key in ('text', 'accessibility_text', 'label', 'value_name', 'selected_label', 'name', 'value'):
        _add_unique(out, obj.get(key))

    # Algumas páginas colocam o rótulo dentro de um objeto value ou em sublistas.
    for key in ('products', 'options', 'values', 'items', 'children', 'value'):
        nested = obj.get(key)
        if isinstance(nested, (dict, list)):
            _option_values(nested, out, depth + 1)


def _picker_values(page, names):
    """Retorna todos os valores publicados no picker de cor ou tamanho."""
    vals = []
    wanted = [_normaliza(n) for n in names]

    for pk in _pickers(page):
        labels = ' '.join(str(pk.get(k) or '') for k in
                          ('label', 'id', 'name', 'title', 'attribute_id', 'attribute_name'))
        labels = _normaliza(labels)
        if not any(n in labels for n in wanted):
            continue

        # Não limita a leitura a label/value: as opções recentes usam text e accessibility_text.
        options = None
        for key in ('products', 'options', 'values', 'items', 'children'):
            if isinstance(pk.get(key), (list, dict)):
                options = pk[key]
                break
        if options is not None:
            _option_values(options, vals)

    return vals


def _spec(page, name):
    m = re.search(r'<th[^>]*>\s*' + re.escape(name) + r'\s*</th>\s*<td[^>]*>(.*?)</td>', page, re.S | re.I)
    return _strip(m.group(1)) if m else ''


# Identificadores e URLs de imagens
PIC_ID = re.compile(r'(\d{4,}-ML[A-Z]\d{6,}_\d{4,8})')
MLSTATIC = re.compile(r'https?://[\w.-]*mlstatic\.com/[^"\'\s)\\<>]+?\.(?:webp|jpe?g|png)', re.I)


def _pic_key(u):
    m = PIC_ID.search(u)
    if m:
        return m.group(1)
    name = u.split('?')[0].rsplit('/', 1)[-1]
    return re.sub(r'-[A-Z]\.\w+$', '', re.sub(r'^D_(?:NQ_NP_2X_|NQ_NP_|Q_NP_2X_|Q_NP_)?', '', name))


def _preview_url(pic_id):
    return f'https://http2.mlstatic.com/D_NQ_NP_{pic_id}-O.webp'


def _walk(val, out):
    """Percorre um JSON e coleta URLs de imagens do mlstatic e ids de fotos."""
    if isinstance(val, dict):
        urls_here = [v for v in val.values() if isinstance(v, str) and MLSTATIC.fullmatch(v)]
        pid = val.get('id')
        if isinstance(pid, str) and PIC_ID.fullmatch(pid) and not urls_here:
            out.append(_preview_url(pid))
        for v in val.values():
            _walk(v, out)
    elif isinstance(val, list):
        for v in val:
            _walk(v, out)
    elif isinstance(val, str) and MLSTATIC.fullmatch(val):
        out.append(val)


def _dedupe(urls):
    seen, out = set(), []
    for u in urls:
        if isinstance(u, str) and _host_ok(u, IMAGE_HOSTS) and _pic_key(u) not in seen:
            seen.add(_pic_key(u))
            out.append(u)
    return out


def _json_blocks(norm):
    """Cada ocorrência de "pictures": ... no JSON da página, com as fotos que ela traz (ordem do documento).

    Atenção: a página mistura a galeria do anúncio com carrosséis de recomendação e fotos de avaliações,
    todos usando a mesma chave "pictures". Por isso nada aqui é aceito às cegas: veja _gallery_from_json.
    """
    dec = json.JSONDecoder()
    blocks = []
    for m in re.finditer(r'"pictures"\s*:\s*', norm):
        try:
            val, _ = dec.raw_decode(norm[m.end():])
        except (ValueError, json.JSONDecodeError):
            continue
        found = []
        _walk(val, found)
        found = _dedupe(found)
        if found:
            blocks.append(found)
    return blocks


def _keys(urls):
    return {_pic_key(u) for u in urls}


def _gallery_from_json(blocks, anchors):
    """Escolhe, entre os blocos "pictures", os que são a galeria DESTE anúncio.

    A âncora é a foto principal do anúncio (og:image / JSON-LD / primeira foto da galeria no HTML): o bloco da
    galeria é o que a contém. Blocos de recomendação ("quem viu também viu") têm outras fotos e são ignorados.
    Sem nenhuma âncora, só se confia no primeiro bloco quando ele tem 2+ fotos (uma galeria de verdade).
    """
    if not blocks:
        return []
    first = None
    for anchor in anchors:
        first = next((b for b in blocks if anchor in _keys(b)), None)
        if first:
            break
    if first is None:
        if anchors or len(blocks[0]) < 2:
            return []  # a foto principal não está no JSON: melhor não arriscar fotos de outros produtos
        first = blocks[0]
    main = _pic_key(first[0])
    merged = list(first)
    for b in blocks:  # outras versões da mesma galeria (ex.: galeria vertical) completam a lista
        if b is not first and len(b) >= 2 and main in _keys(b):
            merged += b
    return _dedupe(merged)


def _img_tags(norm):
    """(classes, urls mlstatic) de cada <img> da página."""
    for tag in re.findall(r'<img\b[^>]*>', norm, re.I):
        cls = re.search(r'class\s*=\s*["\']([^"\']*)["\']', tag, re.I)
        yield (cls.group(1) if cls else ''), MLSTATIC.findall(htmllib.unescape(tag))


def _images(page, product, meta):
    """Devolve (fotos do anúncio, fotos extras do próprio anúncio, detalhes da origem).

    Fotos do anúncio = galeria do produto, na ordem em que o Mercado Livre mostra. Extras = miniaturas das
    variações (outras cores/modelos do mesmo anúncio). Fotos de recomendações e avaliações nunca entram.
    """
    norm = page.replace('\\u002F', '/').replace('\\/', '/')

    dom_gallery, dom_variations = [], []
    for cls, urls in _img_tags(norm):
        if re.search(r'clip|payment|icon|logo', cls, re.I):
            continue  # miniatura de vídeo, ícones de pagamento, selos
        if re.search(r'outside_variations|variations__thumbnails', cls, re.I):
            dom_variations += urls
        elif re.search(r'ui-pdp-gallery__figure__image|ui-pdp-vertical-gallery__image|ui-pdp-gallery__thumbnail\b', cls):
            dom_gallery += urls
    dom_gallery, dom_variations = _dedupe(dom_gallery), _dedupe(dom_variations)

    declared = []  # foto principal declarada pela própria página
    img = product.get('image')
    declared += [img] if isinstance(img, str) else [i for i in (img or []) if isinstance(i, str)]
    if meta.get('og:image'):
        declared.append(meta['og:image'])
    declared = _dedupe(declared)

    anchors = [_pic_key(u) for u in declared[:2] + dom_gallery[:1]]
    from_json = _gallery_from_json(_json_blocks(norm), anchors)

    if from_json:
        reliable, origem = _dedupe(from_json + dom_gallery + declared), 'JSON da galeria'
    elif dom_gallery or declared:
        reliable, origem = _dedupe(declared[:1] + dom_gallery + declared[1:]), 'HTML da galeria'
    else:
        reliable, origem = [], 'nenhuma'

    keys = _keys(reliable)
    extras = [u for u in dom_variations if _pic_key(u) not in keys]
    if not reliable:  # última chance: fotos soltas da página, só como sugestão para o usuário escolher
        extras = [u for u in _dedupe(MLSTATIC.findall(htmllib.unescape(norm))) if PIC_ID.search(u)]
    detail = {
        'origem_das_fotos': origem,
        'fotos_da_galeria': len(reliable),
        'fotos_de_variacoes': len(dom_variations),
    }
    return reliable[:MAX_IMAGES], extras[:8], detail


# ---------- preço, cor e tamanhos lidos do que aparece na página ----------
def _price_value(reais, cents=None):
    reais = str(reais).replace('.', '')
    return float(f'{reais}.{int(cents):02d}') if cents not in (None, '') else float(reais)


def _price_from_page(page):
    """Preço atual exibido (ignora o preço riscado, parcelas e outros meios)."""
    for tag in re.findall(r'<[^>]*andes-money-amount[^>]*>', page):
        label = re.search(r'aria-label="([^"]+)"', tag)
        if not label or re.search(r'previous|antes|parcela|desconto|off', tag + label.group(1), re.I):
            continue
        m = re.search(r'(\d[\d.]*)\s*reais?(?:\s*com\s*(\d+)\s*centavos?)?', label.group(1), re.I)
        if m:
            return _price_value(m.group(1), m.group(2))

    i = page.find('ui-pdp-price__second-line')
    chunk = page[i:i + 2500] if i >= 0 else page
    f = re.search(r'andes-money-amount__fraction[^>]*>\s*([\d.]+)\s*<', chunk)
    if f:
        c = re.search(r'andes-money-amount__cents[^>]*>\s*(\d{1,2})\s*<', chunk[f.end():f.end() + 400])
        return _price_value(f.group(1), c.group(1) if c else None)

    for pat in (
        r'"price"\s*:\s*\{[^{}]*?"value"\s*:\s*(\d+(?:\.\d+)?)',
        r'"currency_id"\s*:\s*"BRL"[^{}]{0,120}?"(?:amount|value|price)"\s*:\s*(\d+(?:\.\d+)?)',
        r'"(?:amount|value|price)"\s*:\s*(\d+(?:\.\d+)?)\s*,\s*"currency_id"\s*:\s*"BRL"',
    ):
        m = re.search(pat, page)
        if m:
            return float(m.group(1))
    return None


def _label_value(page, name):
    """Texto que aparece depois de 'Cor:' / 'Tamanho:' (valor selecionado)."""
    for m in re.finditer(r'(?:>|\s)' + re.escape(name) + r'\s*:\s*(?:<[^>]*>\s*)*([^<>]{2,40}?)\s*<', page, re.I):
        v = _strip(m.group(1))
        if _normaliza(v) not in {_normaliza(x) for x in STOP_VALUES}:
            return v
    return ''


def _sizes_from_page(page):
    """Opções exibidas depois do rótulo 'Tamanho:' até o 'Guia de tamanhos'."""
    sizes = []
    for m in re.finditer(r'>\s*Tamanho\s*:', page, re.I):
        chunk = page[m.end():m.end() + 6000]
        cut = re.search(r'Guia de tamanhos|ui-pdp-size-chart|Comprar agora', chunk, re.I)
        chunk = chunk[:cut.start()] if cut else chunk[:3000]
        parts = [_strip(x) for x in re.split(r'<[^>]+>', chunk)]
        parts += [_strip(x) for x in re.findall(r'(?:aria-label|title)="([^"]{1,20})"', chunk)]
        for t in parts:
            if t and SIZE_TOKEN.fullmatch(t):
                _add_unique(sizes, t.upper())
    return sizes


def _variation_combinations(page):
    """Extrai pares cor/tamanho das variações reais presentes no JSON da página.

    Não cria produto cartesiano entre cores e tamanhos: só retorna pares quando
    ambos aparecem juntos na mesma variação/registro.
    """
    dec = json.JSONDecoder()
    roots = []
    patterns = (
        r'"variations"\s*:\s*',
        r'"variation_attributes"\s*:\s*',
        r'"available_variations"\s*:\s*',
    )
    for pattern in patterns:
        for match in re.finditer(pattern, page):
            try:
                value, _ = dec.raw_decode(page[match.end():])
            except (ValueError, json.JSONDecodeError):
                continue
            roots.append(value)

    combinations = []

    def attr_name(attr):
        if not isinstance(attr, dict):
            return ''
        return _normaliza(' '.join(str(attr.get(k) or '') for k in
                                   ('id', 'name', 'attribute_id', 'attribute_name', 'label')))

    def attr_value(attr):
        if not isinstance(attr, dict):
            return _strip(str(attr))
        for key in ('value_name', 'value', 'name', 'text', 'label', 'accessibility_text'):
            value = attr.get(key)
            if isinstance(value, (str, int, float)) and str(value).strip():
                return _strip(str(value))
        return ''

    def collect_from_variation(variation):
        if not isinstance(variation, dict):
            return
        attrs = variation.get('attribute_combinations') or variation.get('attributes') or []
        if isinstance(attrs, dict):
            attrs = list(attrs.values())
        if not isinstance(attrs, list):
            return
        color = ''
        size = ''
        for attr in attrs:
            key = attr_name(attr)
            value = attr_value(attr)
            if not value:
                continue
            if any(token in key for token in ('color', 'cor')):
                color = value
            elif any(token in key for token in ('size', 'tamanho')):
                size = value
        if color and size:
            pair = {'color': color, 'size': size}
            if pair not in combinations:
                combinations.append(pair)

    def walk_variations(value, depth=0):
        if depth > 10:
            return
        if isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    collect_from_variation(item)
                    # Alguns modelos encapsulam variações em objetos descendentes.
                    for key in ('variations', 'children', 'items', 'results'):
                        if key in item:
                            walk_variations(item[key], depth + 1)
        elif isinstance(value, dict):
            collect_from_variation(value)
            for key in ('variations', 'children', 'items', 'results'):
                if key in value:
                    walk_variations(value[key], depth + 1)

    for root in roots:
        walk_variations(root)

    return combinations


def _extract_variation_data(page, product):
    """Monta cores, tamanhos e combinações sem perder os campos antigos."""
    colors = _picker_values(page, ['cor', 'color'])
    sizes = _picker_values(page, ['tamanho', 'size'])

    # Fallbacks para HTMLs em que o picker não está disponível.
    if not colors:
        selected_color = (
            _label_value(page, 'Cor')
            or _spec(page, 'Cor')
            or _strip(str(product.get('color') or ''))
        )
        if selected_color:
            _add_unique(colors, selected_color)

    if not sizes:
        for size in _sizes_from_page(page):
            _add_unique(sizes, size)
    if not sizes:
        selected_size = _label_value(page, 'Tamanho') or _spec(page, 'Tamanho')
        if selected_size:
            _add_unique(sizes, selected_size)

    combinations = _variation_combinations(page)

    # Incorpora os valores das combinações aos conjuntos gerais quando não apareceram nos pickers.
    for pair in combinations:
        _add_unique(colors, pair['color'])
        _add_unique(sizes, pair['size'])

    return colors, sizes, combinations


def parse_page(page):
    """Extrai os campos do HTML, incluindo qualquer descrição presente na página."""
    nodes = _jsonld(page)
    product = next((n for n in nodes if _type_is(n, 'Product')), {})
    meta = _meta(page)

    title = _strip(product.get('name') or meta.get('og:title') or '')
    if not title:
        h = re.search(r'<h1[^>]*>(.*?)</h1>', page, re.S | re.I)
        title = _strip(h.group(1)) if h else ''
    if not title:
        t = re.sub(r'\s*[|\-–]\s*Mercado Li[vb]re.*$', '', _page_title(page), flags=re.I)
        if t and not re.fullmatch(r'Mercado Li[vb]re', t, re.I) and not re.search(
                r'captcha|verifica|acesso negado|robot|just a moment|erro', t, re.I):
            title = t
    if not title:
        raise RuntimeError('Não consegui ler os dados desta página (o Mercado Livre pode ter bloqueado a consulta '
                           'ou o link não é de um produto). Preencha manualmente.')

    offers = product.get('offers')
    offers = offers[0] if isinstance(offers, list) and offers else (offers if isinstance(offers, dict) else {})
    raw_price = offers.get('price') or offers.get('lowPrice') or meta.get('price') or _price_from_page(page)
    price = format_price(raw_price) if raw_price else ''
    # Ordem: bloco visível, DOM renderizado, JSON embutido, JSON-LD e metadados SEO.
    dom_description = _description_from_html(page)
    rendered_description = _clean_description(meta.get('meli-scraped-description') or '')
    embedded_description = _description_from_embedded_data(page)
    jsonld_description = _clean_description(product.get('description') or '')
    meta_description = strip_marketplace_boilerplate(
        _clean_description(meta.get('og:description') or meta.get('description') or ''), title)
    description = (dom_description or rendered_description or embedded_description
                   or jsonld_description or meta_description)
    if dom_description:
        description_source = 'bloco da página'
    elif rendered_description:
        description_source = 'DOM renderizado pelo navegador'
    elif embedded_description:
        description_source = 'dados estruturados embutidos na página'
    elif jsonld_description:
        description_source = 'JSON-LD da página'
    elif meta_description:
        description_source = 'metadados da página'
    else:
        description_source = ''

    crumbs = []
    for n in nodes:
        if _type_is(n, 'BreadcrumbList'):
            for el in n.get('itemListElement') or []:
                item = el.get('item')
                name = el.get('name') or (item.get('name') if isinstance(item, dict) else '')
                if name:
                    crumbs.append(_strip(name))
    if not crumbs:
        crumbs = [_strip(x) for x in re.findall(r'andes-breadcrumb__link[^>]*>(.*?)</a>', page, re.S)]

    colors, size_options, combinations = _extract_variation_data(page, product)
    color = ', '.join(colors)
    sizes = ', '.join(size_options)

    images, extras, detail = _images(page, product, meta)
    detail.update({
        'cores_encontradas': len(colors),
        'tamanhos_encontrados': len(size_options),
        'combinacoes_encontradas': len(combinations),
    })
    data = {
        'title': title,
        'price': price,
        'description': description,
        'description_source': description_source,
        'category': guess_category(title, crumbs),
        # Campos legados: continuam como texto separado por vírgula.
        'color': color,
        'sizes': sizes,
        # Novos campos estruturados: úteis para a tela de cadastro e publicação.
        'colors': colors,
        'size_options': size_options,
        'combinations': combinations,
        'images': images,
        'extra_images': extras,
        'debug': detail,
    }
    data['missing'] = [
        lbl for key, lbl in [('price', 'preço'), ('description', 'descrição'), ('color', 'cor'), ('sizes', 'tamanhos'), ('images', 'fotos')]
        if not data[key]
    ]
    return data


# ---------- Importação sem API: leitura da página pública ----------
CODE_ONLY = re.compile(r'\s*(ML[A-Z])[-\s]?(\d{6,})\s*', re.I)
PRODUCT_URL = re.compile(
    r'https?://(?:produto|www)\.mercadoli[vb]re\.com(?:\.br)?/[^\s"\'<>\\]*?'
    r'(?:ML[A-Z]-?\d{6,}|/p/ML[A-Z]\d+)[^\s"\'<>\\]*', re.I
)


def _button_link(page, base_url):
    """Link do botão "Ir para produto" (páginas de perfil/lista/afiliado do Mercado Livre)."""
    norm = page.replace('\\u002F', '/').replace('\\/', '/')
    for m in re.finditer(r'<a\b([^>]*)>(.*?)</a>', norm, re.S | re.I):
        if re.search(r'ir para (?:o )?produto', _strip(m.group(2)), re.I):
            h = re.search(r'(?:href|data-href)=["\']([^"\']+)["\']', m.group(1))
            if h:
                return urljoin(base_url, htmllib.unescape(h.group(1)))
    return ''


def _any_product_link(page):
    norm = htmllib.unescape(page.replace('\\u002F', '/').replace('\\/', '/'))
    m = PRODUCT_URL.search(norm)
    return m.group(0) if m else ''


def _load(url):
    if not _host_ok(url, PAGE_HOSTS):
        raise RuntimeError('Informe um link do Mercado Livre.')
    try:
        r = requests.get(url, headers=HEADERS, timeout=25, allow_redirects=True)
    except requests.RequestException as e:
        raise RuntimeError(f'Não foi possível acessar o link: {e.__class__.__name__}.')
    if not _host_ok(r.url, PAGE_HOSTS):
        raise RuntimeError('O link redirecionou para fora do Mercado Livre.')
    if r.status_code != 200:
        raise RuntimeError(f'O Mercado Livre respondeu HTTP {r.status_code}. Preencha manualmente.')
    return r


def _finish(data, r, followed, notice=''):
    data['notice'] = notice or data.get('notice', '')
    data['html_path'] = _save_debug(r.text) if data['missing'] else ''
    data.setdefault('debug', {})['descricao_origem'] = data.get('description_source') or 'não encontrada'
    # A importação usa somente o HTML público e, quando necessário, o navegador.
    # Não chama endpoints da API do Mercado Livre.
    data['debug'].update(pagina_lida=r.url, links_seguidos=followed, fonte='página pública (sem API)')
    return data


class _Resp:
    def __init__(self, url, text, status):
        self.url, self.text, self.status_code = url, text, status


def _load_browser(url):
    from modules.browser import render
    if not _host_ok(url, PAGE_HOSTS):
        raise RuntimeError('Informe um link do Mercado Livre.')
    res = render(url)
    if not _host_ok(res['url'], PAGE_HOSTS):
        raise RuntimeError('O link redirecionou para fora do Mercado Livre.')
    return _Resp(res['url'], res['html'], res['status'])


def _fetch(url, loader):
    first = r = loader(url)
    followed, follow_err = [], ''

    # Links de perfil/lista/afiliado abrem um cartão com "Ir para produto": segue até a página real.
    for _ in range(2):
        link = _button_link(r.text, r.url)
        if not link or link == r.url or link in followed or not _host_ok(link, PAGE_HOSTS):
            break
        followed.append(link)
        try:
            r = loader(link)
        except RuntimeError as e:
            follow_err = str(e)
            break

    try:
        data = parse_page(r.text)
    except RuntimeError:
        info = {
            'pagina_lida': r.url,
            'status': r.status_code,
            'titulo_da_pagina': _page_title(r.text),
            'tamanho_html': len(r.text),
            'links_seguidos': followed,
            'html_salvo': _save_debug(r.text),
        }
        if r is first:
            raise FetchError('Não consegui ler os dados desta página (o Mercado Livre pode ter bloqueado a consulta '
                             'ou o link não é de um produto).', info)
        try:  # a página do produto veio sem dados: usa o cartão do link original
            data = parse_page(first.text)
        except RuntimeError:
            raise FetchError('O Mercado Livre não entregou a página do produto (provável bloqueio anti-robô).', info)
        data = _finish(data, r, followed, 'O Mercado Livre não entregou a página completa do produto (provável '
                       'bloqueio anti-robô); importei só o que o link mostra. Preencha o que faltar (cor e tamanhos/variações, se houver) ou use '
                       '"Enviar a página salva" abaixo.')
        data['debug'].update(info)
        return data

    notice = ''
    if follow_err:
        notice = (f'Não consegui abrir a página do produto ({follow_err}); usei os dados do cartão do link. '
                  'Preencha o que faltar ou use "Enviar a página salva" abaixo.')
    # Sem marcas de página de produto e sem cor/tamanhos: procura no código algum link de produto.
    elif 'ui-pdp' not in r.text and {'cor', 'tamanhos'} <= set(data['missing']):
        link = _any_product_link(r.text)
        if link and link != r.url and link not in followed and _host_ok(link, PAGE_HOSTS):
            try:
                r2 = loader(link)
                d2 = parse_page(r2.text)
                if len(d2['missing']) <= len(data['missing']):
                    r, data = r2, d2
                    followed.append(link)
            except RuntimeError:
                pass
        if 'ui-pdp' not in r.text and re.search(r'ir para (?:o )?produto|seguidores', r.text, re.I):
            notice = ('Este link abre uma página de perfil/lista do Mercado Livre, não a página do produto. '
                      'Clique em "Ir para produto", copie o endereço da página aberta e importe por ele '
                      'para trazer cor, tamanhos e todas as fotos.')
    return _finish(data, r, followed, notice)


APPAREL = ('Moda e vestuário', 'Calçados', 'Acessórios')


def _score(d):
    """Quanto menor, melhor: menos campos faltando, sem aviso e mais fotos."""
    return (len(d['missing']), bool(d['notice']), -len(d['images']))


def fetch_product(url):
    url = (url or '').strip()
    bare = CODE_ONLY.fullmatch(url)
    if bare:  # só o código (MLB1234567890): abre a página do anúncio por ele
        url = f'https://produto.mercadolivre.com.br/{bare.group(1).upper()}-{bare.group(2)}'
    if not url.lower().startswith(('http://', 'https://')):
        url = 'https://' + url
    if not _host_ok(url, PAGE_HOSTS):
        raise RuntimeError('Informe um link do Mercado Livre.')
    try:
        DEBUG_HTML.unlink()
    except OSError:
        pass

    # 1ª tentativa: consulta simples (rápida). 2ª: Firefox de verdade se falhar ou vier incompleta.
    data, err = None, None
    try:
        data = _fetch(url, _load)
    except RuntimeError as e:
        err = e
    degraded = (err is not None or bool(data['notice'])
                or 'descrição' in data['missing']
                # fotos: só confiamos quando vieram da galeria completa do anúncio; senão o navegador tenta de novo
                or data['debug'].get('origem_das_fotos') != 'JSON da galeria'
                # cor/tamanhos só são esperados em moda; nos demais produtos a ausência é normal
                or (data.get('category') in APPAREL and {'cor', 'tamanhos'} <= set(data['missing'])))
    if not degraded:
        return data

    hint = ''
    try:
        d2 = _fetch(url, _load_browser)
        d2['debug']['navegador'] = 'navegador (Firefox/Chromium) usado'
        if err is not None or _score(d2) <= _score(data):
            return d2
        data['debug']['navegador'] = 'navegador usado, sem melhora'
        return data
    except BrowserUnavailable as e:
        hint = f' Dica: {e}.'
    except RuntimeError as e:
        hint = f' O navegador Firefox também falhou: {e}'

    if err is not None:
        info = dict(getattr(err, 'debug', {}) or {}, navegador=hint.strip())
        raise FetchError(str(err) + hint, info)
    data['notice'] = (data['notice'] + hint).strip()
    data['debug']['navegador'] = hint.strip()
    return data


def _candidates(u):
    """Variantes da mesma foto, da maior para a menor (a URL da página costuma ser miniatura)."""
    m = PIC_ID.search(u)
    c = []
    if m:
        pid = m.group(1)
        c = [f'https://http2.mlstatic.com/D_NQ_NP_2X_{pid}-F.webp',
             f'https://http2.mlstatic.com/D_NQ_NP_{pid}-F.webp',
             f'https://http2.mlstatic.com/D_NQ_NP_{pid}-O.webp']
    c.append(u)
    return list(dict.fromkeys(c))


def _get_image(url):
    """Baixa e decodifica uma imagem. None se não existir (404 etc.). Tenta de novo em falha de rede."""
    from PIL import Image
    for _ in range(2):
        try:
            r = requests.get(url, headers=IMG_HEADERS, timeout=30)
        except requests.RequestException:
            continue  # rede instável: mais uma tentativa
        if r.status_code != 200 or len(r.content) > 15_000_000:
            return None  # esta variante não existe; quem chama tenta a próxima
        try:
            img = Image.open(io.BytesIO(r.content))
            img.load()
            return img
        except Exception:
            return None
    return None


def _best_image(u, good_enough=1000):
    best = None
    for cand in _candidates(u):
        img = _get_image(cand)
        if img is None:
            continue
        if best is None or img.width * img.height > best.width * best.height:
            best = img
        if min(img.size) >= good_enough:
            break
    return best


def download_images(urls):
    """Baixa as fotos na maior resolução, converte para JPEG e devolve os caminhos.

    Ignora imagens minúsculas (ícones) e fotos repetidas, e mantém a ordem da galeria.
    """
    IMG_DIR.mkdir(parents=True, exist_ok=True)
    paths, seen = [], set()
    for u in urls[:MAX_IMAGES + 4]:
        if len(paths) >= MAX_IMAGES:
            break
        if not _host_ok(u, IMAGE_HOSTS):
            continue
        img = _best_image(u)
        if img is None or min(img.size) < MIN_SIDE:
            continue
        rgb = img.convert('RGB')
        fingerprint = rgb.convert('L').resize((16, 16)).tobytes()
        if fingerprint in seen:
            continue
        seen.add(fingerprint)
        target = IMG_DIR / f'{uuid.uuid4().hex}_ml.jpg'
        rgb.save(target, 'JPEG', quality=95)
        paths.append(str(target))
    return paths
