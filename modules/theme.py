"""Identidade visual do sistema (nome em modules/brand.py).

Tudo que é visual fica aqui: paleta, CSS global e pequenos componentes HTML.
As páginas só chamam `apply_theme()` (feito automaticamente por `sidebar()`)
e os helpers `page_header`, `section`, `kpi_grid`, `badge`, `chip` e `empty_state`.

Paleta
  Bordô   #141B2D  menu lateral e topo
  Rosé    #D9532F  cor de ação (botões, links, foco)
  Champanhe #E0B25A  detalhes e destaques (usado com moderação)
  Marfim  #FAF8F5  fundo
Tipografia: Playfair Display (títulos, editorial) + DM Sans (interface).
"""
from html import escape as esc

import streamlit as st

from modules import brand

PALETTE = {
    'midnight': '#141B2D',
    'coral': '#D9532F',
    'coral_dark': '#A93A1C',
    'gold': '#E0B25A',
    'ivory': '#FAF8F5',
    'blush': '#FCEEE8',
    'ink': '#1E2230',
    'muted': '#7A7F8C',
    'line': '#ECE8E2',
}

# Status de publicação -> (cor do texto, cor do fundo)
STATUS_COLORS = {
    'Rascunho': ('#5F6573', '#EEF0F3'),
    'Agendado': ('#8A5A12', '#FBF0DA'),
    'Aguardando aprovação': ('#8A5A12', '#FBF0DA'),
    'Aprovado': ('#2F6B47', '#E3F2E8'),
    'Publicando': ('#A93A1C', '#FCE6DD'),
    'Publicado': ('#2F6B47', '#E3F2E8'),
    'Reprovado': ('#9B2F27', '#FBE6E3'),
    'Falha': ('#9B2F27', '#FBE6E3'),
}

_CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=DM+Sans:ital,opsz,wght@0,9..40,400;0,9..40,500;0,9..40,600;0,9..40,700&family=Playfair+Display:ital,wght@0,500;0,600;0,700;1,500;1,600&display=swap');

:root {
    --midnight: #141B2D;
    --midnight-2: #1F2B47;
    --accent: #D9532F;
    --accent-dark: #A93A1C;
    --accent-soft: #FCEEE8;
    --gold: #E0B25A;
    --ivory: #FAF8F5;
    --ink: #1E2230;
    --muted: #7A7F8C;
    --line: #ECE8E2;
    --card: #FFFFFF;
    --shadow: 0 6px 22px rgba(20, 27, 45, .06);
}

/* ---------- Base ---------- */
html, body, .stApp, [data-testid="stAppViewContainer"] {
    font-family: 'DM Sans', system-ui, sans-serif;
}
.stApp { background: var(--ivory); color: var(--ink); }
[data-testid="stHeader"] { background: transparent; }
[data-testid="stMain"] .block-container, .main .block-container {
    max-width: 1280px;
    padding-top: 2.2rem;
    padding-bottom: 4rem;
}
#MainMenu, footer, [data-testid="stDeployButton"], [data-testid="stStatusWidget"] { visibility: hidden; }

