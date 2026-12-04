"""Cupons e anúncios com cupom: descrições personalizadas e publicação com foto do produto.

Fluxo: cadastrar o cupom, gerar/revisar a descrição personalizada, gerar o vídeo do anúncio
(generate_group_video, modelo "flash" por padrão, com ticket do cupom) e enviar para aprovação
ou liberação. O worker de vídeo comum ignora anúncios com cupom: a geração é feita aqui.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime
from pathlib import Path

from modules.db import (
    BASE, execute, get_coupon, product, query,
)
from modules.copywriter import PLATFORMS

logger = logging.getLogger(__name__)

CHANNELS = tuple(PLATFORMS)  # Facebook, Instagram, YouTube
VIDEO_DIR = (BASE / "data" / "videos").resolve()
CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9_-]{2,19}$")

DISCOUNT_TYPES = {
    "percent": "Porcentagem (%)",
    "fixed": "Valor fixo (R$)",
    "custom": "Outro benefício (ex.: frete grátis)",
}

DEFAULT_TEMPLATE_TEXT = (
    "🎟️ {produto}\n\n"
    "🎟️ {cupom} — {desconto}!\n"
    "{link_cupom}\n"
    "{validade}\n\n"
    "💰 {preco}\n\n"
    "🛒 {link}"
)


# ----------------------------------------------------------------------------
# Cupom: formatação e validade
# ----------------------------------------------------------------------------
def normalize_code(raw):
    """Devolve (código, erro). Maiúsculas, sem espaços; 3 a 20 caracteres [A-Z0-9_-]."""
    code = re.sub(r"\s+", "", str(raw or "")).upper()
    if not CODE_RE.match(code):
        return code, "Use de 3 a 20 caracteres: letras, números, hífen ou sublinhado (sem acentos ou espaços)."
    return code, ""


def _num(value):
    value = float(value)
    return str(int(value)) if value == int(value) else f"{value:.2f}".rstrip("0").rstrip(".").replace(".", ",")


def _money(value, cents=True):
    value = float(value)
    if not cents and value == int(value):
        return f"R$ {int(value)}"
    return "R$ " + f"{value:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")


def discount_label(c):
    """Texto completo do benefício: '10% de desconto'."""
    kind = c.get("discount_type")
    if kind == "percent" and c.get("discount_value"):
        return f"{_num(c['discount_value'])}% de desconto"
    if kind == "fixed" and c.get("discount_value"):
        return f"{_money(c['discount_value'])} de desconto"
    return (c.get("discount_label") or "").strip() or "benefício exclusivo"


def discount_short(c):
    """Texto curto para o vídeo: '10% OFF'."""
    kind = c.get("discount_type")
    if kind == "percent" and c.get("discount_value"):
        return f"{_num(c['discount_value'])}% OFF"
    if kind == "fixed" and c.get("discount_value"):
        return f"{_money(c['discount_value'], cents=False)} OFF"
    # O formulário limita o benefício a 20 caracteres; nunca cortamos o texto de um cupom no meio.
    return ((c.get("discount_label") or "").strip() or "BENEFÍCIO").upper()


def validity_date(c):
    raw = (c.get("valid_until") or "").strip()
    try:
        return date.fromisoformat(raw[:10]) if raw else None
    except ValueError:
        return None


def validity_text(c):
    d = validity_date(c)
    return f"Válido até {d.strftime('%d/%m/%Y')}" if d else ""


def coupon_display_name(c):
    """Nome para interface; ID externo nunca é apresentado como código digitável."""
    if c.get("code"):
        return c["code"]
    if c.get("external_id"):
        return f"ID externo {c['external_id']}"
    return f"Cupom #{c.get('id', '?')}"


def coupon_is_usable(c, today=None):
    """(usável, motivo). Cupom inativo ou vencido não gera, aprova nem publica anúncios."""
    if not c:
        return False, "Cupom não encontrado."
    name = coupon_display_name(c)
    # Cupons sem código usam o link do próprio anúncio/produto como resgate.
    if c.get("status") != "Ativo":
        return False, f"O cupom {name} está inativo."
    d = validity_date(c)
    if d and d < (today or date.today()):
        return False, f"O cupom {name} venceu em {d.strftime('%d/%m/%Y')}."
    return True, ""


def coupon_conditions_text(c):
    parts = []
    if c.get("min_purchase"):
        parts.append(f"Compras acima de {_money(c['min_purchase'])}")
    if (c.get("conditions") or "").strip():
        parts.append(c["conditions"].strip())
    return ". ".join(parts)


# ----------------------------------------------------------------------------
# Opções de vídeo
# ----------------------------------------------------------------------------
def default_video_options(c):
    return {
        "template": "flash",
        "duration": 20,
        "badge": "CUPOM DE DESCONTO",
        "cta": "COMPRE COM DESCONTO",
        "video_text": (
            f"Use o cupom {c['code']} e ganhe {discount_label(c)}"
            if c.get("code") else f"Resgate pelo link e ganhe {discount_label(c)}"
        ),
        "show_validity": True,
        "show_min": False,
    }


def _redemption_url(prod, c):
    """Sem código digitável, o resgate acontece no mesmo link do anúncio do produto."""
    if not c.get("code"):
        return (prod or {}).get("ml_url") or ""
    return (c.get("redemption_url") or "").strip()


def video_payload(c, opts, prod=None):
    """Dados que o gerador de vídeo desenha: código, desconto, condição, selo e CTA."""
    note = []
    if opts.get("show_validity", True) and validity_date(c):
        note.append("até " + validity_date(c).strftime("%d/%m/%Y"))
    if opts.get("show_min") and c.get("min_purchase"):
        note.append("acima de " + _money(c["min_purchase"], cents=False))
    return {
        "code": c.get("code") or "RESGATE PELO LINK",
        "off": discount_short(c),
        "note": " • ".join(note),
        "badge": (opts.get("badge") or "").strip()[:28],
        "cta": (opts.get("cta") or "").strip()[:28],
        "text": " ".join(str(opts.get("video_text") or "").split())[:90],
        "redemption_url": _redemption_url(prod, c),
        "link_only": not bool(c.get("code")),
    }


# ----------------------------------------------------------------------------
# Descrições
# ----------------------------------------------------------------------------
def _fill(template, values):
    """Substitui somente as variáveis conhecidas ({produto}, {cupom}...). Chaves soltas ficam intactas."""
    def repl(match):
        return values.get(match.group(1), match.group(0))
    return re.sub(r"\{(\w+)\}", repl, template)


def _values(prod, c, include_price=True, include_link=True):
    return {
        "produto": (prod.get("title") or "").strip(),
        "cupom": f"Use o cupom {c['code']}" if c.get("code") else "Resgate pelo link",
        "link_cupom": (
            f"🔗 Link de resgate: {_redemption_url(prod, c)}"
            if _redemption_url(prod, c) else ""
        ),
        "desconto": discount_label(c),
        "validade": validity_text(c),
        "condicoes": coupon_conditions_text(c),
        "preco": ("Por " + str(prod["price"]).strip()) if include_price and prod.get("price") else "",
        # Sem código, link_cupom já aponta para o anúncio; evite repetir a mesma URL.
        "link": ((prod.get("ml_url") or "").strip()
                 if include_link and c.get("code") else ""),
    }


def ensure_coupon_in_caption(caption, c, prod=None):
    """Garante instrução de resgate correta sem confundir ID externo com código."""
    caption = (caption or "").strip()
    if c.get("code"):
        if c["code"].lower() in caption.lower():
            return caption
        line = f"🎟️ Use o cupom {c['code']} e ganhe {discount_label(c)}."
    else:
        url = _redemption_url(prod, c)
        if url and url in caption and "resgate pelo link" in caption.lower():
            return caption
        line = f"🎟️ Resgate pelo link e ganhe {discount_label(c)}."
        if url:
            line += f"\n🔗 {url}"
    return f"{caption}\n\n{line}" if caption else line


def _sentence(text):
    """Garante um ponto final sem duplicar a pontuação."""
    text = (text or "").strip()
    return text if not text or text[-1] in ".!?…" else text + "."


KNOWN_VARIABLES = ("produto", "cupom", "link_cupom", "desconto", "validade", "condicoes", "preco", "link")


def unknown_variables(template):
    """Variáveis {nome} do modelo que não existem (provável erro de digitação)."""
    return sorted({m for m in re.findall(r"\{(\w+)\}", template or "") if m not in KNOWN_VARIABLES})


def _tidy(text):
    """Remove linhas vazias repetidas deixadas por variáveis em branco."""
    text = re.sub(r"[ \t]+\n", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def template_captions(prod, c, channels, template, include_price=True, include_link=True):
    text = _tidy(_fill(template, _values(prod, c, include_price, include_link)))
    return {ch: ensure_coupon_in_caption(text, c, prod) for ch in channels}


def _hashtags(prod):
    tags, seen = [], set()
    for word in re.findall(r"\w+", f"{prod.get('category') or ''} {prod.get('title') or ''}", flags=re.UNICODE):
        w = word.lower()
        if len(w) < 4 or w in seen:
            continue
        seen.add(w)
        tags.append("#" + word.capitalize())
        if len(tags) >= 4:
            break
    return tags + ["#Cupom", "#Oferta"]


def fallback_captions(prod, c, channels, include_price=True, hashtags=True, include_link=True):
    """Descrições sem IA, usando apenas dados reais do produto e do cupom."""
    v = _values(prod, c, include_price, include_link)
    desc = " ".join((prod.get("description") or "").split())
    if len(desc) > 350:
        desc = desc[:350].rsplit(" ", 1)[0].rstrip(" .,;:-") + "…"

    benefit = (
        f"🎟️ Use o cupom {c['code']} e ganhe {v['desconto']}."
        if c.get("code") else f"🎟️ Resgate pelo link e ganhe {v['desconto']}."
    )
    redemption_url = _redemption_url(prod, c)
    coupon_link = f"🔗 Link de resgate: {redemption_url}" if redemption_url else ""
    extras = "\n".join(x for x in (v["validade"] and "⏳ " + _sentence(v["validade"]),
                                  v["condicoes"] and "ℹ️ " + _sentence(v["condicoes"])) if x)
    price = f"💰 {v['preco']}" if v["preco"] else ""
    link = f"🛒 Compre aqui: {v['link']}" if v["link"] else ""
    tags = " ".join(_hashtags(prod)) if hashtags else ""

    out = {}
    for ch in channels:
        if ch == "YouTube":
            head = (
                f"{v['produto']} | Cupom {c['code']} ({discount_short(c)})"
                if c.get("code") else f"{v['produto']} | Oferta {discount_short(c)}"
            )
        else:
            head = f"{'✨' if ch == 'Instagram' else '🛍️'} {v['produto']}"
        blocks = [head, desc, benefit, coupon_link, extras, price, link]
        if tags and ch in ("Instagram", "YouTube"):
            blocks.append(tags)
        out[ch] = _tidy("\n\n".join(b for b in blocks if b))
    return out


def generate_coupon_captions(prod, c, channels, mode="ia", guidance="", template="",
                             include_price=True, hashtags=True, include_link=True):
    """Descrições do anúncio com cupom. mode: 'ia' (Gemini/OpenRouter) ou 'modelo' (texto próprio).

    Nunca levanta erro por falha de IA: cai no texto-base do produto + cupom. Devolve (textos, aviso).
    """
    channels = [ch for ch in channels if ch in CHANNELS]
    if mode == "modelo":
        return template_captions(prod, c, channels, template or DEFAULT_TEMPLATE_TEXT, include_price, include_link), ""

    fallback = fallback_captions(prod, c, channels, include_price, hashtags, include_link)
    try:
        from modules.ai_fallback import generate_json
    except Exception:  # pragma: no cover
        return fallback, "IA indisponível; usei o texto-base."

    v = _values(prod, c, include_price, include_link)
    facts = "\n".join(f"{k}: {x}" for k, x in {
        "Produto": v["produto"],
        "Descrição do produto": " ".join((prod.get("description") or "").split())[:1500],
        "Preço": str(prod.get("price") or "") if include_price else "",
        "Categoria": prod.get("category"),
        "Cor": prod.get("color"),
        "Variações": prod.get("sizes"),
        "Link do produto": v["link"],
    }.items() if x)
    coupon_facts = "\n".join(x for x in (
        (f"Código digitável: {c['code']}" if c.get("code") else "Não existe código digitável."),
        (f"ID externo (apenas identificação, não é código): {c['external_id']}" if c.get("external_id") else ""),
        (f"Link de resgate: {_redemption_url(prod, c)}" if _redemption_url(prod, c) else ""),
        f"Benefício: {v['desconto']}",
        v["validade"] and f"Validade: {v['validade']}",
        v["condicoes"] and f"Condições: {v['condicoes']}",
    ) if x)
    prompt = f"""Você é copywriter de e-commerce no Brasil. Escreva descrições de anúncios COM CUPOM DE DESCONTO.

