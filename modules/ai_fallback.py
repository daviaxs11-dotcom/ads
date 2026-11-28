"""Fallback automático: Gemini principal e OpenRouter alternativo."""

import json
import re
import requests

from modules.db import secret, setting


def _extract_json(content):
    content = str(content or "").strip()
    content = re.sub(r"^```(?:json)?\s*", "", content, flags=re.I)
    content = re.sub(r"\s*```$", "", content)
    return json.loads(content)


def generate_json(prompt, temperature=0.5, timeout=90, model="gemini-3.5-flash"):
    gemini_key = secret("GEMINI_API_KEY") or setting("gemini_api_key", "")
    openrouter_key = (
        secret("OPENROUTER_API_KEY")
        or setting("openrouter_api_key", "")
    )

    errors = []

    # Primeira opção: Gemini
    if gemini_key:
        try:
            url = (
                "https://generativelanguage.googleapis.com/v1beta/"
                f"models/{model}:generateContent"
            )
            response = requests.post(
                url,
                params={"key": gemini_key},
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {
                        "temperature": temperature,
                        "responseMimeType": "application/json",
                    },
                },
                timeout=timeout,
            )
            if not response.ok:
                raise RuntimeError(f"Gemini HTTP {response.status_code}")

            data = response.json()
            raw = data["candidates"][0]["content"]["parts"][0]["text"]
            return _extract_json(raw)

        except Exception as exc:
            errors.append(f"Gemini: {exc}")

    # Segunda opção: OpenRouter, com cota independente
    if openrouter_key:
        try:
            response = requests.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {openrouter_key}",
                    "Content-Type": "application/json",
                    "X-Title": "Fashion Ads Manager",
                },
                json={
                    "model": "openrouter/free",
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": temperature,
                },
                timeout=timeout,
            )
            if not response.ok:
                raise RuntimeError(f"OpenRouter HTTP {response.status_code}")

            data = response.json()
            raw = data["choices"][0]["message"]["content"]
            return _extract_json(raw)

        except Exception as exc:
            errors.append(f"OpenRouter: {exc}")

    if not gemini_key and not openrouter_key:
        raise RuntimeError(
            "Configure uma chave Gemini ou OpenRouter nas Configurações."
        )

    raise RuntimeError(
        "Nenhum provedor de IA conseguiu gerar a resposta. "
        + " | ".join(errors)
    )
