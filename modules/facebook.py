"""Compatibilidade e publicação de fotos em uma Página do Facebook via Meta Graph API."""
import mimetypes
from pathlib import Path
import requests
from modules.db import setting, secret
from modules.integrations import get_integration

TIMEOUT = 90


def _meta_config():
    return get_integration("Meta", 1) or {}


def token_source():
    if _meta_config().get("meta_access_token"):
        return 'secrets.toml ou integração Meta 1'
    if secret('META_PAGE_TOKEN'):
        return 'env'
    if setting('meta_page_token'):
        return 'db'
    return 'none'


def publish_page(caption, image_paths):
    from modules import meta_account
    acct = meta_account.current()
    if acct is not None:  # Página escolhida pela thread (publicação em vários destinos)
        token = (acct.get('meta_access_token') or '').strip()
        page_id = (acct.get('meta_page_id') or '').strip()
        version = (acct.get('graph_version') or 'v27.0').strip('/')
    else:
        cfg = _meta_config()
        token = (cfg.get('meta_access_token') or secret('META_PAGE_TOKEN') or setting('meta_page_token') or '').strip()
        page_id = (cfg.get('meta_page_id') or setting('meta_page_id') or '').strip()
        version = (cfg.get('graph_version') or setting('meta_graph_version', 'v27.0') or 'v27.0').strip('/')
    if not token or not page_id:
        raise RuntimeError('Configure o token de Página e o ID da Página em Configurações > Meta.')
    images = [Path(x) for x in (image_paths or []) if x and Path(x).is_file()]
    if not images:
        raise RuntimeError('Adicione ao menos uma imagem antes de publicar no Facebook.')
    if len(images) == 1:
        path = images[0]
        url = f'https://graph.facebook.com/{version}/{page_id}/photos'
        mime = mimetypes.guess_type(path.name)[0] or 'application/octet-stream'
        with path.open('rb') as handle:
            response = requests.post(url, data={'access_token': token, 'caption': caption, 'published': 'true'},
                                     files={'source': (path.name, handle, mime)}, timeout=TIMEOUT)
        payload = _payload(response)
        return payload.get('post_id') or payload.get('id')

    attached = []
    for path in images[:10]:
        url = f'https://graph.facebook.com/{version}/{page_id}/photos'
        mime = mimetypes.guess_type(path.name)[0] or 'application/octet-stream'
        with path.open('rb') as handle:
            response = requests.post(url, data={'access_token': token, 'published': 'false'},
                                     files={'source': (path.name, handle, mime)}, timeout=TIMEOUT)
        payload = _payload(response)
        attached.append({'media_fbid': payload['id']})
    response = requests.post(f'https://graph.facebook.com/{version}/{page_id}/feed',
                             data={'access_token': token, 'message': caption,
                                   'attached_media': __import__('json').dumps(attached)}, timeout=TIMEOUT)
    payload = _payload(response)
    return payload.get('id')


def _payload(response):
    try:
        payload = response.json()
    except ValueError:
        raise RuntimeError(f'Resposta inválida da Meta (HTTP {response.status_code}).')
    if not response.ok or payload.get('error'):
        error = payload.get('error', {})
        raise RuntimeError(error.get('message') or f'Erro Meta HTTP {response.status_code}: {payload}')
    return payload

