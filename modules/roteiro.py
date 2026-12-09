"""Roteiro do anúncio, sempre válido.

Fluxo: Qwen (Ollama) escreve o roteiro -> a resposta é extraída e validada cena por cena -> o que vier
quebrado, vazio, com texto de exemplo ou com números que não existem no produto é trocado por um texto
local, montado só com os dados reais do produto. Se o Ollama estiver desligado, o roteiro local vale para
tudo. Resultado: o renderizador nunca recebe um roteiro inutilizável e ninguém precisa corrigir à mão.
"""
from __future__ import annotations

import json
import re
from typing import Callable

from engine.themes import normalize

LIMITE_TEXTO = 52          # caracteres por cena (cabe em 2-3 linhas no formato vertical)
CTA_PADRAO = "Compre agora"

_PLACEHOLDERS = {normalize(p) for p in (
    "texto curto", "benefício confirmado", "beneficio confirmado", "preço e chamada", "preco e chamada",
    "instrução visual simples", "chamada curta", "legenda curta", "abertura", "apresentar o produto",
    "encerrar e vender", "nicho", "público em poucas palavras", "...", "-", "n/a")}
_GENERICOS = {"perfume", "kit", "produto", "novo", "original", "oferta", "promocao", "promoção"}
_RESTRICOES_BASE = ("Escreva em português do Brasil. Cada on_screen_text com no máximo 7 palavras. "
                    "Use apenas características que aparecem na descrição; não invente números, selos nem promessas. ")
_RESTRICOES = _RESTRICOES_BASE + "Não coloque o preço nas cenas 1 e 2."
# price_first: o preço é desenhado à parte (sprite) já na abertura; o texto das cenas continua sem preço
_RESTRICOES_PRECO_ABERTURA = _RESTRICOES_BASE + "Não escreva o preço nos textos das cenas: ele é exibido à parte, já na abertura."



# --------------------------------------------------------------------------------------
# Utilidades de texto
# --------------------------------------------------------------------------------------
def _limpa(txt) -> str:
    return " ".join(str(txt or "").split())


_SOLTAS = {"de", "da", "do", "das", "dos", "em", "na", "no", "nas", "nos", "e", "a", "o", "as", "os", "um",
           "uma", "para", "por", "com", "que", "ao", "à", "ou", "pra"}


def _corta(txt: str, limite: int = LIMITE_TEXTO) -> str:
    """Corta em palavra inteira e nunca deixa o texto terminar em 'de', 'em', 'e'... (frase pela metade)."""
    txt = _limpa(txt)
    if len(txt) <= limite:
        return txt
    # prefere cortar numa vírgula se ela deixar pelo menos metade do espaço aproveitado
    virg = txt[:limite].rfind(",")
    if virg >= limite * 0.5:
        return txt[:virg].rstrip(" ,;:-–—")
    corte = txt[:limite].rsplit(" ", 1)[0] or txt[:limite]
    palavras = corte.split()
    while len(palavras) > 1 and normalize(palavras[-1].strip(",;:")) in _SOLTAS:
        palavras.pop()
    return " ".join(palavras).rstrip(" ,;:-–—")


def _multilinha(txt) -> str:
    return "\n".join(" ".join(l.split()) for l in str(txt or "").splitlines() if l.strip())


def _capitaliza(txt: str) -> str:
    txt = _limpa(txt)
    return txt[:1].upper() + txt[1:] if txt else txt


def _eh_placeholder(txt: str) -> bool:
    n = normalize(_limpa(txt))
    return (not n) or n in _PLACEHOLDERS


def _numeros(txt: str) -> set[str]:
    return set(re.findall(r"\d+(?:[.,]\d+)?", str(txt or "")))


def extrair_json(texto: str) -> dict | None:
    """Pega o primeiro objeto JSON de uma resposta de LLM (com cerca ```json, <think>, vírgula sobrando)."""
    if not texto:
        return None
    texto = re.sub(r"<think>.*?</think>", "", texto, flags=re.S | re.I)
    texto = re.sub(r"```(?:json)?", "", texto)
    ini, fim = texto.find("{"), texto.rfind("}")
    if ini < 0 or fim <= ini:
        return None
    bruto = texto[ini:fim + 1]
    for tentativa in (bruto, re.sub(r",\s*([}\]])", r"\1", bruto)):
        try:
            dados = json.loads(tentativa)
            return dados if isinstance(dados, dict) else None
        except json.JSONDecodeError:
            continue
    return None