PRODUTO:
{facts}

CUPOM (única promoção que existe; não invente outras):
{coupon_facts}

ORIENTAÇÕES DO ANUNCIANTE (siga quando não conflitarem com as regras):
{guidance.strip() or "nenhuma"}

REGRAS:
- {"Escreva o código digitável exatamente como está: " + c['code'] + "." if c.get('code') else "Não invente código digitável. Explique que o resgate é feito abrindo o link informado; o ID externo é apenas identificação."}
- {"Inclua o link de resgate: " + _redemption_url(prod, c) if _redemption_url(prod, c) else "Não invente link de resgate."}
- Use somente dados fornecidos. Não invente material, medidas, frete, garantia, estoque, avaliações, urgência ou outros descontos.
- Não prometa preço final com desconto; cite o benefício do cupom como informado.
- {"Mencione o preço informado." if include_price else "Não mencione preço."}
- {"Inclua o link do produto no fim." if include_link else "Não inclua link."}
- {"Use hashtags específicas, sem excesso (Instagram e YouTube)." if hashtags else "Não use hashtags."}
- Facebook: anúncio claro, nome do produto no início, cupom em destaque, chamada para compra.
- Instagram: legenda envolvente, emojis moderados, cupom em destaque.
- YouTube: primeira linha é o título pesquisável (com o produto e o cupom); depois a descrição.

