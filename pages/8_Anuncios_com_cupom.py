import json
import zlib
from datetime import date, datetime, time, timedelta
from pathlib import Path
from urllib.parse import urlparse

import streamlit as st

from modules import coupon_ads as ca
from modules.db import (
    BASE, init_db, products, product, list_coupons, get_coupon, save_coupon,
    set_coupon_status, delete_coupon, coupon_ad_count, coupon_publications,
    save_coupon_publication, update_coupon_publication_caption, delete_coupon_drafts,
)
from modules.product_validation import validate_social_product
from modules.video_templates import list_templates
from modules.video_generator import preview_frame
from modules.ui import sidebar
from modules.theme import page_header, section, badge, empty_state

st.set_page_config(page_title='Anúncios com cupom', page_icon='🎟️', layout='wide')
init_db()
sidebar()
page_header(
    'Anúncios com <em>cupom</em>',
    'Cadastre o cupom primeiro; depois inclua os anúncios, personalize vídeo e descrição e envie para aprovação.',
    kicker='Promoções',
)

for kind, msg in st.session_state.pop('cpn_flash', []):
    {'ok': st.success, 'warn': st.warning, 'err': st.error}.get(kind, st.info)(msg)

TEMPLATES = list_templates()
EDITABLE = ('Rascunho', 'Agendado', 'Falha')


def flash_and_rerun(items):
    st.session_state['cpn_flash'] = items
    st.rerun()


# ----------------------------------------------------------------------------
# Formulário de cupom (cadastro e edição)
# ----------------------------------------------------------------------------
def coupon_form(key, c=None):
    """Devolve (dados, erro) quando enviado; (None, None) enquanto não enviado."""
    editing = c is not None
    kinds = list(ca.DISCOUNT_TYPES)
    with st.form(key, clear_on_submit=not editing):
        code = st.text_input(
            'Código digitável (opcional)', value=(c.get('code') or '') if editing else '',
            disabled=bool(editing and c.get('code')), max_chars=20,
            help='Preencha somente se o cliente precisar digitar um código. O ID externo não é um código.')
        external_id = st.text_input(
            'ID externo do cupom (opcional)', value=(c.get('external_id') or '') if editing else '',
            help='Identificador da oferta na plataforma; não é o código que o cliente digita.')
        redemption_url = st.text_input(
            'Link de resgate (opcional)', value=(c.get('redemption_url') or '') if editing else '',
            placeholder='https://...')
        kind = st.selectbox(
            'Tipo de benefício', kinds, format_func=lambda k: ca.DISCOUNT_TYPES[k],
            index=kinds.index(c['discount_type']) if editing and c['discount_type'] in kinds else 0)
        a, b = st.columns(2)
        value = a.number_input(
            'Valor do desconto (% ou R$)', min_value=0.0, step=1.0,
            value=float(c['discount_value'] or 0) if editing else 0.0,
            help='Usado nos tipos Porcentagem e Valor fixo.')
        label = b.text_input(
            'Benefício (somente para "Outro benefício")', value=(c['discount_label'] or '') if editing else '',
            max_chars=20, placeholder='Ex.: Frete grátis',
            help='Texto curto: aparece inteiro no ticket do vídeo. Detalhes (ex.: "acima de R$ 99") vão em Condições.')
        m1, m2 = st.columns(2)
        min_purchase = m1.number_input(
            'Compra mínima (R$) — 0 = sem mínimo', min_value=0.0, step=10.0,
            value=float(c['min_purchase'] or 0) if editing else 0.0)
        current_valid = ca.validity_date(c) if editing else None
        has_validity = m2.checkbox('Tem data de validade', value=bool(current_valid))
        valid_until = m2.date_input('Válido até', value=current_valid or (date.today() + timedelta(days=30)))
        conditions = st.text_area(
            'Condições (opcional)', value=(c['conditions'] or '') if editing else '', height=80,
            placeholder='Ex.: Não cumulativo com outras promoções.')
        sent = st.form_submit_button('Salvar alterações' if editing else 'Cadastrar cupom', type='primary')

    if not sent:
        return None, None

    if editing and c.get('code'):
        norm = c['code']
    elif code.strip():
        norm, err = ca.normalize_code(code)
        if err:
            return None, err
    else:
        norm = None
    external_id = external_id.strip() or None
    redemption_url = redemption_url.strip() or None
    if external_id and not external_id.isdigit():
        return None, 'O ID externo deve conter somente números.'
    if redemption_url:
        parsed = urlparse(redemption_url)
        if parsed.scheme not in ('http', 'https') or not parsed.netloc:
            return None, 'Informe um link de resgate válido iniciado por http:// ou https://.'
    if not norm and not (external_id and redemption_url):
        return None, 'Informe um código digitável ou, para cupom por link, o ID externo e o link de resgate.'
    if kind == 'percent' and not 0 < value <= 100:
        return None, 'Informe uma porcentagem entre 0,01 e 100.'
    if kind == 'fixed' and value <= 0:
        return None, 'Informe o valor do desconto em reais.'
    if kind == 'custom' and not label.strip():
        return None, 'Descreva o benefício (ex.: Frete grátis).'
    if has_validity and not editing and valid_until < date.today():
        return None, 'A data de validade já passou.'
    return {
        'code': norm,
        'external_id': external_id,
        'redemption_url': redemption_url,
        'discount_type': kind,
        'discount_value': value if kind != 'custom' else None,
        'discount_label': label.strip() if kind == 'custom' else '',
        'min_purchase': min_purchase or None,
        'valid_until': valid_until.isoformat() if has_validity else None,
        'conditions': conditions.strip(),
    }, None


