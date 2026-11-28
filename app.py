from html import escape as esc
from pathlib import Path

import streamlit as st

from modules.db import init_db, stats, products, publications
from modules.images import split_images
from modules.theme import page_header, section, kpi_grid, badge, chip, empty_state, footer
from modules import brand
from modules.ui import sidebar

st.set_page_config(
    page_title=brand.FULL_NAME,
    page_icon='🛍️',
    layout='wide'
)

init_db()
sidebar()  # também aplica a identidade visual (modules/theme.py)

# Cabeçalho
page_header(
    'Seu negócio, em <em>cada detalhe</em>.',
    'Cadastre seus produtos, gere anúncios com IA e acompanhe cada publicação em um só lugar.',
    kicker=f'{brand.FULL_NAME} · Gestão inteligente',
    compact=False,
)

# Indicadores
s = stats()
kpi_grid([
    ('Produtos', s['products'], 'no seu catálogo', '#D9532F'),
    ('Agendados', s['queued'], 'aguardando o horário', '#E0B25A'),
    ('Publicados', s['published'], 'já no ar', '#4F8A64'),
    ('Falhas', s['failed'], 'precisam de atenção' if s['failed'] else 'tudo certo por aqui',
     '#B3392F' if s['failed'] else '#D8D2C8'),
])

# Atalhos
st.write('')
q1, q2, q3 = st.columns(3)
q1.page_link('pages/1_Cadastrar_produto.py', label='Cadastrar produto', icon=':material/add_circle:', use_container_width=True)
q2.page_link('pages/4_Agendar_publicar.py', label='Agendar e publicar', icon=':material/event:', use_container_width=True)
q3.page_link('pages/3_Criar_anuncio.py', label='Criar anúncios com IA', icon=':material/auto_awesome:', use_container_width=True)

st.write('')
left, right = st.columns([3, 2], gap='large')

# Produtos recentes
with left:
    section('Seu catálogo', 'Produtos recentes')
    lista_produtos = products(limit=6)
    if lista_produtos:
        for p in lista_produtos:
            with st.container(border=True):
                img_col, txt_col = st.columns([1, 3], vertical_alignment='center')
                foto = next((x for x in split_images(p.get('images')) if Path(x).is_file()), None)
                if foto:
                    img_col.image(foto, use_container_width=True)
                else:
                    img_col.markdown('<div class="fa-empty" style="padding:22px 4px;font-size:22px">📦</div>',
                                     unsafe_allow_html=True)
                resumo = (p['description'] or '').strip().replace('\n', ' ')
                resumo = esc(resumo[:140] + ('…' if len(resumo) > 140 else ''))
                txt_col.markdown(
                    f"<div class='fa-card-title'>{esc(p['title'])}</div>"
                    f"<div style='margin:6px 0'><span class='fa-price'>{esc(p['price'] or 'Preço não informado')}</span>"
                    f" &nbsp;{chip(p['category'] or 'Sem categoria')}</div>"
                    f"<div class='fa-card-text'>{resumo}</div>",
                    unsafe_allow_html=True)
    else:
        empty_state('Seu catálogo ainda está vazio',
                    'Comece cadastrando seu primeiro produto pelo menu ou colando um link do Mercado Livre.')

# Acompanhamento
with right:
    section('Visão geral', 'Atividade recente')
    lista_publicacoes = publications(limit=8)
    if lista_publicacoes:
        for p in lista_publicacoes:
            with st.container(border=True):
                st.markdown(
                    f"<div class='fa-row'><div class='fa-row-main'>"
                    f"<div class='fa-row-title'>{esc(p['product_title'] or 'Produto')}</div>"
                    f"<div class='fa-row-sub'>{esc(p['channel'])}</div></div>"
                    f"{badge(p['status'])}</div>",
                    unsafe_allow_html=True)
                if p['error']:
                    st.error(p['error'])
    else:
        empty_state('Nada por aqui ainda', 'As atividades aparecerão aqui conforme você utilizar o sistema.')

footer()