Responda SOMENTE com JSON válido, sem markdown, com estas chaves: {json.dumps(channels)}.
Cada valor é o texto completo do anúncio."""
    try:
        data = generate_json(prompt, temperature=0.6, timeout=90)
    except Exception as exc:
        logger.warning("IA indisponível para anúncio com cupom: %s", exc)
        return fallback, "A IA não respondeu; usei o texto-base do produto com o cupom."

    out, missing = {}, []
    for ch in channels:
        text = data.get(ch) if isinstance(data, dict) else None
        if isinstance(text, str) and text.strip():
            out[ch] = ensure_coupon_in_caption(text, c, prod)
        else:
            out[ch] = fallback[ch]
            missing.append(ch)
    return out, ("A IA não devolveu texto para: " + ", ".join(missing) + ". Usei o texto-base." if missing else "")


# ----------------------------------------------------------------------------
# Vídeo e aprovação
# ----------------------------------------------------------------------------
def parse_options(row_or_json):
    raw = row_or_json.get("video_options") if isinstance(row_or_json, dict) else row_or_json
    try:
        data = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        data = {}
    return data if isinstance(data, dict) else {}


def valid_video(value):
    if not value:
        return False
    try:
        path = Path(value).expanduser().resolve()
        return VIDEO_DIR in path.parents and path.is_file() and path.suffix.lower() == ".mp4" and path.stat().st_size > 0
    except OSError:
        return False


def group_rows(coupon_id, product_id, statuses=("Rascunho", "Agendado", "Falha")):
    marks = ",".join("?" for _ in statuses)
    return query(
        f"SELECT * FROM publications WHERE coupon_id=? AND product_id=? AND status IN ({marks}) ORDER BY id",
        (coupon_id, product_id, *statuses),
    )


def _pick_music(prod):
    """Música da biblioteca local; devolve (caminho|None, nome|aviso). Nunca bloqueia o vídeo."""
    from modules.music_library import select_music
    try:
        from modules.music_recommender import recommend_music
        rec = recommend_music(prod, duration=20, goal="Venda")
        track = select_music(rec, CHANNELS)
    except Exception as exc:
        logger.warning("Recomendação musical indisponível para cupom (%s); usando seleção padrão.", exc)
        try:
            track = select_music({}, CHANNELS)
        except Exception as exc2:
            return None, f"sem música ({exc2})"
    return track["path"], track["name"]


def generate_group_video(coupon_id, product_id):
    """Gera o MP4 do anúncio com cupom e o associa aos canais ainda não enviados.

    Usa as opções salvas no anúncio (modelo, duração, selo, chamada, texto do vídeo) e os dados
    do cupom. Devolve (caminho_do_mp4, mensagem). Levanta RuntimeError se não for possível gerar.
    """
    from modules.db import set_coupon_video
    from modules.video_generator import generate_product_video
    from modules.video_templates import TEMPLATES

    c = get_coupon(coupon_id)
    ok, reason = coupon_is_usable(c)
    if not ok:
        raise RuntimeError(reason)
    prod = product(product_id)
    if not prod:
        raise RuntimeError("Produto não encontrado para gerar o vídeo do cupom.")
    rows = group_rows(coupon_id, product_id)
    if not rows:
        raise RuntimeError("Nenhum anúncio com cupom elegível para receber o vídeo.")

    opts = {**default_video_options(c), **parse_options(rows[0])}
    template_id = opts.get("template") if opts.get("template") in TEMPLATES else "flash"
    try:
        duration = min(30, max(15, int(opts.get("duration") or 20)))
    except (TypeError, ValueError):
        duration = 20
    caption = next((str(r.get("caption") or "").strip() for r in rows if r.get("caption")), "") \
        or prod.get("title") or "Confira este produto"
    payload = video_payload(c, opts, prod)
    music_path, music_name = _pick_music(prod)

    notes = []
    try:
        path = generate_product_video(product=prod, caption=caption, duration=duration,
                                      template_id=template_id, music_path=music_path, coupon=payload)
    except Exception as exc:
        if not str(template_id).startswith("remotion_"):
            raise
        # Remotion depende de componentes externos; o ticket do cupom é garantido no modelo FFmpeg.
        logger.warning("Modelo %s falhou para o cupom %s (%s); usando flash.", template_id, coupon_id, exc)
        notes.append(f"modelo {template_id} indisponível, usei flash")
        template_id = "flash"
        path = generate_product_video(product=prod, caption=caption, duration=duration,
                                      template_id=template_id, music_path=music_path, coupon=payload)

    if not valid_video(path):
        raise RuntimeError("O gerador não produziu um MP4 válido dentro de data/videos.")
    set_coupon_video([r["id"] for r in rows], path)
    notes.insert(0, f"modelo {template_id}, {duration}s, música: {music_name}")
    return str(path), "vídeo com " + "; ".join(notes)


def send_group_to_approval(coupon_id, product_id, scheduled_at=None):
    """Envia cada anúncio com foto do produto e descrição personalizada para aprovação."""
    from modules.approval import send_for_approval
    from modules.db import set_publication_schedule

    c = get_coupon(coupon_id)
    ok, reason = coupon_is_usable(c)
    if not ok:
        return False, reason

    rows = group_rows(
        coupon_id, product_id,
        statuses=("Rascunho", "Agendado", "Falha", "Aguardando aprovação"),
    )
    pending = [
        r for r in rows
        if r["status"] != "Aguardando aprovação" or not r.get("approval_sent_at")
    ]
    if not pending:
        return False, "Nenhum canal deste anúncio está pendente de envio."

    ids = [r["id"] for r in pending]
    if scheduled_at:
        set_publication_schedule(ids, scheduled_at)

    sent_count = 0
    errors = []
    for row in pending:
        sent, message = send_for_approval(row["id"])
        if sent:
            sent_count += 1
        else:
            errors.append(message)

    if sent_count == len(pending):
        return True, f"{sent_count} anúncio(s) com foto e descrição personalizada enviado(s) para aprovação."
    if sent_count:
        return False, (
            f"{sent_count} de {len(pending)} anúncio(s) enviados para aprovação. "
            + " | ".join(errors)
        )
    return False, "Nenhum anúncio foi enviado para aprovação. " + " | ".join(errors)
