import os
import streamlit as st
from modules.db import init_db, setting, set_setting, secret
from modules.facebook import token_source
from modules.ui import sidebar
from modules.theme import page_header

st.set_page_config(page_title='Configurações', page_icon='⚙️', layout='wide')
init_db()
sidebar()
page_header('<em>Configurações</em>', 'Conecte Gemini, Meta e WhatsApp. Chaves sensíveis ficam melhor em secrets.toml.', kicker='Sistema')

st.subheader('Google Gemini — inteligência artificial')
st.caption('Modelo utilizado para criar os anúncios: gemini-3.5-flash.')
if os.environ.get('GEMINI_API_KEY') or secret('GEMINI_API_KEY'):
    st.success('Chave Gemini carregada por variável de ambiente ou secrets.toml.')
else:
    st.info('Configure GEMINI_API_KEY em .streamlit/secrets.toml ou informe abaixo.')
with st.form('gemini_config'):
    gemini_key = st.text_input('Chave da API Gemini', type='password', placeholder='Cole sua chave do Google AI Studio')
    clear_gemini = st.checkbox('Remover a chave Gemini salva no banco')
    if st.form_submit_button('Salvar configuração Gemini', type='primary'):
        if clear_gemini:
            set_setting('gemini_api_key', '')
        elif gemini_key.strip():
            set_setting('gemini_api_key', gemini_key.strip())
        st.success('Configuração Gemini atualizada.')
        st.rerun()
st.markdown('Obtenha sua chave no [Google AI Studio](https://aistudio.google.com/apikey).')

st.divider()
st.header('Meta — Facebook e Instagram')
st.write('Use um app da Meta e um token de acesso de Página com as permissões necessárias. A conta do Instagram precisa ser profissional e vinculada à Página.')
source = token_source()
if source == 'env':
    st.success('Token Meta carregado por variável de ambiente ou secrets.toml.')
elif source == 'db':
    st.warning('Existe um token Meta salvo no banco local. Para produção, prefira secrets.toml.')
else:
    st.warning('Token Meta ainda não configurado.')
with st.form('meta_config'):
    page_id = st.text_input('ID da Página do Facebook', setting('meta_page_id'))
    ig_id = st.text_input('ID da conta profissional do Instagram', setting('meta_ig_user_id'))
    graph_version = st.text_input('Versão Graph API', setting('meta_graph_version', 'v27.0'))
    public_base = st.text_input('URL pública HTTPS deste aplicativo (necessária para fotos do Instagram)', setting('meta_public_base_url'), placeholder='https://seu-dominio.com')
    meta_token = st.text_input('Token de acesso da Página (em branco mantém o atual)', type='password')
    clear_meta = st.checkbox('Remover token Meta salvo no banco')
    if st.form_submit_button('Salvar configuração Meta', type='primary'):
        set_setting('meta_page_id', page_id.strip())
        set_setting('meta_ig_user_id', ig_id.strip())
        set_setting('meta_graph_version', graph_version.strip() or 'v27.0')
        set_setting('meta_public_base_url', public_base.strip().rstrip('/'))
        if clear_meta:
            set_setting('meta_page_token', '')
        elif meta_token.strip():
            set_setting('meta_page_token', meta_token.strip())
        st.success('Configuração Meta salva.')
        st.rerun()
col1, col2 = st.columns(2)
if col1.button('Testar conexão Meta', use_container_width=True):
    try:
        from modules.meta import test_connection
        info = test_connection()
        st.success(f"Conectado à Página: {info.get('name', info.get('id'))}.")
    except Exception as exc:
        st.error(f'Falha na conexão Meta: {exc}')
if col2.button('Verificar configuração do Instagram', use_container_width=True):
    try:
        from modules.meta import _token, _version, _check
        import requests
        token = _token()
        ig = setting('meta_ig_user_id')
        if not token or not ig:
            raise RuntimeError('Informe o token e o ID do Instagram.')
        data = _check(requests.get(f'https://graph.facebook.com/{_version()}/{ig}', params={'fields':'id,username','access_token':token}, timeout=30))
        st.success(f"Instagram conectado: @{data.get('username', data.get('id'))} ({data.get('account_type','conta profissional')}).")
    except Exception as exc:
        st.error(f'Falha na verificação do Instagram: {exc}')
