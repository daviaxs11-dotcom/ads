"""Abre uma URL num Firefox (Mozilla) headless e grava o HTML já renderizado.
Roda como processo separado (isolado do Streamlit):  python browser_fetch.py <url> <arquivo_saida>
Saída (última linha do stdout): JSON {"url":..., "status":..., "error":...}. Código 3 = Firefox não instalado."""
import json
import sys


def main(url, out):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print(json.dumps({'error': 'playwright não instalado'}))
        return 3
    with sync_playwright() as p:
        browser, errors = None, []
        # Firefox primeiro; se não estiver instalado, tenta o Chromium (qualquer um serve para ler a página).
        for engine in ('firefox', 'chromium'):
            try:
                browser = getattr(p, engine).launch(headless=True)
                break
            except Exception as e:
                errors.append(f'{engine}: {str(e)[:120]}')
        if browser is None:
            print(json.dumps({'error': 'Nenhum navegador disponível (' + ' | '.join(errors) + ')'}))
            return 3
        try:
            ctx = browser.new_context(locale='pt-BR', timezone_id='America/Sao_Paulo',
                                      viewport={'width': 1366, 'height': 900})
            page = ctx.new_page()
            resp = page.goto(url, wait_until='domcontentloaded', timeout=45000)
            try:  # espera a página do produto (ou do cartão) montar
                page.wait_for_selector('h1, .ui-pdp-title, .ui-pdp-price', timeout=15000)
            except Exception:
                pass
            try:
                page.wait_for_load_state('networkidle', timeout=8000)
            except Exception:
                pass
            # Galeria: passa o mouse sobre cada miniatura para o site carregar todas as fotos em alta resolução.
            try:
                page.wait_for_selector('.ui-pdp-gallery img, .ui-pdp-gallery__figure__image', timeout=6000)
                thumbs = page.locator('.ui-pdp-gallery__thumbnail, .ui-pdp-thumbnail')
                for i in range(min(thumbs.count(), 12)):
                    try:
                        thumbs.nth(i).hover(timeout=1200)
                        page.wait_for_timeout(150)
                    except Exception:
                        pass
                page.mouse.move(5, 5)
            except Exception:
                pass
            page.mouse.wheel(0, 1800)  # dispara carregamento preguiçoso da galeria e detalhes
            # Procura o texto da descrição no DOM público já renderizado pelo navegador.
            # Não tenta contornar CAPTCHA nem acessar áreas privadas.
            selectors = (
                '.ui-pdp-description__content',
                '.ui-pdp-description',
                '.item-description',
                '[data-testid="description"]',
                '[data-testid="item-description"]',
                '[class*="description__content"]',
            )
            rendered_description = ''
            for selector in selectors:
                try:
                    loc = page.locator(selector).first
                    if loc.count() == 0:
                        continue
                    loc.scroll_into_view_if_needed(timeout=4000)
                    page.wait_for_timeout(500)
                    candidate = loc.inner_text(timeout=3000).strip()
                    if len(candidate) >= 20:
                        rendered_description = candidate[:12000]
                        break
                except Exception:
                    continue
            if not rendered_description:
                page.wait_for_timeout(800)
            else:
                page.evaluate('''text => {
                    const meta = document.createElement('meta');
                    meta.setAttribute('name', 'meli-scraped-description');
                    meta.setAttribute('content', text);
                    document.head.appendChild(meta);
                }''', rendered_description)
            html = page.content()
            with open(out, 'w', encoding='utf-8') as f:
                f.write(html)
            print(json.dumps({'url': page.url, 'status': resp.status if resp else 0}))
            return 0
        except Exception as e:
            print(json.dumps({'error': f'{type(e).__name__}: {str(e)[:200]}'}))
            return 1
        finally:
            browser.close()


if __name__ == '__main__':
    sys.exit(main(sys.argv[1], sys.argv[2]))
