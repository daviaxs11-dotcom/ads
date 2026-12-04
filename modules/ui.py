import streamlit as st
from modules.scheduler import start_background
from modules.theme import apply_theme, brand_html, nav_group, sidebar_summary

CATEGORIES = [
    'Moda e vestuário', 'Calçados', 'Acessórios', 'Eletrônicos',
    'Casa e decoração', 'Beleza e cuidados', 'Esporte e lazer',
    'Infantil e bebê', 'Alimentos e bebidas', 'Automotivo',
    'Serviços', 'Outros'
]

# (grupo, [(arquivo, rótulo, ícone)])
NAV = [
    ('Principal', [
        ('app.py', 'Dashboard', ':material/space_dashboard:'),
        ('pages/1_Cadastrar_produto.py', 'Cadastrar produto', ':material/add_circle:'),
        ('pages/2_Produtos.py', 'Produtos', ':material/checkroom:'),
    ]),
    ('Anúncios', [
        ('pages/3_Criar_anuncio.py', 'Criar anúncios', ':material/auto_awesome:'),
        ('pages/8_Anuncios_com_cupom.py', 'Anúncios com cupom', ':material/sell:'),
        ('pages/4_Agendar_publicar.py', 'Agendar e publicar', ':material/event:'),
        ('pages/5_Historico.py', 'Acompanhamento', ':material/receipt_long:'),
    ]),
    ('Sistema', [
        ('pages/6_Configuracoes.py', 'Configurações', ':material/settings:'),
        ('pages/9_Gerenciar_Paginas.py', 'Gerenciar Páginas', ':material/share:'),
    ]),
]


def sidebar():
    # Mantém o agendador em funcionamento.
    start_background()
    # Identidade visual (CSS global) em todas as páginas.
    apply_theme()

    with st.sidebar:
        st.markdown(brand_html(), unsafe_allow_html=True)
        for group, items in NAV:
            nav_group(group)
            for path, label, icon in items:
                st.page_link(path, label=label, icon=icon)
        try:
            from modules.db import stats
            sidebar_summary(stats())
        except Exception:
            pass  # o resumo é opcional; nunca deve derrubar a página