st.caption('Permissões normalmente necessárias: pages_show_list, pages_read_engagement, pages_manage_posts, instagram_basic e instagram_content_publish. A Meta pode exigir revisão do app e acesso avançado.')
st.info('Importante: o Instagram precisa buscar cada imagem por uma URL pública HTTPS. O app copia as fotos para /app/static/fashion_ads/. A URL acima precisa apontar para esta aplicação, acessível pela internet. localhost não funciona para o servidor da Meta.')
st.markdown('[Meta for Developers](https://developers.facebook.com/) · [Publicação de fotos no Facebook](https://developers.facebook.com/docs/graph-api/reference/page/photos/) · [Instagram API](https://www.postman.com/meta/instagram/documentation/6yqw8pt/instagram-api)')

st.divider()
st.header('WhatsApp — WAHA no Docker')
st.caption('O WAHA deve estar executando localmente. Depois, conecte seu WhatsApp escaneando o QR Code.')
with st.form('waha_config'):
    waha_url = st.text_input('Endereço do WAHA', setting('waha_base_url', 'http://127.0.0.1:3000'))
    waha_session = st.text_input('Nome da sessão', setting('waha_session', 'default'))
    waha_key = st.text_input('Chave de API do WAHA (em branco mantém a atual)', type='password')
    waha_chat = st.text_input('Destino padrão (telefone com DDI ou ID do grupo)', setting('waha_chat_id'), placeholder='5511999999999@c.us')
    clear_waha = st.checkbox('Remover chave WAHA salva no banco')
    if st.form_submit_button('Salvar configuração WAHA', type='primary'):
        set_setting('waha_base_url', waha_url.strip().rstrip('/'))
        set_setting('waha_session', waha_session.strip() or 'default')
        set_setting('waha_chat_id', waha_chat.strip())
        if clear_waha:
            set_setting('waha_api_key', '')
        elif waha_key.strip():
            set_setting('waha_api_key', waha_key.strip())
        st.success('Configuração WAHA salva.')
        st.rerun()
wa1, wa2 = st.columns(2)
if wa1.button('Testar conexão WAHA', use_container_width=True):
    try:
        from modules.waha import test_connection
        sessions = test_connection()
        st.success(f'WAHA respondeu. Sessões encontradas: {len(sessions) if isinstance(sessions, list) else "OK"}.')
    except Exception as exc:
        st.error(f'Falha na conexão WAHA: {exc}')
if wa2.button('Conectar WhatsApp / gerar QR Code', type='primary', use_container_width=True):
    try:
        from modules.waha import prepare_qr_code
        with st.spinner('Verificando e preparando a sessão do WhatsApp...'):
            status, qr = prepare_qr_code()
        state = status.get('status', 'desconhecido') if isinstance(status, dict) else str(status)
        if state == 'WORKING':
            st.success('Este WhatsApp já está conectado e pronto para uso.')
        elif qr:
            st.success('Sessão pronta. Escaneie o QR Code pelo WhatsApp.')
            st.image(qr, caption='WhatsApp > Aparelhos conectados > Conectar aparelho', width=280)
            st.info('O QR Code expira rapidamente. Se expirar, clique novamente para gerar outro.')
        else:
            st.warning(f'A sessão respondeu com status: {state}. Tente novamente em alguns segundos.')
    except Exception as exc:
        st.error(f'Não foi possível conectar/mostrar o QR Code: {exc}')
        st.caption('A sessão não foi apagada. Se o erro persistir, consulte os logs do WAHA.')

try:
    from modules.waha import session_status
    current = session_status()
    if isinstance(current, dict):
        status = current.get('status', 'desconhecido')
        if status == 'WORKING':
            st.success('WhatsApp conectado e pronto para envio.')
        else:
            st.info(f'Status atual da sessão WAHA: {status}.')
except Exception:
    pass
st.caption('O canal stores envia somente a primeira imagem do produto, acompanhada da legenda, para o destino padrão configurado.')

st.subheader('Cadastro de produtos pelo seu próprio WhatsApp')
st.write('Envie um link público do Mercado Livre no chat pessoal do próprio número conectado. O Vitrine Ads Manager importa os dados, pergunta no WhatsApp somente o que estiver faltando e, quando o cadastro estiver completo, salva o produto e retorna um resumo com os rascunhos gerados.')
with st.form('waha_intake_config'):
    owner_number = st.text_input('Seu número conectado ao WhatsApp (com DDI e DDD)', setting('waha_owner_number'), placeholder='5511999999999', help='Somente mensagens enviadas pelo seu próprio número serão processadas.')
    if st.form_submit_button('Salvar número autorizado'):
        digits = ''.join(ch for ch in owner_number if ch.isdigit())
        if len(digits) < 12 or len(digits) > 15:
            st.error('Informe o número internacional completo, incluindo 55 + DDD + número.')
        else:
            set_setting('waha_owner_number', digits)
            st.success('Número autorizado salvo.')
            st.rerun()