h1, h2, h3, h4 {
    font-family: 'Playfair Display', Georgia, serif !important;
    color: var(--ink);
    letter-spacing: -.01em;
}
h2 { font-size: 1.65rem !important; font-weight: 600 !important; }
h3 { font-size: 1.3rem !important; font-weight: 600 !important; }
a { color: var(--accent); }
a:hover { color: var(--accent-dark); }
hr { border-color: var(--line) !important; margin: 1.8rem 0 !important; }
[data-testid="stCaptionContainer"], .stCaption { color: var(--muted); }
::selection { background: #F6C9B8; }

/* ---------- Cabeçalho de página (hero) ---------- */
.fa-hero {
    position: relative;
    overflow: hidden;
    background: linear-gradient(115deg, var(--midnight) 0%, var(--midnight-2) 55%, #A93A1C 100%);
    border-radius: 22px;
    padding: 30px 36px 32px;
    margin-bottom: 28px;
    box-shadow: 0 14px 34px rgba(20, 27, 45, .20);
}
.fa-hero::before {
    content: ''; position: absolute; right: -70px; top: -90px;
    width: 280px; height: 280px; border-radius: 50%;
    border: 1px solid rgba(224, 178, 90, .35);
}
.fa-hero::after {
    content: ''; position: absolute; right: 20px; top: -30px;
    width: 160px; height: 160px; border-radius: 50%;
    background: radial-gradient(circle, rgba(224, 178, 90, .22), transparent 70%);
}
.fa-kicker {
    color: var(--gold);
    font-size: 11px; font-weight: 700;
    letter-spacing: 2.4px; text-transform: uppercase;
    margin-bottom: 8px; position: relative; z-index: 1;
}
.fa-hero-title {
    font-family: 'Playfair Display', Georgia, serif;
    color: #FFF7F5; font-size: 34px; font-weight: 600;
    line-height: 1.15; margin: 0; position: relative; z-index: 1;
}
.fa-hero-title em { color: #F2D9A0; font-style: italic; font-weight: 500; }
.fa-hero-sub {
    color: rgba(232, 238, 255, .74);
    font-size: 14.5px; margin-top: 10px; max-width: 640px;
    position: relative; z-index: 1;
}
.fa-hero.compact { padding: 22px 32px 24px; margin-bottom: 22px; }
.fa-hero.compact .fa-hero-title { font-size: 28px; }

/* ---------- Títulos de seção ---------- */
.fa-section { margin: 6px 0 12px; }
.fa-section-label {
    color: var(--accent); font-size: 11px; font-weight: 700;
    letter-spacing: 2px; text-transform: uppercase;
}
.fa-section-title {
    font-family: 'Playfair Display', Georgia, serif;
    font-size: 24px; font-weight: 600; color: var(--ink); margin-top: 2px;
}
.fa-section-note { color: var(--muted); font-size: 13.5px; margin-top: 2px; }

/* ---------- Indicadores ---------- */
.fa-kpis {
    display: grid; gap: 16px; margin-bottom: 8px;
    grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
}
.fa-kpi {
    position: relative; background: var(--card);
    border: 1px solid var(--line); border-radius: 18px;
    padding: 20px 22px 18px; box-shadow: var(--shadow); overflow: hidden;
}
.fa-kpi::before {
    content: ''; position: absolute; left: 0; top: 0; bottom: 0; width: 4px;
    background: var(--accent, var(--accent));
}
.fa-kpi-label {
    color: var(--muted); font-size: 12px; font-weight: 700;
    letter-spacing: 1.2px; text-transform: uppercase;
}
.fa-kpi-value {
    font-family: 'Playfair Display', Georgia, serif;
    font-size: 40px; font-weight: 600; color: var(--ink);
    line-height: 1.1; margin: 6px 0 2px;
}
.fa-kpi-hint { color: var(--muted); font-size: 12.5px; }

/* ---------- Chips e status ---------- */
.fa-badge {
    display: inline-block; padding: 3px 11px; border-radius: 999px;
    font-size: 12px; font-weight: 700; white-space: nowrap;
}
.fa-chip {
    display: inline-block; padding: 2px 10px; border-radius: 999px;
    background: var(--accent-soft); color: var(--accent-dark);
    font-size: 12px; font-weight: 600;
}
.fa-price { color: var(--accent); font-weight: 700; font-size: 17px; }
.fa-card-title { font-weight: 700; color: var(--ink); font-size: 15px; line-height: 1.3; }
.fa-card-text { color: var(--muted); font-size: 13px; line-height: 1.45; margin-top: 6px; }
.fa-row { display: flex; justify-content: space-between; align-items: center; gap: 12px; }
.fa-row-main { min-width: 0; }
.fa-row-title {
    font-weight: 700; font-size: 14.5px; color: var(--ink);
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.fa-row-sub { color: var(--muted); font-size: 12.5px; margin-top: 2px; }

/* ---------- Estado vazio ---------- */
.fa-empty {
    text-align: center; padding: 34px 24px;
    border: 1.5px dashed #E3D8CC; border-radius: 18px;
    background: rgba(255, 255, 255, .6);
}
.fa-empty-title {
    font-family: 'Playfair Display', Georgia, serif;
    font-size: 19px; font-weight: 600; color: var(--ink);
}
.fa-empty-text { color: var(--muted); font-size: 13.5px; margin-top: 4px; }

/* ---------- Rodapé ---------- */
.fa-footer {
    text-align: center; padding: 34px 0 4px; color: #A3A7B3;
    font-size: 11px; letter-spacing: 2.2px; text-transform: uppercase;
}
.fa-footer b { color: var(--gold); font-weight: 700; }

/* ---------- Barra lateral ---------- */
[data-testid="stSidebar"] {
    background: linear-gradient(185deg, #0E1422 0%, var(--midnight) 55%, #1B2740 100%);
    border-right: none;
}
[data-testid="stSidebarNav"] { display: none !important; }
[data-testid="stSidebar"] [data-testid="stSidebarContent"] { padding-top: .5rem; }
[data-testid="stSidebar"] button svg, [data-testid="stSidebarCollapseButton"] svg,
[data-testid="stSidebarHeader"] svg { color: #F2D9A0; fill: #F2D9A0; }

.fa-brand { display: flex; align-items: center; gap: 12px; padding: 14px 6px 6px; }
.fa-brand-logo { width: 40px; height: 40px; flex: none; }
.fa-brand-name {
    font-family: 'Playfair Display', Georgia, serif;
    color: #FFF7F5; font-size: 22px; font-weight: 600; line-height: 1;
}
.fa-brand-sub {
    color: var(--gold); font-size: 9.5px; font-weight: 700;
    letter-spacing: 3.2px; text-transform: uppercase; margin-top: 5px;
}
.fa-nav-group {
    color: rgba(242, 217, 160, .65); font-size: 10.5px; font-weight: 700;
    letter-spacing: 2.2px; text-transform: uppercase; margin: 22px 0 4px 10px;
}
[data-testid="stSidebar"] [data-testid="stPageLink-NavLink"],
[data-testid="stSidebar"] a[data-testid="stPageLink-NavLink"] {
    border-radius: 12px; padding: 9px 12px; margin: 2px 0;
    border-left: 3px solid transparent;
    transition: background .15s ease;
}
[data-testid="stSidebar"] [data-testid="stPageLink-NavLink"] p,
[data-testid="stSidebar"] [data-testid="stPageLink-NavLink"] span {
    color: #E6EAF3 !important; font-weight: 500; font-size: 14.5px;
}
[data-testid="stSidebar"] [data-testid="stPageLink-NavLink"]:hover {
    background: rgba(255, 255, 255, .08);
}
[data-testid="stSidebar"] [data-testid="stPageLink-NavLink"][aria-current="page"] {
    background: rgba(224, 178, 90, .16);
    border-left-color: var(--gold);
}
[data-testid="stSidebar"] [data-testid="stPageLink-NavLink"][aria-current="page"] p,
[data-testid="stSidebar"] [data-testid="stPageLink-NavLink"][aria-current="page"] span {
    color: #FFF7F5 !important; font-weight: 700;
}
.fa-side-card {
    margin: 26px 4px 8px; padding: 14px 16px; border-radius: 14px;
    background: rgba(255, 255, 255, .06); border: 1px solid rgba(224, 178, 90, .22);
}
.fa-side-title {
    color: var(--gold); font-size: 10.5px; font-weight: 700;
    letter-spacing: 2px; text-transform: uppercase; margin-bottom: 8px;
}
.fa-side-row {
    display: flex; justify-content: space-between;
    color: #D9DEEA; font-size: 13px; padding: 3px 0;
}
.fa-side-row b { color: #FFF7F5; }

/* ---------- Atalhos (links de página fora do menu) ---------- */
[data-testid="stMain"] [data-testid="stPageLink-NavLink"], .main [data-testid="stPageLink-NavLink"] {
    background: var(--card); border: 1px solid var(--line); border-radius: 14px;
    padding: 12px 16px; box-shadow: var(--shadow); transition: all .15s ease;
}
[data-testid="stMain"] [data-testid="stPageLink-NavLink"]:hover, .main [data-testid="stPageLink-NavLink"]:hover {
    border-color: var(--accent); transform: translateY(-1px);
}
[data-testid="stMain"] [data-testid="stPageLink-NavLink"] p, .main [data-testid="stPageLink-NavLink"] p {
    color: var(--ink); font-weight: 600;
}

/* ---------- Componentes do Streamlit ---------- */
[data-testid="stMain"] [data-testid="stVerticalBlockBorderWrapper"] {
    background: var(--card); border: 1px solid var(--line) !important;
    border-radius: 16px; box-shadow: 0 3px 14px rgba(20, 27, 45, .04);
}
[data-testid="stMetric"] {
    background: var(--card); border: 1px solid var(--line);
    border-radius: 18px; padding: 18px 20px; box-shadow: var(--shadow);
}
[data-testid="stMetricValue"] { color: var(--accent-dark); font-family: 'Playfair Display', serif; }

/* Botões */
button[data-testid="stBaseButton-primary"], button[kind="primary"],
button[data-testid="stBaseButton-primaryFormSubmit"] {
    background: linear-gradient(135deg, var(--accent) 0%, var(--accent-dark) 100%) !important;
    color: #fff !important; border: none !important; border-radius: 12px !important;
    font-weight: 700 !important; letter-spacing: .2px;
    box-shadow: 0 6px 16px rgba(169, 58, 28, .25);
    transition: transform .12s ease, box-shadow .12s ease;
}
button[data-testid="stBaseButton-primary"]:hover, button[kind="primary"]:hover,
button[data-testid="stBaseButton-primaryFormSubmit"]:hover {
    transform: translateY(-1px); box-shadow: 0 10px 22px rgba(169, 58, 28, .32);
    color: #fff !important;
}
button[data-testid="stBaseButton-secondary"], button[kind="secondary"],
button[data-testid="stBaseButton-secondaryFormSubmit"] {
    background: var(--card) !important; color: var(--accent-dark) !important;
    border: 1.5px solid #F0CFC3 !important; border-radius: 12px !important;
    font-weight: 600 !important; transition: all .12s ease;
}
button[data-testid="stBaseButton-secondary"]:hover, button[kind="secondary"]:hover,
button[data-testid="stBaseButton-secondaryFormSubmit"]:hover {
    border-color: var(--accent) !important; background: var(--accent-soft) !important;
    color: var(--accent-dark) !important;
}
button:focus-visible { outline: 3px solid rgba(217, 83, 47, .30) !important; outline-offset: 2px; }

/* Campos */
[data-baseweb="input"], [data-baseweb="textarea"], [data-baseweb="select"] > div {
    border-radius: 12px !important; background: var(--card) !important;
    border-color: #E4DED6 !important;
}
[data-baseweb="input"]:focus-within, [data-baseweb="textarea"]:focus-within,
[data-baseweb="select"] > div:focus-within {
    border-color: var(--accent) !important;
    box-shadow: 0 0 0 3px rgba(217, 83, 47, .15) !important;
}
[data-testid="stWidgetLabel"] p { font-weight: 600; color: #3A3F4D; font-size: 13.5px; }
[data-testid="stFileUploaderDropzone"] {
    background: var(--accent-soft); border: 1.5px dashed #E8B9A8; border-radius: 14px;
}
[data-testid="stForm"] {
    background: var(--card); border: 1px solid var(--line);
    border-radius: 18px; padding: 22px 24px; box-shadow: var(--shadow);
}

/* Abas */
[data-baseweb="tab-list"] { gap: 6px; border-bottom: 1px solid var(--line); }
button[role="tab"] { font-weight: 600; color: var(--muted); border-radius: 10px 10px 0 0; }
button[role="tab"][aria-selected="true"] { color: var(--accent-dark); }
[data-baseweb="tab-highlight"] { background-color: var(--accent) !important; height: 3px !important; }
[data-baseweb="tab-border"] { background-color: transparent !important; }

/* Expanders */
[data-testid="stExpander"] {
    background: var(--card); border: 1px solid var(--line) !important;
    border-radius: 14px; box-shadow: 0 3px 12px rgba(20, 27, 45, .035);
}
[data-testid="stExpander"] summary { font-weight: 600; color: var(--ink); }
[data-testid="stExpander"] summary:hover { color: var(--accent-dark); }

/* Alertas */
[data-testid="stAlert"] { border-radius: 14px; border: 1px solid transparent; }
[data-testid="stAlertContainer"] { border-radius: 14px; }
[data-testid="stAlert"]:has([data-testid="stAlertContentInfo"]) { background: #EEF1F7; }
[data-testid="stAlert"]:has([data-testid="stAlertContentSuccess"]) { background: #E8F3EC; }
[data-testid="stAlert"]:has([data-testid="stAlertContentWarning"]) { background: #FBF3E1; }
[data-testid="stAlert"]:has([data-testid="stAlertContentError"]) { background: #FBE9E6; }

[data-testid="stImage"] img { border-radius: 12px; }
[data-testid="stSpinner"] { color: var(--accent-dark); }

/* Barra de rolagem discreta */
::-webkit-scrollbar { width: 10px; height: 10px; }
::-webkit-scrollbar-thumb { background: #D8D2C8; border-radius: 10px; }
::-webkit-scrollbar-thumb:hover { background: #BDB4A6; }

@media (max-width: 640px) {
    .fa-hero { padding: 22px 22px 24px; border-radius: 18px; }
    .fa-hero-title { font-size: 26px; }
}
</style>
"""

_LOGO = (
    '<svg class="fa-brand-logo" viewBox="0 0 40 40" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">'
    '<rect width="40" height="40" rx="11" fill="#E0B25A"/>'
    '<path d="M11 11.5h8.2c.6 0 1.1.2 1.5.6l8.2 8.2c.8.8.8 2.1 0 2.9l-5.7 5.7c-.8.8-2.1.8-2.9 0l-8.2-8.2'
    'c-.4-.4-.6-.9-.6-1.5V11.5Z" fill="none" stroke="#141B2D" stroke-width="2" stroke-linejoin="round"/>'
    '<circle cx="16.2" cy="16.7" r="1.9" fill="#141B2D"/>'
    '</svg>'
)


def apply_theme():
    """Injeta o CSS global. Chamado por `sidebar()` em todas as páginas."""
    st.markdown(_CSS, unsafe_allow_html=True)


def brand_html():
    return (
        '<div class="fa-brand">' + _LOGO +
        f'<div><div class="fa-brand-name">{esc(brand.NAME)}</div>'
        f'<div class="fa-brand-sub">{esc(brand.SUFFIX)}</div></div></div>'
    )


def nav_group(label):
    st.markdown(f'<div class="fa-nav-group">{esc(label)}</div>', unsafe_allow_html=True)


def sidebar_summary(stats):
    rows = [('Produtos', stats.get('products', 0)), ('Agendados', stats.get('queued', 0)),
            ('Publicados', stats.get('published', 0))]
    body = ''.join(f'<div class="fa-side-row"><span>{esc(k)}</span><b>{v}</b></div>' for k, v in rows)
    st.markdown(f'<div class="fa-side-card"><div class="fa-side-title">Resumo</div>{body}</div>',
                unsafe_allow_html=True)


def page_header(title, subtitle='', kicker='', compact=True):
    """Faixa de título no topo da página. Use <em>…</em> no título para destacar em itálico."""
    cls = 'fa-hero compact' if compact else 'fa-hero'
    k = f'<div class="fa-kicker">{esc(kicker)}</div>' if kicker else ''
    s = f'<div class="fa-hero-sub">{esc(subtitle)}</div>' if subtitle else ''
    st.markdown(f'<div class="{cls}">{k}<div class="fa-hero-title">{title}</div>{s}</div>',
                unsafe_allow_html=True)


def section(label, title, note=''):
    n = f'<div class="fa-section-note">{esc(note)}</div>' if note else ''
    st.markdown(
        f'<div class="fa-section"><div class="fa-section-label">{esc(label)}</div>'
        f'<div class="fa-section-title">{esc(title)}</div>{n}</div>',
        unsafe_allow_html=True)


def kpi_grid(items):
    """items: lista de (rótulo, valor, dica, cor_de_destaque|None)."""
    cards = ''
    for label, value, hint, accent in items:
        style = f' style="--accent:{accent}"' if accent else ''
        cards += (f'<div class="fa-kpi"{style}><div class="fa-kpi-label">{esc(label)}</div>'
                  f'<div class="fa-kpi-value">{value}</div><div class="fa-kpi-hint">{esc(hint)}</div></div>')
    st.markdown(f'<div class="fa-kpis">{cards}</div>', unsafe_allow_html=True)


def badge(status):
    """Selo colorido de status (retorna HTML)."""
    fg, bg = STATUS_COLORS.get(status, ('#5F6573', '#EEF0F3'))
    return f'<span class="fa-badge" style="color:{fg};background:{bg}">{esc(str(status))}</span>'


def chip(text):
    return f'<span class="fa-chip">{esc(str(text))}</span>'


def empty_state(title, text=''):
    t = f'<div class="fa-empty-text">{esc(text)}</div>' if text else ''
    st.markdown(f'<div class="fa-empty"><div class="fa-empty-title">{esc(title)}</div>{t}</div>',
                unsafe_allow_html=True)


def footer():
    st.markdown(f'<div class="fa-footer">{esc(brand.FULL_NAME)} · <b>feito para quem vende</b></div>',
                unsafe_allow_html=True)
