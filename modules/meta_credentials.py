"""Validação de credenciais Meta Graph API em modo somente leitura."""
from __future__ import annotations

import requests


class MetaCredentialsError(RuntimeError):
    """Erro legível retornado durante a validação de credenciais."""


def _graph_get(version: str, path: str, token: str, params: dict | None = None) -> dict:
    version = (version or "v27.0").strip("/")
    query = dict(params or {})
    query["access_token"] = token
    url = f"https://graph.facebook.com/{version}/{path.lstrip('/')}"
    try:
        response = requests.get(url, params=query, timeout=30)
        data = response.json()
    except requests.RequestException as exc:
        raise MetaCredentialsError(f"Não foi possível acessar a Meta: {exc}") from exc
    except ValueError as exc:
        raise MetaCredentialsError("A Meta retornou uma resposta que não é JSON válido.") from exc

    if response.status_code >= 400 or "error" in data:
        error = data.get("error") or {}
        message = error.get("message") or f"Erro HTTP {response.status_code}"
        raise MetaCredentialsError(message)
    return data


def test_page_credentials(page_token: str, page_id: str, instagram_id: str = "",
                          graph_version: str = "v27.0") -> dict:
    """Valida o token de Página e, se informado, a conta profissional do Instagram."""
    token = (page_token or "").strip()
    page_id = (page_id or "").strip()
    if not token:
        raise MetaCredentialsError("Token de acesso da Página não configurado.")
    if not page_id:
        raise MetaCredentialsError("Informe o ID da Página do Facebook.")

    page = _graph_get(
        graph_version, page_id, token,
        {"fields": "id,name,instagram_business_account"},
    )
    result = {
        "page": {"id": page.get("id"), "name": page.get("name")},
        "instagram": None,
        "instagram_linked_id": (page.get("instagram_business_account") or {}).get("id"),
    }

    if instagram_id:
        ig = _graph_get(
            graph_version, instagram_id.strip(), token,
            {"fields": "id,username"},
        )
        result["instagram"] = {
            "id": ig.get("id"),
            "username": ig.get("username"),
        }
        linked_id = result["instagram_linked_id"]
        result["instagram"]["matches_page_link"] = (
            str(linked_id) == str(ig.get("id")) if linked_id else None
        )
    return result


def test_user_credentials(user_token: str, graph_version: str = "v27.0") -> dict:
    """Valida token de usuário e retorna permissões/páginas sem expor tokens de Página."""
    token = (user_token or "").strip()
    if not token:
        raise MetaCredentialsError("Informe um token de usuário.")
    me = _graph_get(graph_version, "me", token, {"fields": "id,name"})
    permissions = _graph_get(graph_version, "me/permissions", token).get("data", [])
    raw_pages = _graph_get(
        graph_version, "me/accounts", token,
        {"fields": "id,name,category,tasks,instagram_business_account"},
    ).get("data", [])

    pages = []
    for item in raw_pages:
        linked_ig = item.get("instagram_business_account") or {}
        pages.append({
            "id": item.get("id"),
            "name": item.get("name"),
            "category": item.get("category"),
            "tasks": item.get("tasks", []),
            "instagram_business_account": linked_ig or None,
        })
    return {
        "user": {"id": me.get("id"), "name": me.get("name")},
        "permissions": permissions,
        "pages": pages,
    }
