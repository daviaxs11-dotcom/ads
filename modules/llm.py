"""Camada única de IA de texto: Ollama (local), Gemini e OpenRouter.

Tudo que gera texto/JSON no projeto passa por aqui, para que o provedor
escolhido em Configurações seja respeitado em todos os módulos.
"""
import json
import os
import re

import requests

from modules.db import secret, setting

DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
DEFAULT_OLLAMA_MODEL = "llama3.2:3b"
GEMINI_MODEL = "gemini-3.5-flash"
PROVIDERS = ("ollama", "gemini")


class LLMError(RuntimeError):
    """Erro com mensagem pronta para mostrar ao usuário.

    retryable=True indica resposta ruim do modelo (vale tentar de novo);
    False indica problema de ambiente (Ollama desligado, modelo ausente...).
    """

    def __init__(self, message, retryable=False):
        super().__init__(message)
        self.retryable = retryable


# ----------------------------------------------------------------- utilidades
def gemini_key():
    return secret("GEMINI_API_KEY") or setting("gemini_api_key", "")


def openrouter_key():
    return secret("OPENROUTER_API_KEY") or setting("openrouter_api_key", "")


def default_provider():
    p = (setting("ai_provider", "") or "").strip().lower()
    return p if p in PROVIDERS else "ollama"


def parse_json_loose(raw):
    """Lê JSON mesmo com ```json, texto antes/depois ou blocos <think>."""
    raw = str(raw or "").strip()
    raw = re.sub(r"<think>.*?</think>", "", raw, flags=re.S | re.I).strip()
    raw = re.sub(r"^```(?:json)?\s*", "", raw, flags=re.I)
    raw = re.sub(r"\s*```$", "", raw)
    try:
        return json.loads(raw)
    except ValueError:
        start, end = raw.find("{"), raw.rfind("}")
        if start != -1 and end > start:
            return json.loads(raw[start:end + 1])
        raise


# --------------------------------------------------------------------- Ollama
def ollama_url():
    url = (setting("ollama_url", "") or os.environ.get("OLLAMA_HOST", "") or DEFAULT_OLLAMA_URL).strip()
    if not url.startswith(("http://", "https://")):
        url = "http://" + url  # OLLAMA_HOST costuma vir só como host:porta
    return url.rstrip("/")


def ollama_model():
    return (setting("ollama_model", "") or DEFAULT_OLLAMA_MODEL).strip()


def _session():
    # Ignora HTTP_PROXY/HTTPS_PROXY do sistema: o Ollama é local e um proxy
    # corporativo/VPN costuma quebrar chamadas para localhost.
    s = requests.Session()
    s.trust_env = False
    return s


def _candidate_urls(url):
    """localhost pode resolver para ::1 (IPv6) enquanto o Ollama escuta em 127.0.0.1."""
    urls = [url]
    if "localhost" in url:
        urls.append(url.replace("localhost", "127.0.0.1"))
    return urls


def ollama_models(url=None, timeout=5):
    """Lista os modelos instalados. Levanta LLMError se não conseguir conectar."""
    last = None
    for u in _candidate_urls(url or ollama_url()):
        try:
            r = _session().get(u + "/api/tags", timeout=timeout)
            r.raise_for_status()
            return [m.get("name", "") for m in r.json().get("models", []) if m.get("name")], u
        except requests.RequestException as exc:
            last = exc
    raise LLMError(
        f"Não foi possível conectar ao Ollama em {url or ollama_url()} ({type(last).__name__}). "
        "Abra o aplicativo Ollama ou rode 'ollama serve' e confira o endereço em Configurações."
    )


def _resolve_model(wanted, installed):
    """'llama3.2' e 'llama3.2:3b' são tratados como o mesmo modelo quando só há um."""
    if wanted in installed:
        return wanted
    base = wanted.split(":")[0]
    matches = [m for m in installed if m == base or m.startswith(base + ":")]
    if len(matches) == 1 or (matches and ":" not in wanted):
        return matches[0]
    return None


