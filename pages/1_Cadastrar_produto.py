import streamlit as st
from pathlib import Path
from modules.db import init_db, save_product, product as get_product, save_platform_drafts
from modules.images import save_uploads, join_images
from modules.mercadolivre import fetch_product, parse_page, download_images, DEBUG_HTML
from modules import copywriter
from modules.copywriter import generate_platform_captions, PLATFORMS
from modules.ui import sidebar, CATEGORIES
from modules.theme import page_header

st.set_page_config(page_title='Cadastrar produto', page_icon='➕', layout='wide')
init_db()
sidebar()
page_header('Novo <em>produto</em>', 'Cole o link do Mercado Livre e os dados são importados sozinhos. Depois é só revisar e salvar.', kicker='Cadastro')

# "n" muda após cada cadastro, o que zera todos os campos (chaves novas)
n = st.session_state.setdefault('form_n', 0)
k = lambda name: f'{name}_{n}'

if st.session_state.pop('cad_ok', None):
    st.success(st.session_state.pop('cad_msg', 'Produto cadastrado com sucesso!'))

# --- Link fora do formulário: ao colar o link, os campos são preenchidos sozinhos ---
def apply_import(d):
    st.session_state[k('title')] = d['title']
    st.session_state[k('category')] = d['category']
    if d.get('description'):
        st.session_state[k('desc')] = d['description']
    for field in ('price', 'color', 'sizes'):
        if d[field]:  # o que não foi encontrado não apaga o que você já digitou
            st.session_state[k(field)] = d[field]
    st.session_state[k('imgs')] = d['images']
    st.session_state[k('extra')] = d.get('extra_images', [])
    st.session_state[k('debug')] = d.get('debug', {})
    st.session_state[k('html')] = d.get('html_path', '')
    source_note = f" Descrição obtida de: {d.get('description_source')}." if d.get('description_source') else ''
    st.session_state[k('msg')] = ('ok', 'Dados importados. Revise antes de salvar.'
                                  + source_note
                                  + (f" Não encontrei: {', '.join(m for m in d['missing'] if m not in ('cor', 'tamanhos'))}." if [m for m in d.get('missing', []) if m not in ('cor', 'tamanhos')] else '')
                                  + (' ' + d['notice'] if d.get('notice') else ''))


def import_failed(e):
    st.session_state[k('imgs')] = []
    st.session_state[k('extra')] = []
    st.session_state[k('debug')] = getattr(e, 'debug', {}) or {'erro': str(e)}
    st.session_state[k('html')] = str(DEBUG_HTML) if DEBUG_HTML.is_file() else ''
    if not isinstance(e, RuntimeError):  # erro inesperado: mostra o tipo e orienta
        e = (f'Erro inesperado ({type(e).__name__}: {e}). Se acabou de atualizar os arquivos, '
             'pare o app (Ctrl+C) e rode `streamlit run app.py` de novo.')
    st.session_state[k('msg')] = ('err', f'{e} Preencha manualmente ou use "Enviar a página salva" abaixo.')


url = st.text_input('Link ou código do anúncio (Mercado Livre)', key=k('url'),
                    placeholder='Cole o link ou o código (MLB1234567890) e pressione Enter: os dados são importados automaticamente')
refetch = st.button('🔄 Importar dados do link novamente', disabled=not url.strip())
if url.strip() and (refetch or st.session_state.get(k('last')) != url.strip()):
    st.session_state[k('last')] = url.strip()
    with st.spinner('Buscando dados no Mercado Livre…'):
        try:
            apply_import(fetch_product(url))
        except Exception as e:
            import_failed(e)

with st.expander('Não funcionou pelo link? Enviar a página salva do navegador'):
    st.caption('Abra a página do produto no navegador, salve com Ctrl+S (formato "Página da Web, somente HTML" '
               'ou "completa") e envie o arquivo aqui. Funciona mesmo quando o Mercado Livre bloqueia a consulta automática.')
    saved = st.file_uploader('Página salva (.html)', type=['html', 'htm'], key=k('saved_page'))
    if saved is not None and st.session_state.get(k('saved_sig')) != (saved.name, saved.size):
        st.session_state[k('saved_sig')] = (saved.name, saved.size)
        try:
            apply_import(parse_page(saved.getvalue().decode('utf-8', errors='replace')))
        except Exception as e:
            import_failed(e)

if k('msg') in st.session_state:
    kind, text = st.session_state[k('msg')]
    (st.success if kind == 'ok' else st.warning)(text)

imgs = st.session_state.get(k('imgs'), [])
if imgs:
    st.markdown('**Fotos do anúncio** (desmarque as que não quiser)')
    cols = st.columns(min(len(imgs), 6))
    for i, u in enumerate(imgs):
        with cols[i % len(cols)]:
            st.image(u, use_container_width=True)
            st.checkbox('Usar', value=True, key=k(f'use{i}'))