tab1, tab2, tab3 = st.tabs(['1 · Cupons', '2 · Incluir anúncios', '3 · Vídeo, aprovação e status'])

# ============================================================================
# ABA 1 — CUPONS
# ============================================================================
with tab1:
    section('Etapa 1', 'Cadastre o cupom', 'O cupom precisa existir antes de qualquer anúncio.')
    with st.expander('➕ Novo cupom', expanded=not list_coupons()):
        data, error = coupon_form('cpn_new')
        if error:
            st.error(error)
        elif data:
            try:
                save_coupon(data)
                flash_and_rerun([('ok', f"Cupom {ca.coupon_display_name(data)} cadastrado. Agora inclua os anúncios na aba 2.")])
            except ValueError as exc:
                st.error(str(exc))

    section('Seus cupons', 'Cupons cadastrados')
    all_coupons = list_coupons()
    if not all_coupons:
        empty_state('Nenhum cupom ainda', 'Cadastre o primeiro cupom acima.')
    for c in all_coupons:
        usable, reason = ca.coupon_is_usable(c)
        status = c['status'] if (usable or c['status'] != 'Ativo') else 'Vencido'
        ads = coupon_ad_count(c['id'])
        with st.container(border=True):
            h1, h2 = st.columns([4, 1])
            h1.markdown(f"**🎟️ {ca.coupon_display_name(c)}** · {ca.discount_label(c)}")
            h2.markdown(badge(status), unsafe_allow_html=True)
            details = [ca.validity_text(c) or 'Sem validade definida', f'{ads} anúncio(s)']
            if c.get('external_id'):
                details.append(f"ID externo: {c['external_id']}")
            if c.get('redemption_url'):
                details.append(f"Link de resgate: {c['redemption_url']}")
            if ca.coupon_conditions_text(c):
                details.append(ca.coupon_conditions_text(c))
            st.caption(' · '.join(details))

            b1, b2, b3 = st.columns(3)
            if c['status'] == 'Ativo':
                if b1.button('Inativar', key=f"cpn_off_{c['id']}", use_container_width=True):
                    set_coupon_status(c['id'], 'Inativo')
                    st.rerun()
            elif b1.button('Reativar', key=f"cpn_on_{c['id']}", use_container_width=True):
                set_coupon_status(c['id'], 'Ativo')
                st.rerun()
            if b3.button('Excluir', key=f"cpn_del_{c['id']}", use_container_width=True, disabled=ads > 0,
                         help='Cupom com anúncios não pode ser excluído; inative-o.' if ads else None):
                delete_coupon(c['id'])
                st.rerun()
            with b2.popover('Editar', use_container_width=True):
                new_data, err = coupon_form(f"cpn_edit_form_{c['id']}", c)
                if err:
                    st.error(err)
                elif new_data:
                    save_coupon(new_data, c['id'])
                    flash_and_rerun([('ok', f"Cupom {ca.coupon_display_name(c)} atualizado. Descrições e vídeos já salvos "
                                            "não mudam sozinhos: gere-os novamente se necessário.")])

