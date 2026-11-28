"""Servidor HTTP simples para expor as imagens públicas copiadas para static/fashion_ads."""
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import os

BASE = Path(__file__).resolve().parents[1]
STATIC = BASE / 'static'


class Handler(SimpleHTTPRequestHandler):
    def translate_path(self, path):
        clean = path.split('?', 1)[0].lstrip('/')
        if clean.startswith('app/static/'):
            clean = clean[len('app/'):]
        target = (STATIC / clean.removeprefix('static/')).resolve()
        if STATIC.resolve() not in target.parents and target != STATIC.resolve():
            return str(STATIC / '__not_found__')
        return str(target)


if __name__ == '__main__':
    STATIC.mkdir(parents=True, exist_ok=True)
    host = os.environ.get('PUBLIC_IMAGES_HOST', '0.0.0.0')
    port = int(os.environ.get('PUBLIC_IMAGES_PORT', '8765'))
    print(f'Servidor de imagens ativo em {host}:{port}')
    ThreadingHTTPServer((host, port), Handler).serve_forever()