# --------------------------------------------------------------------------------------
# Roteiro local (sem IA), só com dados reais do produto
# --------------------------------------------------------------------------------------
def nome_curto(nome: str) -> str:
    """'Perfume Nautica Voyage Eau De Toilette Masculino 100ml' -> 'Nautica Voyage 100ml'."""
    nome = _limpa(nome)
    vol = re.search(r"\b\d+(?:[.,]\d+)?\s?(?:ml|l|g|kg|mg|w|v|gb|tb|cm|mm|un)\b", nome, re.I)
    palavras = [p for p in re.split(r"\s+", nome) if p]
    while len(palavras) > 1 and normalize(palavras[0]) in _GENERICOS and \
            (len(palavras) > 2 or len(palavras[1]) >= 4):
        palavras.pop(0)
    cortes = {"eau", "masculino", "feminino", "com", "para", "kit", "unissex", "infantil", "cor", "preto",
              "branco", "azul"}
    base = []
    for p in palavras:
        if normalize(p) in cortes and base:
            break
        if vol and p.lower() == vol.group(0).replace(" ", "").lower():
            break
        base.append(p)
        if len(base) == 4:
            break
    while len(base) > 1 and normalize(base[-1]) in _SOLTAS:
        base.pop()
    saida = " ".join(base) or nome
    if vol:
        v = vol.group(0).replace(" ", "")
        if v.lower() not in saida.lower():
            saida += " " + v
    return _corta(saida, 34)


def _frases(descricao: str) -> list[str]:
    out = []
    for linha in re.split(r"[\n\r]+", descricao or ""):
        linha = _limpa(linha)
        if not linha or linha.startswith(("-", "•", "*")) or ":" in linha[:24]:
            continue                       # itens de ficha técnica ("Marca: X") não viram frase de venda
        for f in re.split(r"(?<=[.!?])\s+", linha):
            f = _limpa(f)
            if len(f.split()) >= 4:
                out.append(f)
    return out


def _nucleo(frase: str) -> str:
    return _capitaliza(_corta(_nucleo_cru(frase)))


def _nucleo_cru(frase: str) -> str:
    """Tira o miolo vendedor de uma frase: 'O X é uma fragrância fresca, ideal para...' -> 'fragrância fresca'."""
    f = frase.rstrip(".!? ")
    m = re.search(r"\bbusca(?:m)? (.+?)(?:\s+(?:em|numa?|com|que)\s|$)", f, re.I)
    if m:
        f = m.group(1)
    else:
        m = re.search(r"\s(?:é|são)\s+(?:uma?\s+|o\s+|a\s+)?(.+)$", f, re.I)
        if m:
            f = m.group(1)
        f = re.split(r",\s*(?:ideal|perfeit|para|que|com)\b|\s+que\s", f, maxsplit=1, flags=re.I)[0]
    return _limpa(f)


def _semelhante_ao_nome(frase: str, nome: str) -> bool:
    a, b = set(normalize(frase).split()), set(normalize(nome).split())
    return bool(a) and len(a & b) / len(a) > 0.6


def duracoes(total: int | float) -> list[float]:
    """Três cenas que somam exatamente `total` (abertura, produto, fechamento com preço)."""
    total = float(total)
    a, b = round(total * 0.30, 1), round(total * 0.36, 1)
    return [a, b, round(total - a - b, 1)]


def roteiro_local(produto: dict, duracao: int, cta: str = CTA_PADRAO) -> dict:
    nome = _limpa(produto.get("name"))
    curto = nome_curto(nome) or "Seu produto"
    frases = [f for f in _frases(produto.get("description", "")) if not _semelhante_ao_nome(f, nome)]
    todos = [_nucleo(f) for f in frases]
    todos = [n for n in todos if len(n.split()) >= 2]
    # prefere o que coube inteiro (sem corte); o que precisou ser cortado fica de reserva
    inteiros = [n for n, f in zip(todos, frases) if n and len(_nucleo_cru(f)) <= LIMITE_TEXTO]
    nucleos = inteiros + [n for n in todos if n not in inteiros]
    t1 = nucleos[0] if nucleos else curto
    t2 = nucleos[1] if len(nucleos) > 1 else ""        # sem 2º benefício real: cena só com o produto, sem inventar
    if t2 and normalize(t2) == normalize(t1):
        t2 = ""
    t3 = curto
    d = duracoes(duracao)
    hashtags = [f"#{re.sub(r'[^a-z0-9]', '', normalize(p))}" for p in curto.split()
                if len(re.sub(r"[^a-z0-9]", "", normalize(p))) >= 4][:5]
    return dict(
        product_niche="", creative_concept=t1, visual_direction="", color_palette=[],
        call_to_action=cta, total_duration_seconds=int(duracao),
        scenes=[dict(duration_seconds=d[0], purpose="abertura", on_screen_text=t1),
                dict(duration_seconds=d[1], purpose="apresentar o produto", on_screen_text=t2),
                dict(duration_seconds=d[2], purpose="encerrar e vender", on_screen_text=t3)],
        social_caption=_legenda(nome or curto, t1, produto.get("price", ""), cta), hashtags=hashtags,
    )


def _legenda(nome: str, beneficio: str, preco: str, cta: str) -> str:
    partes = [_limpa(nome)]
    if _limpa(beneficio) and normalize(_limpa(beneficio)) not in normalize(nome):
        partes.append(_limpa(beneficio))
    if _limpa(preco):
        partes.append(f"Por {_limpa(preco)}")
    partes.append(cta)
    return "\n".join(p for p in partes if p)


