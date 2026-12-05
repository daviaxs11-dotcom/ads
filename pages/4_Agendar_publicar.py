import streamlit as st
from pathlib import Path
from datetime import datetime, date, time, timedelta
from modules.db import (
    init_db, products, product, add_publication, publications,
    update_publication, schedule_publication, save_platform_drafts,
    mark_manual_publication,
)
from modules import copywriter
from modules.copywriter import make_caption, generate_platform_captions, PLATFORMS
from modules.images import split_images, platform_images, images_zip_bytes
from modules.scheduler import publish_item, PAGE
from modules.approval import send_for_approval
from modules.ui import sidebar
from modules.theme import page_header, badge

CHANNELS = [
    PAGE,
    'Grupos do Facebook (assistido)',
    'Facebook Marketplace (assistido)',
    'Facebook',
    'Instagram',
    'YouTube',
]

st.set_page_config(page_title='Agendar e publicar', page_icon='📅', layout='wide')
init_db()
sidebar()
page_header('Agendar e <em>publicar</em>', 'Os cinco anúncios gerados no cadastro chegam aqui como rascunhos, prontos para escolher data e horário.', kicker='Publicação')

for kind, msg in st.session_state.pop('flash', []):
    (st.success if kind == 'ok' else st.error)(msg)

# Se a geração automática falhou (por exemplo, IA indisponível),
# permite tentar novamente sem cadastrar o produto de novo.
focus_id = st.session_state.get('focus_product_id')
auto_error = st.session_state.get('auto_generation_error')
if auto_error and focus_id:
    st.warning('O produto foi salvo, mas os cinco rascunhos ainda não foram criados.')
    st.caption(auto_error)
    if st.button('Tentar gerar os 5 anúncios novamente', type='primary'):
        try:
            target = product(focus_id)
            with st.spinner('Gerando os cinco anúncios com IA…'):
                captions = generate_platform_captions(target)
                save_platform_drafts(focus_id, captions)
            st.session_state.pop('auto_generation_error', None)
            if copywriter.LAST_AI_WARNING:
                st.session_state['flash'] = [('err', f'Rascunhos criados com o texto original do produto porque a IA falhou: {copywriter.LAST_AI_WARNING}')]
            else:
                st.session_state['flash'] = [('ok', 'Os cinco rascunhos foram gerados e salvos. Agora você já pode agendar.')]
            st.rerun()
        except Exception as exc:
            st.error(f'Não foi possível gerar os anúncios: {exc}')

ps = products()
if not ps:
    st.info('Cadastre um produto primeiro.')
    st.stop()

