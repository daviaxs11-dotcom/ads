import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).with_name('browser_fetch.py')


class BrowserUnavailable(RuntimeError):
    pass


def available():
    return importlib.util.find_spec('playwright') is not None


def render(url, timeout=90):
    """Devolve {'url','html','status'} da página renderizada no Firefox headless."""
    if not available():
        raise BrowserUnavailable('o navegador do app não está instalado (veja o README: playwright install firefox)')
    fd, out = tempfile.mkstemp(suffix='.html')
    os.close(fd)
    try:
        try:
            p = subprocess.run([sys.executable, str(SCRIPT), url, out], capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise RuntimeError('O navegador Firefox demorou demais para abrir a página.')
        try:
            info = json.loads((p.stdout.strip().splitlines() or ['{}'])[-1])
        except ValueError:
            info = {}
        if p.returncode == 3:
            raise BrowserUnavailable(info.get('error', 'Firefox indisponível') + ' (rode: playwright install firefox)')
        if p.returncode != 0 or 'error' in info:
            raise RuntimeError('Falha no navegador Firefox: ' + info.get('error', p.stderr.strip()[-200:] or 'erro desconhecido'))
        return {'url': info.get('url', url), 'status': info.get('status', 200),
                'html': Path(out).read_text(encoding='utf-8', errors='replace')}
    finally:
        try:
            os.unlink(out)
        except OSError:
            pass
