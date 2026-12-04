"""Conta Meta ativa na thread atual.

Permite publicar em várias Páginas/contas do Instagram ao mesmo tempo: cada thread define a
sua conta com `use(...)` e meta.py/facebook.py passam a usar só as credenciais dela, sem cair
nas da integração Meta 1.
"""
import contextlib
import threading

_local = threading.local()


def current():
    """Dict com meta_access_token, meta_page_id, instagram_user_id, graph_version (ou None)."""
    return getattr(_local, "account", None)


@contextlib.contextmanager
def use(account):
    previous = current()
    _local.account = dict(account) if account else None
    try:
        yield
    finally:
        _local.account = previous