# ----- Agendamento em lote dos rascunhos criados automaticamente -----
all_rows = publications(limit=500)
draft_rows = [x for x in all_rows if x['status'] == 'Rascunho' and x['channel'] in PLATFORMS]
if draft_rows:
    st.subheader('📝 Rascunhos gerados pela IA')
    product_names = {}
    for row in draft_rows:
        product_names[row['product_id']] = f"#{row['product_id']} · {row['product_title'] or 'Produto'}"
    ordered_ids = list(product_names)
    default_index = ordered_ids.index(focus_id) if focus_id in ordered_ids else 0
    selected_pid = st.selectbox(
        'Produto com rascunhos pendentes',
        ordered_ids,
        index=default_index,
        format_func=lambda value: product_names[value],
        key='draft_product_select',
    )
    selected_drafts = [x for x in draft_rows if x['product_id'] == selected_pid]

    default_schedule = datetime.now().replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    d1, d2 = st.columns(2)
    schedule_day = d1.date_input('Data para publicar os selecionados', value=default_schedule.date(), min_value=date.today(), key=f'draft_day_{selected_pid}')
    schedule_hour = d2.time_input('Horário para publicar os selecionados', value=default_schedule.time(), key=f'draft_time_{selected_pid}')

    st.caption('Marque os canais que deseja agendar. Por padrão, todos os rascunhos deste produto ficam selecionados.')
    selected_ids = []
    for row in selected_drafts:
        preview = (row['caption'] or '').replace('\n', ' ')
        if len(preview) > 115:
            preview = preview[:112] + '…'
        checked = st.checkbox(
            f"{row['channel']} — {preview}",
            value=True,
            key=f"select_draft_{row['id']}",
        )
        if checked:
            selected_ids.append(row['id'])
        with st.expander(f"Visualizar texto de {row['channel']}"):
            st.text_area('Texto salvo', row['caption'], height=130, key=f"draft_caption_view_{row['id']}", disabled=True)
            draft_product = product(row['product_id']) or {}
            draft_photos = platform_images(draft_product, row['channel'])
            if row['channel'] == 'stores':
                st.info('stores acompanha somente a primeira imagem do produto.')
            elif row['channel'] == 'YouTube':
                st.caption('Material visual para vídeo/slideshow ou publicação na Comunidade do YouTube.')
            elif row['channel'] == 'TikTok':
                st.caption('Material visual para publicação de fotos/carrossel no TikTok.')
            if draft_photos:
                st.image([str(x) for x in draft_photos], caption=[f'Imagem {i+1}' for i in range(len(draft_photos))], use_container_width=True)
                st.download_button(
                    'Baixar imagens do anúncio' if row['channel'] != 'stores' else 'Baixar imagem de stores',
                    images_zip_bytes(draft_photos) if len(draft_photos) > 1 else draft_photos[0].read_bytes(),
                    file_name=f"imagens_{row['channel'].lower()}_{row['id']}.zip" if len(draft_photos) > 1 else draft_photos[0].name,
                    mime='application/zip' if len(draft_photos) > 1 else 'application/octet-stream',
                    key=f"draft_images_{row['id']}",
                )
            else:
                st.warning('Este produto não tem imagens cadastradas.')

    scheduled_dt = datetime.combine(schedule_day, schedule_hour)
    if st.button(f'📅 Agendar {len(selected_ids)} rascunho(s) selecionado(s)', type='primary', disabled=not selected_ids, use_container_width=True):
        if scheduled_dt <= datetime.now():
            st.error('Escolha uma data e um horário futuros.')
        else:
            when = scheduled_dt.isoformat(timespec='minutes')
            flash = []
            for draft_id in selected_ids:
                schedule_publication(draft_id, when)
                ok, msg = send_for_approval(draft_id)
                flash.append(('ok' if ok else 'err', msg))
            st.session_state['flash'] = flash
            st.rerun()
else:
    st.info('Ainda não há rascunhos de IA aguardando agendamento. Ao salvar um produto, o sistema gera os cinco automaticamente.')

st.divider()
with st.expander('Criar publicação manualmente', expanded=not bool(draft_rows)):
    opts = {f"#{p['id']} · {p['title']}": p['id'] for p in ps}
    pid = opts[st.selectbox('Produto', list(opts), key='manual_product_select')]
    channels = st.multiselect('Canais', CHANNELS, default=[PAGE], key='manual_channels')
    text = st.text_area('Texto', make_caption(product(pid)), height=260, key=f'manual_text_{pid}')
    mode = st.radio('Quando publicar?', ['Agora', 'Agendar'], horizontal=True, key='manual_mode')
    scheduled = None
    if mode == 'Agendar':
        c1, c2 = st.columns(2)
        day = c1.date_input('Data', min_value=date.today(), key='manual_day')
        hour = c2.time_input('Horário', value=time(10, 0), key='manual_hour')
        scheduled = datetime.combine(day, hour)

    if st.button('Publicar agora' if mode == 'Agora' else 'Agendar publicação manual', type='primary', key='manual_publish'):
        if not channels:
            st.error('Selecione ao menos um canal.')
        elif not text.strip():
            st.error('O texto não pode ficar vazio.')
        elif scheduled and scheduled <= datetime.now():
            st.error('Escolha um horário futuro.')
        else:
            flash = []
            when = scheduled.isoformat(timespec='minutes') if scheduled else None
            for ch in channels:
                new_id = add_publication(pid, ch, text, when)
                ok, msg = send_for_approval(new_id)
                flash.append(('ok' if ok else 'err', f'{ch}: {msg}'))
            st.session_state['flash'] = flash
            st.rerun()