# ============================================================================
# ABA 2 — INCLUIR ANÚNCIOS
# ============================================================================
with tab2:
    section('Etapa 2', 'Inclua os anúncios do cupom', 'Escolha produtos e canais e personalize a descrição do anúncio.')
    usable_coupons = [c for c in list_coupons(only_active=True) if ca.coupon_is_usable(c)[0]]
    ps = products()
    if not usable_coupons:
        st.info('Cadastre (ou reative) um cupom válido na aba “1 · Cupons” antes de incluir anúncios.')
    elif not ps:
        st.info('Cadastre um produto primeiro.')
    else:
        cmap = {c['id']: c for c in usable_coupons}
        pmap = {p['id']: p for p in ps}
        cid = st.selectbox('Cupom', list(cmap), key='cpn_pick',
                           format_func=lambda i: f"{ca.coupon_display_name(cmap[i])} · {ca.discount_label(cmap[i])}")
        c = cmap[cid]

        pids = st.multiselect(
            'Produtos que terão anúncio com este cupom', list(pmap), key=f'cpn_products_{cid}',
            format_func=lambda i: f"#{i} · {pmap[i]['title']} · {pmap[i].get('price') or 'sem preço'}")
        channels = st.multiselect('Canais', list(ca.CHANNELS), default=list(ca.CHANNELS), key=f'cpn_channels_{cid}')

        # ---------------- Descrição ----------------
        st.markdown('#### ✍️ Descrição do anúncio')
        mode = st.radio(
            'Como criar a descrição?', ['ia', 'modelo'], horizontal=True, key=f'cpn_mode_{cid}',
            format_func=lambda m: 'Gerar com IA (com minhas orientações)' if m == 'ia' else 'Usar meu próprio modelo de texto')
        guidance, template = '', ''
        if mode == 'ia':
            guidance = st.text_area(
                'Orientações para a IA (opcional)', key=f'cpn_guid_{cid}', height=90,
                placeholder='Ex.: tom descontraído, falar com público feminino, destacar o conforto.')
        else:
            template = st.text_area(
                'Seu modelo de texto', value=ca.DEFAULT_TEMPLATE_TEXT, height=210, key=f'cpn_tpl_{cid}',
                help='Variáveis: {produto} {cupom} {link_cupom} {desconto} {validade} {condicoes} {preco} {link}')
            st.caption('Variáveis disponíveis: {produto} {cupom} {link_cupom} {desconto} {validade} {condicoes} {preco} {link}')
            unknown = ca.unknown_variables(template)
            if unknown:
                st.warning('Variável(is) não reconhecida(s), que ficariam escritas no texto: '
                           + ', '.join('{' + u + '}' for u in unknown))
        o1, o2, o3 = st.columns(3)
        include_price = o1.checkbox('Incluir preço', True, key=f'cpn_price_{cid}')
        include_link = o2.checkbox('Incluir link do produto', True, key=f'cpn_link_{cid}')
        hashtags = o3.checkbox('Hashtags (modo IA)', True, key=f'cpn_tags_{cid}', disabled=mode != 'ia')

        if st.button('✍️ Gerar descrições', disabled=not (pids and channels), key=f'cpn_gen_{cid}'):
            warnings = []
            with st.spinner('Criando as descrições com o cupom…'):
                for pid in pids:
                    texts, warn = ca.generate_coupon_captions(
                        pmap[pid], c, channels, mode, guidance, template, include_price, hashtags, include_link)
                    for ch, text in texts.items():
                        st.session_state[f'cpn_cap_{cid}_{pid}_{ch}'] = text
                    if warn:
                        warnings.append(f'#{pid}: {warn}')
            for w in warnings:
                st.warning(w)

        for pid in pids:
            keys = [(ch, f'cpn_cap_{cid}_{pid}_{ch}') for ch in channels if f'cpn_cap_{cid}_{pid}_{ch}' in st.session_state]
            if not keys:
                continue
            with st.expander(f"Descrições — #{pid} · {pmap[pid]['title']}", expanded=len(pids) == 1):
                for sub, (ch, key) in zip(st.tabs([k[0] for k in keys]), keys):
                    with sub:
                        st.text_area(f'Texto para {ch}', key=key, height=230)
        if pids and channels and not any(f'cpn_cap_{cid}_{pid}_{ch}' in st.session_state for pid in pids for ch in channels):
            st.caption('Clique em “Gerar descrições” para criar e revisar os textos antes de salvar. '
                       'A instrução correta de resgate (código ou link) é sempre mantida no texto.')

        st.markdown('#### 🖼️ Mídia do anúncio')
        st.info('O anúncio com cupom utilizará a foto original do produto. Não será criado vídeo especial. '
                'A personalização ficará na descrição de cada canal.')

        # ---------------- Salvar ----------------
        st.divider()
        if st.button('💾 Salvar anúncios como rascunho', type='primary', use_container_width=True,
                     disabled=not (pids and channels), key=f'cpn_save_{cid}'):
            results, counts = [], {'criado': 0, 'atualizado': 0, 'ignorado': 0}
            opts_json = json.dumps({}, ensure_ascii=False)
            for pid in pids:
                p = pmap[pid]
                errors, _ = validate_social_product(p, BASE, BASE / 'data' / 'images')
                if errors:
                    results.append(('err', f"#{pid} {p['title']}: não incluído — " + '; '.join(errors)))
                    continue
                for ch in channels:
                    text = (st.session_state.get(f'cpn_cap_{cid}_{pid}_{ch}') or '').strip()
                    if not text:
                        results.append(('err', f'#{pid} {ch}: gere a descrição antes de salvar.'))
                        continue
                    _, action = save_coupon_publication(cid, pid, ch, ca.ensure_coupon_in_caption(text, c), opts_json)
                    counts[action] += 1
            summary = ', '.join(f'{n} {k}(s)' for k, n in counts.items() if n)
            if summary:
                msg = f'Anúncios com o cupom {ca.coupon_display_name(c)}: {summary}.'
                if counts['ignorado']:
                    msg += ' Os ignorados já foram enviados para aprovação ou publicados e não são alterados.'
                results.insert(0, ('ok', msg + ' Vá para a aba “3 · Aprovação e status”.'))
            flash_and_rerun(results)

