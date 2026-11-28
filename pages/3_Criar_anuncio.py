import streamlit as st
from pathlib import Path

from modules.db import init_db, products, product, add_publication, publications, update_publication_caption, save_platform_drafts
from modules.images import split_images, platform_images, images_zip_bytes
from modules.copywriter import generate_platform_captions, PLATFORMS, MODEL
from modules.ui import sidebar
from modules.theme import page_header

st.set_page_config(page_title='Criar anúncios com IA', page_icon='✍️', layout='wide')
init_db()
sidebar()
page_header('Central de <em>anúncios</em> com IA', f'Gere cinco versões personalizadas por canal com Gemini; se a IA não responder, o sistema usa a descrição original do Mercado Livre.', kicker='Criação')

ps = products()
if not ps:
    st.info('Cadastre um produto primeiro.')
    st.stop()

opts = {f"#{p['id']} · {p['title']}": p['id'] for p in ps}
p = product(opts[st.selectbox('Produto', list(opts))])
images = [Path(x) for x in split_images(p.get('images')) if Path(x).is_file()]

left, right = st.columns([1, 1])
with left:
    st.subheader('Dados do produto')
    st.markdown(f"**{p['title']}**")
    st.write(p.get('description') or 'Sem descrição cadastrada.')
    c1, c2 = st.columns(2)
    c1.caption('Preço')
    c1.write(p.get('price') or 'Não informado')
    c2.caption('Categoria')
    c2.write(p.get('category') or 'Não informada')
    extras = [x for x in (f"Cor: {p['color']}" if p.get('color') else '', f"Variações: {p['sizes']}" if p.get('sizes') else '') if x]
    if extras:
        st.caption(' · '.join(extras))
with right:
    st.subheader('Fotos')
    if images:
        st.image(str(images[0]), caption='Primeira foto — usada também em stores', use_container_width=True)
        if len(images) > 1:
            with st.expander(f'Ver as outras {len(images)-1} foto(s)'):
                for img in images[1:]:
                    st.image(str(img), use_container_width=True)
    else:
        st.info('Este produto ainda não tem fotos cadastradas.')

st.divider()
st.subheader('Configurar geração')
a, b = st.columns(2)
include_price = a.checkbox('Incluir preço quando estiver cadastrado', True)
hashtags = b.checkbox('Adicionar hashtags adequadas a cada plataforma', True)

if st.button('✨ Gerar os 5 anúncios', type='primary', use_container_width=True):
    try:
        with st.spinner('Gerando os cinco anúncios com Gemini ou, se indisponível, usando a descrição do Mercado Livre…'):
            generated = generate_platform_captions(p, include_price, hashtags)
            save_platform_drafts(p['id'], generated)
            st.session_state[f'captions_{p["id"]}'] = generated
        st.success('Os cinco anúncios foram criados e salvos como rascunhos. Se o Gemini não respondeu, foi usada a descrição original do Mercado Livre. Revise ou edite cada versão abaixo.')
    except Exception as exc:
        st.error(str(exc))

captions = st.session_state.get(f'captions_{p["id"]}')
if not captions:
    rows = publications(limit=500)
    saved_drafts = {row['channel']: row['caption'] for row in rows
                    if row['product_id'] == p['id'] and row['status'] == 'Rascunho'
                    and row['channel'] in PLATFORMS}
    if all(channel in saved_drafts for channel in PLATFORMS):
        captions = saved_drafts
if captions:
    st.divider()
    st.subheader('Anúncios salvos — edite e atualize cada rascunho')
    tabs = st.tabs(list(PLATFORMS))
    for tab, channel in zip(tabs, PLATFORMS):
        with tab:
            channel_photos = platform_images(p, channel)
            if channel == 'stores':
                st.info('stores utiliza exclusivamente a primeira imagem do produto.')
            elif channel == 'YouTube':
                st.info('As fotos ficam anexadas ao material do anúncio para montar um vídeo/slideshow ou uma publicação na Comunidade do YouTube.')
            elif channel == 'TikTok':
                st.info('As fotos ficam disponíveis para usar em uma publicação de fotos/carrossel do TikTok.')
            elif channel == 'Instagram':
                st.info('As fotos ficam disponíveis para usar em uma publicação ou carrossel do Instagram.')
            if channel_photos:
                st.caption(f'{len(channel_photos)} imagem(ns) incluída(s) no material de {channel}.')
                st.image([str(x) for x in channel_photos], caption=[f'Imagem {i+1}' for i in range(len(channel_photos))], use_container_width=True)
                st.download_button(
                    'Baixar imagens deste anúncio' if channel != 'stores' else 'Baixar imagem de stores',
                    data=images_zip_bytes(channel_photos) if len(channel_photos) > 1 else channel_photos[0].read_bytes(),
                    file_name=f"imagens_{channel.lower()}_produto_{p['id']}.zip" if len(channel_photos) > 1 else channel_photos[0].name,
                    mime='application/zip' if len(channel_photos) > 1 else 'application/octet-stream',
                    key=f'images_{p["id"]}_{channel}',
                )
            else:
                st.warning('Cadastre ao menos uma foto para acompanhar este anúncio.')
            text = st.text_area(
                f'Texto para {channel}',
                value=captions[channel],
                height=260,
                key=f'caption_{p["id"]}_{channel}',
            )
            c1, c2 = st.columns(2)
            c1.download_button(
                'Baixar texto .txt', text,
                file_name=f"{channel.lower()}_produto_{p['id']}.txt",
                mime='text/plain',
                key=f'download_{p["id"]}_{channel}',
                use_container_width=True,
            )
            if c2.button('Salvar alterações do rascunho', key=f'save_{p["id"]}_{channel}', use_container_width=True):
                if not text.strip():
                    st.error('O texto não pode ficar vazio.')
                else:
                    rows = publications(limit=500)
                    existing = next((row for row in rows
                                     if row['product_id'] == p['id'] and row['channel'] == channel
                                     and row['status'] == 'Rascunho'), None)
                    if existing:
                        update_publication_caption(existing['id'], text.strip())
                    else:
                        add_publication(p['id'], channel, text.strip())
                    st.success(f'Rascunho de {channel} atualizado.')
else:
    st.info('Selecione um produto e clique em “Gerar os 5 anúncios”.')