st.divider()
st.subheader('Fila de publicações')

queue = [x for x in all_rows if x['status'] in ('Agendado', 'Rascunho', 'Falha', 'Publicando', 'Aguardando aprovação', 'Aprovado', 'Reprovado')]
if not queue:
    st.caption('Nenhuma publicação pendente.')
for x in queue:
    with st.container(border=True):
        st.markdown(f"**{x['product_title']}** · {x['channel']} &nbsp; {badge(x['status'])}", unsafe_allow_html=True)
        if x['scheduled_at']:
            st.caption('Agendado: ' + x['scheduled_at'].replace('T', ' '))
        if x['error']:
            st.error(x['error'])
        p = product(x['product_id']) or {}
        if x['channel'] in (PAGE, 'Facebook', 'Instagram', 'stores', 'YouTube'):
            if x['status'] == 'Publicando':
                st.info('Enviando… atualize a página em instantes.')
            elif x['status'] == 'Aguardando aprovação':
                st.info('Aguardando sua aprovação pelo WhatsApp.')
            elif x['status'] == 'Reprovado':
                st.warning('Publicação reprovada. Ela não será publicada.')
            elif x['status'] != 'Aprovado':
                st.caption('Envie esta publicação para aprovação pelo WhatsApp antes de publicar.')
            else:
                label = {'Instagram': 'Publicar agora no Instagram', 'stores': 'Enviar agora pelo WhatsApp', 'YouTube': 'Publicar agora no YouTube', 'Facebook': 'Publicar agora no Facebook', PAGE: 'Publicar agora no Facebook'}.get(x['channel'], 'Publicar agora')
                if st.button(label, key=f"pub{x['id']}"):
                    ok, msg = publish_item(x['id'])
                    st.session_state['flash'] = [('ok' if ok else 'err', msg)]
                    st.rerun()
        else:
            st.text_area('Texto pronto para copiar', x['caption'], height=130, key=f"txt{x['id']}")
            queue_photos = platform_images(p, x['channel'])
            if queue_photos:
                st.image([str(photo) for photo in queue_photos], caption=[f'Imagem {i+1}' for i in range(len(queue_photos))], use_container_width=True)
                st.download_button(
                    'Baixar imagens do anúncio' if x['channel'] != 'stores' else 'Baixar imagem de stores',
                    images_zip_bytes(queue_photos) if len(queue_photos) > 1 else queue_photos[0].read_bytes(),
                    file_name=f"imagens_{x['channel'].lower()}_{x['id']}.zip" if len(queue_photos) > 1 else queue_photos[0].name,
                    mime='application/zip' if len(queue_photos) > 1 else 'application/octet-stream',
                    key=f"queue_images_{x['id']}",
                )
            if p.get('ml_url'):
                st.link_button('Abrir produto no Mercado Livre', p['ml_url'])
            st.warning('Fluxo assistido: as imagens acima acompanham o rascunho e podem ser baixadas em conjunto. Confira o formato aceito e anexe-as ao publicar no aplicativo da plataforma.')
            if x['status'] == 'Aprovado':
                if st.button('Marcar como divulgado manualmente', key=f"done{x['id']}"):
                    if mark_manual_publication(x['id']):
                        st.success('Publicação marcada como divulgada.')
                    else:
                        st.error('Não foi possível concluir: confirme se a publicação continua aprovada.')
                    st.rerun()
            elif x['status'] == 'Aguardando aprovação':
                st.info('Aguardando sua aprovação pelo WhatsApp.')
            elif x['status'] == 'Reprovado':
                st.warning('Publicação reprovada. Não pode ser marcada como divulgada.')
            else:
                st.caption('A conclusão manual ficará disponível após a aprovação pelo WhatsApp.')