# ============================================================================
# ABA 3 — VÍDEO, APROVAÇÃO E STATUS
# ============================================================================
def render_group(c, pid, rows, usable):
    p = product(pid) or {}
    editable = [r for r in rows if r['status'] in EDITABLE]
    unsent = [r for r in rows if r['status'] == 'Aguardando aprovação' and not r.get('approval_sent_at')]
    waiting = [r for r in rows if r['status'] == 'Aguardando aprovação' and r.get('approval_sent_at')]

    with st.container(border=True):
        st.markdown(f"**#{pid} · {p.get('title') or 'Produto'}**")
        st.markdown(' &nbsp; '.join(f"{r['channel']} {badge(r['status'])}" for r in rows), unsafe_allow_html=True)
        st.caption("Mídia: foto original do produto · Texto: descrição personalizada")

        if p.get('images'):
            try:
                from modules.images import split_images
                from pathlib import Path
                photos = [x for x in split_images(p.get('images')) if Path(x).is_file()]
                if photos:
                    st.image(photos[0], width=220)
            except Exception:
                pass

        for r in rows:
            if r['error']:
                st.error(f"{r['channel']}: {r['error']}")
            if r['status'] in EDITABLE:
                key = f"cpn_edit_{r['id']}_{zlib.crc32((r['caption'] or '').encode()):08x}"
                text = st.text_area(f"Descrição — {r['channel']} (#{r['id']})",
                                    value=r['caption'] or '', height=170, key=key)
                if st.button('Salvar descrição', key=f"cpn_savecap_{r['id']}"):
                    try:
                        saved = update_coupon_publication_caption(r['id'], ca.ensure_coupon_in_caption(text, c))
                        outcome = (('ok', f"Descrição de {r['channel']} salva.") if saved else
                                   ('err', 'Este anúncio já foi enviado e não pode mais ser editado.'))
                    except ValueError as exc:
                        outcome = ('err', str(exc))
                    flash_and_rerun([outcome])
            else:
                with st.expander(f"{r['channel']} (#{r['id']}) — {r['status']}"):
                    st.write(r['caption'])

        if editable or unsent:
            st.markdown('**Quando publicar depois de aprovado?**')
            when_mode = st.radio('Publicação', ['Assim que eu aprovar', 'Agendar'], horizontal=True,
                                 key=f"cpn_when_{c['id']}_{pid}", label_visibility='collapsed')
            when = None
            if when_mode == 'Agendar':
                default = datetime.now().replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
                w1, w2 = st.columns(2)
                day = w1.date_input('Data', value=default.date(), min_value=date.today(), key=f"cpn_day_{c['id']}_{pid}")
                hour = w2.time_input('Horário', value=default.time(), key=f"cpn_hour_{c['id']}_{pid}")
                when = datetime.combine(day, hour)

            g1, g2 = st.columns(2)
            if g1.button('📲 Enviar descrição e foto para aprovação', type='primary',
                         key=f"cpn_send_{c['id']}_{pid}", use_container_width=True,
                         disabled=not (usable and (editable or unsent))):
                if when and when <= datetime.now():
                    st.error('Escolha uma data e um horário futuros.')
                else:
                    ok, msg = ca.send_group_to_approval(
                        c['id'], pid, when.isoformat(timespec='minutes') if when else None
                    )
                    flash_and_rerun([('ok' if ok else 'err', msg)])
            drafts = [r['id'] for r in rows if r['status'] == 'Rascunho']
            if g2.button('🗑️ Remover rascunhos', key=f"cpn_rm_{c['id']}_{pid}",
                         use_container_width=True, disabled=not drafts):
                n = delete_coupon_drafts(drafts)
                flash_and_rerun([('ok', f'{n} rascunho(s) removido(s).')])
        if waiting:
            ids = ' '.join(str(r['id']) for r in waiting)
            st.info(f'Aguardando sua aprovação pelo WhatsApp. Responda: APROVAR {ids}')


with tab3:
    section('Etapa 3', 'Aprovação e status', 'A foto do produto acompanha a descrição personalizada. Nada é publicado sem sua aprovação pelo WhatsApp.')
    every = list_coupons()
    if not every:
        st.info('Cadastre um cupom na aba 1.')
    else:
        cmap3 = {c['id']: c for c in every}
        sel = st.selectbox('Cupom', list(cmap3), key='cpn_view',
                           format_func=lambda i: f"{ca.coupon_display_name(cmap3[i])} · {ca.discount_label(cmap3[i])}")
        c = cmap3[sel]
        usable, reason = ca.coupon_is_usable(c)
        if not usable:
            st.warning(reason + ' Anúncios deste cupom não podem ser enviados para aprovação nem publicados.')
        pubs = coupon_publications(sel)
        if not pubs:
            empty_state('Este cupom ainda não tem anúncios', 'Inclua os anúncios na aba “2 · Incluir anúncios”.')
        else:
            groups = {}
            for r in pubs:
                groups.setdefault(r['product_id'], []).append(r)
            for pid, rows in groups.items():
                render_group(c, pid, rows, usable)