def ollama_json(prompt, temperature=0.5, timeout=300, schema=None, max_tokens=2048):
    """Pede JSON ao Ollama. `schema` (JSON Schema) força o formato quando suportado."""
    installed, url = ollama_models()
    wanted = ollama_model()
    model = _resolve_model(wanted, installed)
    if not model:
        have = ", ".join(installed) or "nenhum modelo instalado"
        raise LLMError(
            f'O modelo "{wanted}" não está instalado no Ollama (instalados: {have}). '
            f"Rode: ollama pull {wanted}"
        )

    # Modelos com "raciocínio" (qwen3, deepseek-r1, gpt-oss...) gastam os tokens pensando e podem
    # devolver a resposta vazia ou cortada. Desligamos o raciocínio: para anúncios não é necessário.
    thinking_family = bool(re.search(r"qwen3|deepseek-r1|gpt-oss|magistral|phi4-reasoning", model, re.I))
    prompt_text = prompt + ("\n/no_think" if "qwen3" in model.lower() else "")

    def call(fmt, use_think_flag=True):
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": prompt_text}],
            "stream": False,
            "format": fmt,
            "keep_alive": "10m",
            "options": {
                "temperature": temperature,
                "num_ctx": 8192,  # o padrão (2048) corta prompts longos
                "num_predict": max(max_tokens, 4096) if thinking_family else max_tokens,
            },
        }
        if use_think_flag:
            payload["think"] = False
        return _session().post(url + "/api/chat", json=payload, timeout=timeout)

    def error_text(resp):
        try:
            return str(resp.json().get("error", resp.text))
        except ValueError:
            return resp.text

    try:
        fmt = schema if schema else "json"
        use_think = True
        r = call(fmt, use_think)
        for _ in range(2):  # no máximo duas adaptações: sem "think" e/ou sem schema
            if r.status_code != 400:
                break
            msg = error_text(r).lower()
            if use_think and "think" in msg:
                use_think = False  # Ollama/modelo sem suporte ao parâmetro
            elif fmt != "json":
                fmt = "json"  # Ollama antigo: sem suporte a schema
            else:
                break
            r = call(fmt, use_think)
    except requests.Timeout:
        raise LLMError(
            "O Ollama demorou demais para responder. Na primeira chamada o modelo precisa "
            "ser carregado na memória; tente de novo ou use um modelo menor."
        )
    except requests.RequestException as exc:
        raise LLMError(f"Falha na chamada ao Ollama: {exc}")

    if not r.ok:
        try:
            detail = r.json().get("error", r.text)
        except ValueError:
            detail = r.text
        raise LLMError(f"Ollama respondeu HTTP {r.status_code}: {detail}")

    try:
        message = r.json()["message"]
        content = message.get("content") or ""
        if not content.strip():
            hint = " (o modelo só devolveu o raciocínio interno)" if message.get("thinking") else ""
            raise LLMError("O Ollama devolveu uma resposta vazia" + hint + ".", retryable=True)
        return parse_json_loose(content)
    except (ValueError, KeyError, TypeError) as exc:
        raise LLMError(f"O Ollama devolveu uma resposta que não é JSON válido ({exc}).", retryable=True)


# ------------------------------------------------------------ Gemini/OpenRouter
def gemini_json(prompt, temperature=0.5, timeout=90, model=GEMINI_MODEL, parts=None):
    key = gemini_key()
    if not key:
        raise LLMError("Chave GEMINI_API_KEY não configurada.")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    try:
        r = requests.post(
            url, params={"key": key},
            json={
                "contents": [{"parts": parts or [{"text": prompt}]}],
                "generationConfig": {"temperature": temperature, "responseMimeType": "application/json"},
            },
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise LLMError(f"Falha na chamada ao Gemini: {exc}")
    if not r.ok:
        try:
            detail = r.json().get("error", {}).get("message", r.text)
        except ValueError:
            detail = r.text
        raise LLMError(f"Gemini HTTP {r.status_code}: {detail}")
    try:
        return parse_json_loose(r.json()["candidates"][0]["content"]["parts"][0]["text"])
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise LLMError(f"Resposta inválida do Gemini ({exc}).")


def openrouter_json(prompt, temperature=0.5, timeout=90):
    key = openrouter_key()
    if not key:
        raise LLMError("Chave OPENROUTER_API_KEY não configurada.")
    try:
        r = requests.post(
            "https://openrouter.ai/api/v1/chat/completions",
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                     "X-Title": "Fashion Ads Manager"},
            json={"model": "openrouter/free", "messages": [{"role": "user", "content": prompt}],
                  "temperature": temperature},
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise LLMError(f"Falha na chamada ao OpenRouter: {exc}")
    if not r.ok:
        raise LLMError(f"OpenRouter HTTP {r.status_code}")
    try:
        return parse_json_loose(r.json()["choices"][0]["message"]["content"])
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise LLMError(f"Resposta inválida do OpenRouter ({exc}).")


def generate_json(prompt, temperature=0.5, timeout=90, model=GEMINI_MODEL, schema=None):
    """Tenta o provedor padrão e, se falhar, os demais. Levanta LLMError se todos falharem."""
    order = ["ollama", "gemini", "openrouter"] if default_provider() == "ollama" \
        else ["gemini", "openrouter", "ollama"]
    errors = []
    for name in order:
        try:
            if name == "ollama":
                return ollama_json(prompt, temperature, max(timeout, 300), schema)
            if name == "gemini":
                if not gemini_key():
                    continue
                return gemini_json(prompt, temperature, timeout, model)
            if name == "openrouter":
                if not openrouter_key():
                    continue
                return openrouter_json(prompt, temperature, timeout)
        except LLMError as exc:
            errors.append(f"{name.capitalize()}: {exc}")
    raise LLMError("Nenhum provedor de IA conseguiu responder. " + " | ".join(errors))