st.subheader('Cadastro em lote pelo WhatsApp')
st.write('Envie vários links do Mercado Livre no seu chat e eles só entram numa fila. Quando você mandar '
         '**INICIAR PROGRAMA**, o sistema processa um por vez, gera os anúncios e devolve tudo para você aprovar em massa.')
with st.form('waha_batch_config'):
    batch_on = st.checkbox('Ativar modo lote (desmarque para voltar ao cadastro link a link)',
                           value=setting('waha_batch_mode', '1') != '0')
    if st.form_submit_button('Salvar modo lote'):
        set_setting('waha_batch_mode', '1' if batch_on else '0')
        st.success('Modo lote ativado.' if batch_on else 'Modo lote desativado: cada link será processado na hora.')
st.code(
    'INICIAR PROGRAMA        processa a fila, um link por vez\n'
    'FILA                    ver o que está esperando   |  LIMPAR FILA\n'
    'CANAIS 1,2,5            1 Facebook, 2 Instagram, 3 TikTok, 4 WhatsApp, 5 YouTube\n'
    'AGENDAR 25/11/2026 14:30  e  INTERVALO 30   (horário do 1º produto e minutos entre eles)\n'
    'APROVAR TUDO            aprova todo o último lote\n'
    'APROVAR TUDO MENOS 41 45  |  APROVAR 41-45  |  REPROVAR 44  |  REPROVAR TUDO\n'
    'AJUDA                   lista os comandos',
    language=None,
)

st.info('Para receber mensagens, configure WAHA com o webhook no arquivo .env.waha e mantenha o servidor de recebimento ativo. Consulte o README: seção “Cadastro pelo WhatsApp pessoal”. O servidor usa a porta 8765 e valida um token secreto no caminho do webhook.')
st.markdown('[WAHA Quick Start](https://waha.devlike.pro/docs/overview/quick-start/) · [Enviar imagens](https://waha.devlike.pro/docs/how-to/send-messages/) · [Sessões e QR Code](https://waha.devlike.pro/docs/how-to/sessions/)')

st.divider()
st.subheader('Mercado Livre — importação sem API')
st.info('A importação lê a página pública do anúncio e, se necessário, tenta renderizá-la com Playwright. Não usa endpoints da API nem exige credenciais OAuth. Se o site bloquear a consulta ou não exibir algum dado, revise os campos manualmente.')

st.divider()
st.subheader('Mercado Livre — diagnóstico das fotos')
st.write('Cole o link (ou só o código `MLB...`) de um anúncio para ver exatamente o que o sistema consegue ler: '
         'quantas fotos, de onde vieram e se foi preciso abrir o navegador.')
with st.form('ml_diag'):
    diag_link = st.text_input('Link ou código do anúncio', placeholder='https://produto.mercadolivre.com.br/MLB-... ou MLB1234567890')
    if st.form_submit_button('Testar leitura do anúncio', type='primary'):
        from modules import mercadolivre as _ml
        with st.spinner('Lendo o anúncio (pode levar até um minuto se o navegador for necessário)…'):
            try:
                found = _ml.fetch_product(diag_link)
            except Exception as exc:
                st.error(f'Não consegui ler: {exc}')
                st.json(getattr(exc, 'debug', {}) or {})
            else:
                dbg = found.get('debug', {})
                st.success(f"{len(found['images'])} foto(s) da galeria · origem: {dbg.get('origem_das_fotos', '?')} · "
                           f"navegador: {dbg.get('navegador', 'não foi preciso')}")
                if found['images']:
                    st.image(found['images'][:5], width=130)
                if found.get('notice'):
                    st.warning(found['notice'])
                with st.expander('Detalhes técnicos'):
                    st.json(dbg)
from modules.browser import available as _browser_available
if not _browser_available():
    st.warning('O navegador de reserva (Playwright) não está instalado. Ele ajuda quando o Mercado Livre bloqueia a '
               'leitura simples. Instale com: `pip install playwright` e `playwright install firefox`.')
