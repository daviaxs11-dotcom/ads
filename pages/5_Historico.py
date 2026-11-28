from html import escape as esc

import streamlit as st

from modules.db import init_db, publications, approve_all_pending_publications
from modules.theme import page_header, badge, empty_state
from modules.ui import sidebar

st.set_page_config(page_title='Acompanhamento', page_icon='🧾', layout='wide')
init_db()
sidebar()
page_header('Tudo o que <em>aconteceu</em>', 'Veja o que foi criado, agendado e publicado em cada canal.', kicker='Acompanhamento')

items = publications(500)

pending_bulk = [
    x for x in items
    if x['status'] in ('Rascunho', 'Agendado', 'Aguardando aprovação')
]

st.subheader('Aprovação em lote')
st.caption(
    f"{len(pending_bulk)} publicação(ões) pendentes. "
    "A aprovação é feita diretamente, sem confirmação pelo WhatsApp. "
    "Os horários agendados serão preservados."
)

if st.button(
    f"✅ Aprovar todas as publicações pendentes ({len(pending_bulk)})",
    type="primary",
    use_container_width=True,
    disabled=not pending_bulk,
    key="approve_all_pending",
):
    approved_count = approve_all_pending_publications()
    st.session_state['acompanhamento_approval_message'] = (
        f"{approved_count} publicação(ões) aprovada(s). "
        "O worker iniciará o envio nos canais compatíveis."
    )
    st.rerun()

message = st.session_state.pop('acompanhamento_approval_message', None)
if message:
    st.success(message)

if not items:
    empty_state('Ainda não há publicações', 'Quando você agendar ou publicar um anúncio, ele aparece aqui.')
    st.stop()

statuses = sorted({x['status'] for x in items})
chosen = st.multiselect('Filtrar por status', statuses, placeholder='Todos os status')
shown = [x for x in items if not chosen or x['status'] in chosen]
st.caption(f'{len(shown)} de {len(items)} registros')

for x in shown:
    with st.container(border=True):
        st.markdown(
            f"<div class='fa-row'><div class='fa-row-main'>"
            f"<div class='fa-row-title'>{esc(x['product_title'] or 'Produto')}</div>"
            f"<div class='fa-row-sub'>#{x['id']} · {esc(x['channel'])}</div></div>"
            f"{badge(x['status'])}</div>",
            unsafe_allow_html=True)
        with st.expander('Ver detalhes e texto'):
            st.write('Criado:', x['created_at'])
            st.write('Agendado:', x['scheduled_at'] or 'Não')
            st.write('Publicado:', x['published_at'] or 'Não')
            st.write('ID externo:', x['external_id'] or '—')
            if x['error']:
                st.error(x['error'])
            st.text_area('Texto', x['caption'] or '', key=f"h{x['id']}")
