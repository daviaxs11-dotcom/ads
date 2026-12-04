"""Publicação no Facebook Pages e Instagram Professional via Meta Graph API."""
import hashlib
import shutil
from pathlib import Path
from urllib.parse import quote

import requests
import time

from modules.db import setting, secret
from modules.integrations import get_integration
from modules.db import BASE

TIMEOUT = 90


def _config():
    return get_integration("Meta", 1) or {}


def _token():
    cfg = _config()
    return (cfg.get("meta_access_token") or secret('META_PAGE_TOKEN') or setting('meta_page_token') or '').strip()


def _page_id():
    return (_config().get("meta_page_id") or setting('meta_page_id') or '').strip()


def _instagram_id():
    return (_config().get("instagram_user_id") or setting('meta_ig_user_id') or '').strip()


def _version():
    cfg = _config()
    return (cfg.get("graph_version") or setting('meta_graph_version', 'v27.0') or 'v27.0').strip('/')


def _check(response):
    try:
        data = response.json()
    except ValueError:
        raise RuntimeError(f'Resposta inválida da Meta (HTTP {response.status_code}).')
    if not response.ok or 'error' in data:
        err = data.get('error', {})
        raise RuntimeError(err.get('message') or str(data))
    return data



def _wait_for_media(creation_id, token, max_wait=180):
    """Aguarda a Meta concluir o processamento do contêiner."""
    url = f'https://graph.facebook.com/{_version()}/{creation_id}'
    deadline = time.monotonic() + max_wait

    while time.monotonic() < deadline:
        data = _check(requests.get(
            url,
            params={
                'fields': 'status_code,status',
                'access_token': token,
            },
            timeout=TIMEOUT,
        ))

        status = data.get('status_code')

        if status == 'FINISHED':
            return data

        if status in ('ERROR', 'EXPIRED'):
            raise RuntimeError(
                f'A Meta não conseguiu processar a mídia: '
                f'{status} - {data.get("status", "sem detalhes")}'
            )

        if not status:
            raise RuntimeError(
                f'A Meta não retornou status de processamento da mídia: {data}'
            )

        time.sleep(3)

    raise RuntimeError(
        f'Tempo esgotado aguardando o processamento da mídia {creation_id}.'
    )

def test_connection():
    token = _token()
    page_id = _page_id()
    if not token or not page_id:
        raise RuntimeError('Informe o token de Página e o ID da Página.')
    url = f'https://graph.facebook.com/{_version()}/{page_id}'
    data = _check(requests.get(url, params={'fields': 'id,name', 'access_token': token}, timeout=TIMEOUT))
    return data


def publish_page(caption, image_paths):
    # Mantém a implementação existente, com upload multipart local.
    from modules.facebook import publish_page as _publish
    return _publish(caption, image_paths)


def _public_image_url(image_path, product_id):
    """Copia a mídia para static e devolve URL pública HTTPS para a Meta buscar."""
    base_url = (setting('meta_public_base_url') or '').strip().rstrip('/')
    if not base_url.startswith('https://'):
        raise RuntimeError('Instagram exige URL pública HTTPS para buscar as fotos. Configure a URL pública HTTPS do Vitrine Ads Manager em Configurações > Meta.')
    src = Path(image_path)
    if not src.is_file():
        raise RuntimeError(f'Imagem não encontrada: {src.name}')
    ext = src.suffix.lower() or '.jpg'
    digest = hashlib.sha256(f'{product_id}:{src.resolve()}:{src.stat().st_mtime_ns}'.encode()).hexdigest()[:20]
    folder = BASE / 'static' / 'fashion_ads'
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f'{digest}{ext}'
    if not target.exists():
        shutil.copy2(src, target)
    return f'{base_url}/static/fashion_ads/{quote(target.name)}'


def publish_instagram(caption, image_paths, product_id=None):
    token = _token()
    ig_id = _instagram_id()
    if not token or not ig_id:
        raise RuntimeError('Configure o token Meta e o ID da conta profissional do Instagram.')
    images = [Path(x) for x in image_paths if x and Path(x).is_file()][:10]
    if not images:
        raise RuntimeError('O Instagram exige pelo menos uma imagem para esta publicação.')
    urls = [_public_image_url(x, product_id or 0) for x in images]
    base = f'https://graph.facebook.com/{_version()}/{ig_id}'
    if len(urls) == 1:
        container = _check(requests.post(base + '/media', data={
            'image_url': urls[0], 'caption': caption, 'access_token': token,
        }, timeout=TIMEOUT))
    else:
        children = []
        for url in urls:
            child = _check(requests.post(base + '/media', data={
                'image_url': url, 'is_carousel_item': 'true', 'access_token': token,
            }, timeout=TIMEOUT))
            _wait_for_media(child['id'], token)
            children.append(child['id'])
        container = _check(requests.post(base + '/media', data={
            'media_type': 'CAROUSEL', 'children': ','.join(children),
            'caption': caption, 'access_token': token,
        }, timeout=TIMEOUT))
    creation_id = container.get('id')
    if not creation_id:
        raise RuntimeError('A Meta não retornou o ID do conteúdo preparado para o Instagram.')

    _wait_for_media(creation_id, token)

    published = _check(requests.post(base + '/media_publish', data={
        'creation_id': creation_id, 'access_token': token,
    }, timeout=TIMEOUT))
    return published.get('id')


def publish_page_video(caption, video_path):
    """Publica um MP4 na Página do Facebook (upload multipart direto)."""
    token = _token()
    page_id = _page_id()
    if not token or not page_id:
        raise RuntimeError('Configure o token de Página e o ID da Página em Configurações > Meta.')
    path = Path(video_path)
    if not path.is_file() or path.suffix.lower() != '.mp4':
        raise RuntimeError('Vídeo MP4 não encontrado para publicar no Facebook.')
    url = f'https://graph.facebook.com/{_version()}/{page_id}/videos'
    with path.open('rb') as handle:
        data = _check(requests.post(
            url, data={'access_token': token, 'description': caption, 'published': 'true'},
            files={'source': (path.name, handle, 'video/mp4')}, timeout=600))
    return data.get('post_id') or data.get('id')


def publish_instagram_reel(caption, video_path, product_id=None):
    """Publica um MP4 como Reel. A Meta precisa buscar o vídeo por URL pública HTTPS."""
    token = _token()
    ig_id = _instagram_id()
    if not token or not ig_id:
        raise RuntimeError('Configure o token Meta e o ID da conta profissional do Instagram.')
    video_url = _public_image_url(video_path, product_id or 0)
    base = f'https://graph.facebook.com/{_version()}/{ig_id}'
    container = _check(requests.post(base + '/media', data={
        'media_type': 'REELS', 'video_url': video_url, 'caption': caption,
        'access_token': token,
    }, timeout=TIMEOUT))
    creation_id = container.get('id')
    if not creation_id:
        raise RuntimeError('A Meta não retornou o ID do Reel preparado.')
    _wait_for_media(creation_id, token, max_wait=600)
    published = _check(requests.post(base + '/media_publish', data={
        'creation_id': creation_id, 'access_token': token,
    }, timeout=TIMEOUT))
    return published.get('id')