extra = st.session_state.get(k('extra'), [])
if extra:
    with st.expander(f'Outras fotos encontradas na página ({len(extra)}) — podem ser de outros produtos'):
        cols = st.columns(min(len(extra), 6))
        for i, u in enumerate(extra):
            with cols[i % len(cols)]:
                st.image(u, use_container_width=True)
                st.checkbox('Usar', value=False, key=k(f'x{i}'))
if k('debug') in st.session_state:
    with st.expander('Detalhes técnicos da importação'):
        st.json(st.session_state[k('debug')])
        html_file = st.session_state.get(k('html'))
        if html_file and Path(html_file).is_file():
            st.caption('Algum dado não foi encontrado? Baixe o HTML recebido e envie para diagnóstico.')
            st.download_button('Baixar HTML da página', Path(html_file).read_bytes(),
                               file_name='ml_pagina.html', mime='text/html', key=k('dl'))

# O título fica fora do formulário para que o valor importado/digitado seja
# persistido imediatamente no session_state antes do envio do formulário.
title = st.text_input(
    'Título do produto *',
    key=k('title'),
    help='Este campo é preenchido automaticamente ao importar o anúncio do Mercado Livre; você também pode editá-lo.',
)

with st.form('cadastro'):
    a, b, c = st.columns(3)
    price = a.text_input('Preço', placeholder='R$ 89,90', key=k('price'))
    category = b.selectbox('Categoria', CATEGORIES, key=k('category'))
    color = c.text_input('Cor (opcional)', key=k('color'))
    sizes = st.text_input('Tamanhos, modelos ou variações (opcional)', placeholder='Ex.: P, M, G · 128 GB · 110V / 220V', key=k('sizes'))
    desc = st.text_area('Descrição', height=170, key=k('desc'))
    uploads = st.file_uploader('Fotos adicionais (além das importadas)', type=['jpg', 'jpeg', 'png', 'webp'],
                               accept_multiple_files=True, key=k('uploads'))
    submit = st.form_submit_button('Salvar produto', type='primary', use_container_width=True)

if submit:
    # Leia a fonte persistida do widget, não apenas o retorno local do formulário.
    title_value = str(st.session_state.get(k('title')) or title or '').strip()
    if not title_value:
        st.error('O título está vazio. Confira o campo acima; se importou do Mercado Livre, tente importar novamente.')
    else:
        chosen = [u for i, u in enumerate(imgs) if st.session_state.get(k(f'use{i}'), True)]
        chosen += [u for i, u in enumerate(extra) if st.session_state.get(k(f'x{i}'), False)]
        with st.spinner('Salvando fotos…'):
            downloaded = download_images(chosen)
        paths = downloaded + save_uploads(uploads)
        pid = save_product(dict(title=title_value, ml_url=url.strip(), price=price, category=category, color=color,
                                sizes=sizes, description=desc, images=join_images(paths)))
        if len(downloaded) < len(chosen):
            st.session_state['flash'] = [('err', f'Produto #{pid} salvo. Atenção: {len(chosen) - len(downloaded)} foto(s) do link não puderam ser baixadas.')]
        else:
            st.session_state['flash'] = [('ok', f'Produto #{pid} salvo. Os cinco rascunhos serão criados com IA (Ollama/Gemini) ou com a descrição do Mercado Livre se a IA não responder.')]

        # Gera e grava os cinco anúncios como rascunhos no mesmo fluxo do cadastro.
        # O produto permanece salvo mesmo quando a IA estiver indisponível ou indisponível.
        try:
            saved_product = get_product(pid)
            with st.spinner('Produto salvo. Criando os 5 anúncios com IA ou usando a descrição do Mercado Livre como alternativa…'):
                captions = generate_platform_captions(saved_product)
                save_platform_drafts(pid, captions)
            if copywriter.LAST_AI_WARNING:
                st.session_state['flash'] = [('err', f'Produto #{pid} salvo. Os rascunhos foram criados com o texto original do produto porque a IA falhou: {copywriter.LAST_AI_WARNING}')]
            else:
                st.session_state['flash'] = [('ok', f'Produto #{pid} salvo e os cinco rascunhos foram gerados: Facebook, Instagram, TikTok, stores e YouTube. Agora escolha a data e o horário de publicação.')]
            st.session_state.pop('auto_generation_error', None)
        except Exception as exc:
            st.session_state['auto_generation_error'] = str(exc)
            st.session_state['flash'] = [('err', f'Produto #{pid} foi salvo, mas não foi possível criar os anúncios automaticamente: {exc}')]

        st.session_state['focus_product_id'] = pid
        st.session_state['form_n'] = n + 1
        st.switch_page('pages/4_Agendar_publicar.py')