# --------------------------------------------------------------------------------------
# Validação do roteiro (da IA ou de qualquer origem)
# --------------------------------------------------------------------------------------
def validar_e_reparar(campanha: dict | None, produto: dict, duracao: int) -> tuple[dict, list[str]]:
    """Devolve (roteiro garantidamente utilizável, avisos do que foi trocado)."""
    avisos: list[str] = []
    base = roteiro_local(produto, duracao)
    if not isinstance(campanha, dict):
        return base, ["O roteiro da IA veio vazio; usei o roteiro local."]
    permitidos = _numeros(" ".join(str(produto.get(k, "")) for k in ("name", "description", "price")))
    saida = dict(base)
    for k in ("product_niche", "creative_concept", "visual_direction"):
        v = _limpa(campanha.get(k))
        if v and not _eh_placeholder(v):
            saida[k] = v
    paleta = campanha.get("color_palette")
    if isinstance(paleta, list):
        saida["color_palette"] = [p for p in paleta if isinstance(p, (str, dict))][:6]
    cta = _limpa(campanha.get("call_to_action"))
    saida["call_to_action"] = _corta(cta, 28) if cta and not _eh_placeholder(cta) else CTA_PADRAO
    cenas_ia = [c for c in (campanha.get("scenes") or []) if isinstance(c, dict)]
    cenas = []
    for i, local in enumerate(base["scenes"]):
        texto = _limpa(cenas_ia[i].get("on_screen_text")) if i < len(cenas_ia) else ""
        motivo = ""
        if _eh_placeholder(texto):
            motivo = "vazio ou texto de exemplo"
        elif len(texto) > LIMITE_TEXTO + 14:
            texto = _corta(texto, LIMITE_TEXTO)
        elif i < 2 and re.search(r"R\$|\d+[.,]\d{2}\b", texto) and produto.get("price"):
            motivo = "preço fora da cena final"
        if not motivo and _numeros(texto) - permitidos:
            motivo = "número que não consta no produto"
        if motivo:
            if texto:
                avisos.append(f"Cena {i + 1}: texto da IA trocado ({motivo}).")
            texto = local["on_screen_text"]
        cenas.append(dict(duration_seconds=local["duration_seconds"], purpose=local["purpose"],
                          on_screen_text=texto))
    saida["scenes"] = cenas
    legenda = _multilinha(campanha.get("social_caption"))
    saida["social_caption"] = (legenda if legenda and not _eh_placeholder(legenda) and
                               not (_numeros(legenda) - permitidos) else
                               _legenda(produto.get("name", ""), cenas[0]["on_screen_text"],
                                        produto.get("price", ""), saida["call_to_action"]))
    return saida, avisos


# --------------------------------------------------------------------------------------
# Roteiro com IA (Qwen via Ollama)
# --------------------------------------------------------------------------------------
def gerar_roteiro(produto: dict, duracao: int, formato: str = "Vertical 9:16", usar_ia: bool = True,
                  modelo: str = "", tentativas: int = 2,
                  log: Callable[[str], None] | None = None,
                  price_first: bool = False) -> tuple[dict, str, list[str]]:
    """Devolve (roteiro, origem 'qwen'|'local', avisos). Nunca levanta erro por falha da IA.

    price_first=True marca o roteiro (`price_first`) para o renderizador mostrar o preço já na cena 1.
    """
    avisos: list[str] = []
    prod = dict(produto)
    prod["description"] = _limpa(prod.get("description", ""))[:900]      # contexto do Qwen é curto (2048)
    if usar_ia:
        try:
            from ai import ollama_client
            from ai.prompt_engine import director_prompt
            from config import OLLAMA_MODEL
            modelos = ollama_client.list_models()
            escolhido = modelo or next((m for m in modelos if m == OLLAMA_MODEL),
                                       next((m for m in modelos if "qwen" in m.lower()), ""))
            if not escolhido:
                avisos.append("Ollama está ativo, mas sem modelo Qwen instalado; usei o roteiro local.")
            else:
                prompt = director_prompt(prod, duracao, formato,
                                         _RESTRICOES_PRECO_ABERTURA if price_first else _RESTRICOES)
                for n in range(1, tentativas + 1):
                    if log:
                        log(f"Qwen escrevendo o roteiro (tentativa {n}/{tentativas})...")
                    dados = extrair_json(ollama_client.generate(escolhido, prompt))
                    if dados and dados.get("scenes"):
                        roteiro, av = validar_e_reparar(dados, produto, duracao)
                        roteiro["price_first"] = bool(price_first)
                        return roteiro, "qwen", avisos + av
                    avisos.append(f"Tentativa {n}: o Qwen não devolveu um JSON válido.")
        except Exception as e:                     # Ollama desligado, rede, timeout etc.
            avisos.append(f"Ollama indisponível ({e.__class__.__name__}); usei o roteiro local.")
    roteiro, av = validar_e_reparar(roteiro_local(produto, duracao), produto, duracao)
    roteiro["price_first"] = bool(price_first)
    return roteiro, "local", avisos + av
