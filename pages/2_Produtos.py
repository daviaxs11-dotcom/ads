import streamlit as st
from pathlib import Path
from modules.db import init_db, products, save_product, archive
from modules.images import split_images, join_images, save_uploads, delete_files
from modules.ui import sidebar, CATEGORIES
from modules.theme import page_header

st.set_page_config(page_title='Produtos', page_icon='📦', layout='wide')
init_db()
sidebar()
page_header('Seu <em>catálogo</em>', 'Edite dados, troque fotos ou arquive produtos que saíram de linha.', kicker='Produtos')
for p in products(st.text_input('Buscar por nome ou categoria')):
    pid = p['id']
    imgs = [i for i in split_images(p.get('images')) if Path(i).is_file()]
    with st.expander(f"#{pid} · {p['title']} · {p['price'] or 'Sem preço'}"):
        with st.form(f'edit{pid}'):
            title = st.text_input('Título', p['title'], key=f't{pid}')
            url = st.text_input('Link Mercado Livre', p['ml_url'] or '', key=f'u{pid}')
            a, b, c = st.columns(3)
            price = a.text_input('Preço', p['price'] or '', key=f'v{pid}')
            cats = CATEGORIES if p['category'] in CATEGORIES or not p['category'] else CATEGORIES + [p['category']]
            category = b.selectbox('Categoria', cats, index=cats.index(p['category']) if p['category'] in cats else 0, key=f'c{pid}')
            color = c.text_input('Cor (opcional)', p['color'] or '', key=f'cor{pid}')
            sizes = st.text_input('Tamanhos, modelos ou variações', p['sizes'] or '', key=f's{pid}')
            desc = st.text_area('Descrição', p['description'] or '', key=f'd{pid}')

            remove = []
            if imgs:
                st.markdown('**Fotos atuais** (marque para remover)')
                cols = st.columns(min(len(imgs), 4))
                for n, img in enumerate(imgs):
                    with cols[n % len(cols)]:
                        st.image(img, use_container_width=True)
                        if st.checkbox('Remover', key=f'rm{pid}_{n}'):
                            remove.append(img)
            new = st.file_uploader('Adicionar fotos', type=['jpg', 'jpeg', 'png', 'webp'],
                                   accept_multiple_files=True, key=f'up{pid}')
            if st.form_submit_button('Salvar alterações', type='primary'):
                if not title.strip():
                    st.error('O título não pode ficar vazio.')
                else:
                    kept = [i for i in imgs if i not in remove]
                    save_product({'title': title.strip(), 'ml_url': url.strip(), 'price': price, 'description': desc,
                                  'category': category, 'color': color, 'sizes': sizes,
                                  'images': join_images(kept + save_uploads(new))}, pid)
                    delete_files(remove)
                    st.rerun()
        if st.button('Arquivar produto', key=f'a{pid}'):
            archive(pid)
            st.rerun()
