"""Leitura centralizada e segura de credenciais em .streamlit/secrets.toml.

Formato recomendado: [meta_1] ... [meta_5]. O arquivo é lido diretamente
para também funcionar nos workers e scripts fora do processo Streamlit.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

BASE = Path(__file__).resolve().parents[1]
SECRETS_PATH = BASE / ".streamlit" / "secrets.toml"


def _read_toml() -> dict[str, Any]:
    if not SECRETS_PATH.is_file():
        return {}
    try:
        import tomllib
        with SECRETS_PATH.open("rb") as handle:
            data = tomllib.load(handle)
        return data if isinstance(data, dict) else {}
    except Exception as exc:
        raise RuntimeError(
            f"Não foi possível ler {SECRETS_PATH}: verifique a sintaxe TOML."
        ) from exc


def _section(data: dict, slot: int) -> dict:
    # Aceita os dois formatos para facilitar migração/compatibilidade.
    for key in (f"meta_{int(slot)}", f"Meta {int(slot)}", f"META_{int(slot)}"):
        value = data.get(key)
        if isinstance(value, dict):
            return value
    meta = data.get("meta")
    if isinstance(meta, dict):
        value = meta.get(str(int(slot))) or meta.get(f"slot_{int(slot)}")
        if isinstance(value, dict):
            return value
    return {}


def get_meta_secrets(slot: int = 1) -> dict:
    """Retorna somente os campos Meta normalizados, nunca imprime valores."""
    raw = _section(_read_toml(), slot)
    aliases = {
        "meta_access_token": ("access_token", "meta_access_token", "token"),
        "meta_page_id": ("facebook_page_id", "page_id", "meta_page_id"),
        "instagram_user_id": ("instagram_user_id", "instagram_id", "ig_user_id"),
        "graph_version": ("graph_version", "version"),
    }
    result = {}
    for target, names in aliases.items():
        for name in names:
            value = raw.get(name)
            if value is not None and str(value).strip():
                result[target] = str(value).strip()
                break
    return result
