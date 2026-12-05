import os
import streamlit as st
from modules import llm
from modules.db import init_db, setting, set_setting, secret
from modules.facebook import token_source
from modules.ui import sidebar
from modules.theme import page_header
from modules.youtube import connect_youtube, youtube_connection

st.set_page_config(page_title='Configurações', page_icon='⚙️', layout='wide')
init_db()
sidebar()
page_header('<em>Configurações</em>', 'Conecte Ollama, Gemini, Meta, YouTube e WhatsApp e gerencie páginas e canais. Chaves sensíveis ficam melhor em secrets.toml.', kicker='Sistema')

st.subheader('Inteligência artificial — provedor de texto')
st.caption('Escolha o mecanismo padrão para anúncios, templates de vídeo, trilhas musicais e anúncios com cupom.')
with st.form('ai_provider_form'):
    selected_provider = st.radio(
        'Provedor padrão', options=list(llm.PROVIDERS),
        index=list(llm.PROVIDERS).index(llm.default_provider()),
        format_func=lambda v: 'Llama local (Ollama)' if v == 'ollama' else 'Google Gemini',
        horizontal=True,
    )
    ollama_url_in = st.text_input('Endereço do Ollama', value=llm.ollama_url(),
                                  help='Padrão: http://127.0.0.1:11434 (use 127.0.0.1 em vez de localhost se der erro de conexão).')
    ollama_model_in = st.text_input('Modelo do Ollama', value=llm.ollama_model(),
                                    help='Precisa estar instalado: ollama pull NOME_DO_MODELO')
    if st.form_submit_button('Salvar provedor de IA', type='primary'):
        if not ollama_url_in.strip().startswith(('http://', 'https://')):
            st.error('Informe um endereço HTTP/HTTPS válido para o Ollama.')
        elif not ollama_model_in.strip():
            st.error('Informe o nome do modelo do Ollama.')
        else:
            set_setting('ai_provider', selected_provider)
            set_setting('ollama_url', ollama_url_in.strip().rstrip('/'))
            set_setting('ollama_model', ollama_model_in.strip())
            st.success('Provedor de IA salvo.')

if st.button('Testar Ollama', key='test_ollama'):
    try:
        with st.spinner('Conectando ao Ollama e testando o modelo…'):
            installed, used_url = llm.ollama_models()
            st.success(f'Conectado em {used_url}. Modelos instalados: ' + (', '.join(installed) or 'nenhum'))
            result = llm.ollama_json('Responda somente com o JSON {"ok": true}', temperature=0, timeout=300)
        st.success(f'O modelo {llm.ollama_model()} respondeu corretamente: {result}')
    except Exception as exc:
        st.error(str(exc))

st.divider()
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
st.header('YouTube — conexão padrão do aplicativo')

st.caption(
    'Conexão legada do aplicativo principal. Para os cinco canais independentes, use '
    'a seção Integrações independentes mais abaixo.'
)

if secret("YOUTUBE_CLIENT_ID") and secret("YOUTUBE_CLIENT_SECRET"):
    st.info("Credenciais encontradas em variáveis de ambiente ou secrets.toml. Essa configuração tem prioridade sobre o banco de dados.")
else:
    with st.form("youtube_credentials_form"):
        youtube_client_id = st.text_input(
            "Google Client ID",
            value=setting("youtube_client_id"),
            help="Use uma credencial OAuth do tipo Aplicativo para computador.",
        )
        youtube_client_secret = st.text_input(
            "Google Client Secret",
            value=setting("youtube_client_secret"),
            type="password",
        )
        save_youtube_credentials = st.form_submit_button("Salvar credenciais")

    if save_youtube_credentials:
        if not youtube_client_id.strip() or not youtube_client_secret.strip():
            st.error("Informe o Client ID e o Client Secret.")
        else:
            set_setting("youtube_client_id", youtube_client_id.strip())
            set_setting("youtube_client_secret", youtube_client_secret.strip())
            st.success("Credenciais do YouTube salvas.")

youtube_channel = youtube_connection()

if youtube_channel:
    st.success(f"Canal conectado: {youtube_channel}")
else:
    st.warning("Canal YouTube ainda não conectado.")

if st.button("Conectar canal YouTube", key="connect_youtube_channel"):
    try:
        channel_name = connect_youtube()
        st.success(f"Canal conectado com sucesso: {channel_name}")
    except Exception as exc:
        st.error(f"Não foi possível conectar o YouTube: {exc}")

st.caption(
    "A autorização abre o navegador deste computador. No Google Cloud, "
    "ative a YouTube Data API v3 e configure uma credencial OAuth de "
    "Aplicativo para computador. Para maior segurança, prefira guardar "
    "as credenciais em .streamlit/secrets.toml."
)

st.header('Meta — conexão padrão do aplicativo')
st.write('Configuração legada do aplicativo principal. As cinco integrações compartilháveis de Facebook e Instagram são configuradas na seção Integrações independentes abaixo.')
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

st.divider()
st.subheader('Validação completa das credenciais Meta')
st.caption(
    'Teste somente de leitura: valida o token da Página, confere a conta profissional '
    'do Instagram e, opcionalmente, lista as permissões e páginas acessíveis por um token de usuário.'
)
user_meta_token = st.text_input(
    'Token de usuário da Meta (opcional — necessário para listar permissões e páginas)',
    type='password',
    key='meta_user_token_validation',
    help='Este token é usado apenas durante o teste e não é salvo no banco de dados.'
)
if st.button('Testar credenciais Meta', type='primary', key='test_full_meta_credentials'):
    try:
        from modules.meta import _token as _configured_meta_token, _version as _configured_meta_version
        from modules.meta_credentials import (
            test_page_credentials, test_user_credentials, MetaCredentialsError
        )
        with st.spinner('Validando credenciais na Meta...'):
            page_result = test_page_credentials(
                _configured_meta_token(),
                setting('meta_page_id'),
                setting('meta_ig_user_id'),
                setting('meta_graph_version', _configured_meta_version()),
            )
            st.success(
                f"Token da Página válido. Facebook: "
                f"{page_result['page'].get('name') or page_result['page'].get('id')}."
            )
            if page_result.get('instagram'):
                ig_result = page_result['instagram']
                if ig_result.get('matches_page_link') is True:
                    st.success(f"Instagram válido e vinculado à Página: @{ig_result.get('username') or ig_result.get('id')}.")
                elif ig_result.get('matches_page_link') is False:
                    st.warning(
                        f"Instagram @{ig_result.get('username') or ig_result.get('id')} respondeu, "
                        "mas o ID não corresponde à conta vinculada retornada pela Página."
                    )
                else:
                    st.info(f"Instagram respondeu: @{ig_result.get('username') or ig_result.get('id')}.")
            else:
                st.info('Nenhum ID de Instagram foi configurado para validar.')

        if user_meta_token.strip():
            with st.spinner('Consultando permissões e páginas do token de usuário...'):
                user_result = test_user_credentials(
                    user_meta_token,
                    setting('meta_graph_version', _configured_meta_version()),
                )
            st.success(
                f"Token de usuário válido: "
                f"{user_result['user'].get('name') or user_result['user'].get('id')}."
            )
            st.write('**Permissões retornadas pela Meta**')
            if user_result['permissions']:
                st.dataframe(user_result['permissions'], use_container_width=True)
            else:
                st.warning('A Meta não retornou permissões para esse token.')
            st.write('**Páginas acessíveis por esse token**')
            if user_result['pages']:
                st.dataframe(user_result['pages'], use_container_width=True)
            else:
                st.warning('Nenhuma Página foi retornada. Confira pages_show_list e o acesso do usuário.')
        else:
            st.info(
                'Para consultar a lista de permissões concedidas e todas as páginas acessíveis, '
                'informe também um token de usuário. O token da Página foi validado separadamente.'
            )
    except Exception as exc:
        st.error(f'Falha na validação das credenciais Meta: {exc}')

st.caption('Permissões normalmente necessárias: pages_show_list, pages_read_engagement, pages_manage_posts, instagram_basic e instagram_content_publish. A Meta pode exigir revisão do app e acesso avançado.')
st.info('Importante: o Instagram precisa buscar cada imagem por uma URL pública HTTPS. O app copia as fotos para /app/static/fashion_ads/. A URL acima precisa apontar para esta aplicação, acessível pela internet. localhost não funciona para o servidor da Meta.')
st.markdown('[Meta for Developers](https://developers.facebook.com/) · [Publicação de fotos no Facebook](https://developers.facebook.com/docs/graph-api/reference/page/photos/) · [Instagram API](https://www.postman.com/meta/instagram/documentation/6yqw8pt/instagram-api)')

st.divider()
st.header("Integrações independentes — Meta e YouTube")
st.caption("Configure cinco conexões Meta compartilháveis entre Facebook e Instagram e cinco autorizações OAuth independentes do YouTube.")

from modules.integrations import (
    ensure_integrations, list_integrations, get_integration, save_integration,
    test_meta_integration, connect_youtube_integration, test_youtube_integration,
    integration_sources, disconnect_youtube_integration,
)
ensure_integrations()
meta_tab, youtube_tab = st.tabs(["Meta · 5 integrações", "YouTube · 5 integrações"])

with meta_tab:
    st.info("As credenciais definidas em .streamlit/secrets.toml têm prioridade sobre os valores salvos no banco. O arquivo é lido também pelos workers e scripts.")
    for item in list_integrations("Meta"):
        slot = item["slot"]
        locked = integration_sources("Meta", slot)  # campos vindos do secrets.toml/ambiente
        label_status = "✅" if item.get("meta_access_token") else "⚠️"
        with st.expander(f'{label_status} Meta {slot} · {item.get("name") or "Integração"}', expanded=(slot == 1)):
            if locked:
                names = {"meta_access_token": "token", "meta_page_id": "ID da Página",
                         "instagram_user_id": "ID do Instagram", "graph_version": "versão Graph"}
                st.caption("Definidos em secrets.toml/ambiente (não editáveis aqui): "
                           + ", ".join(names[k] for k in names if k in locked))
            with st.form(f"meta_slot_form_{slot}"):
                name = st.text_input("Nome da integração", item.get("name") or f"Meta {slot}", key=f"meta_name_{slot}")
                page_id_slot = st.text_input("ID da Página Facebook (opcional)", item.get("meta_page_id") or "",
                                             key=f"meta_page_{slot}", disabled="meta_page_id" in locked)
                ig_id_slot = st.text_input("ID profissional do Instagram (opcional)", item.get("instagram_user_id") or "",
                                           key=f"meta_ig_{slot}", disabled="instagram_user_id" in locked)
                graph_version = st.text_input("Versão Graph API", item.get("graph_version") or "v27.0",
                                              key=f"meta_version_{slot}", disabled="graph_version" in locked)
                token = st.text_input("Token de acesso Meta (em branco mantém o atual)", type="password",
                                      key=f"meta_token_{slot}", disabled="meta_access_token" in locked)
                clear_token = st.checkbox("Remover token desta integração", key=f"meta_clear_{slot}",
                                          disabled="meta_access_token" in locked)
                if st.form_submit_button(f"Salvar Meta {slot}"):
                    problems = []
                    for label, value in (("ID da Página", page_id_slot), ("ID do Instagram", ig_id_slot)):
                        if value.strip() and not value.strip().isdigit():
                            problems.append(f"{label} deve conter apenas números.")
                    if problems:
                        for msg in problems:
                            st.error(msg)
                    else:
                        values = {"name": name.strip() or f"Meta {slot}"}
                        # campos travados pelo secrets.toml não são copiados para o banco
                        if "meta_page_id" not in locked:
                            values["meta_page_id"] = page_id_slot.strip()
                        if "instagram_user_id" not in locked:
                            values["instagram_user_id"] = ig_id_slot.strip()
                        if "graph_version" not in locked:
                            values["graph_version"] = graph_version.strip() or "v27.0"
                        if "meta_access_token" not in locked:
                            if clear_token:
                                values["meta_access_token"] = ""
                            elif token.strip():
                                values["meta_access_token"] = token.strip()
                        save_integration("Meta", slot, **values)
                        st.success(f"Integração Meta {slot} salva.")
                        st.rerun()
            if "meta_access_token" in locked:
                st.caption("Token configurado · valor oculto (secrets.toml/ambiente)")
            elif item.get("meta_access_token"):
                st.caption("Token configurado · valor oculto (salvo no banco local)")
            else:
                st.caption("Token pendente · informe acima ou configure em .streamlit/secrets.toml")
            if st.button(f"Testar integração Meta {slot}", key=f"test_meta_slot_{slot}"):
                try:
                    result = test_meta_integration(get_integration("Meta", slot))
                    if result.get("page"):
                        st.success(f'Facebook conectado: {result["page"].get("name") or result["page"].get("id")}')
                    if result.get("instagram"):
                        ig = result["instagram"]
                        st.success(f'Instagram conectado: @{ig.get("username") or ig.get("id")}')
                        if ig.get("matches_page_link") is False:
                            st.warning("O Instagram informado não corresponde à conta vinculada retornada pela Página.")
                    st.info("Teste somente de leitura concluído.")
                except Exception as exc:
                    st.error(f"Falha na integração Meta {slot}: {exc}")

with youtube_tab:
    for item in list_integrations("YouTube"):
        slot = item["slot"]
        yt_status = "✅" if item.get("youtube_channel_name") else "⚠️"
        with st.expander(f'{yt_status} YouTube {slot} · {item.get("name") or "Integração"}', expanded=(slot == 1)):
            with st.form(f"youtube_slot_form_{slot}"):
                name = st.text_input("Nome da integração", item.get("name") or f"YouTube {slot}", key=f"yt_name_{slot}")
                client_id = st.text_input("Google OAuth Client ID", item.get("google_client_id") or "", key=f"yt_client_id_{slot}")
                client_secret = st.text_input("Google OAuth Client Secret (em branco mantém o atual)", type="password", key=f"yt_client_secret_{slot}")
                clear_secret = st.checkbox("Remover Client Secret desta integração", key=f"yt_clear_{slot}")
                if st.form_submit_button(f"Salvar YouTube {slot}"):
                    values = {"name": name.strip() or f"YouTube {slot}", "google_client_id": client_id.strip()}
                    if clear_secret:
                        values["google_client_secret"] = ""
                    elif client_secret.strip():
                        values["google_client_secret"] = client_secret.strip()
                    changed_client = client_id.strip() != (item.get("google_client_id") or "") or bool(client_secret.strip()) or clear_secret
                    save_integration("YouTube", slot, **values)
                    if changed_client and item.get("youtube_channel_name"):
                        st.warning("As credenciais mudaram: reconecte o canal para gerar uma nova autorização.")
                    st.success(f"Credenciais YouTube {slot} salvas.")
                    st.rerun()
            if item.get("youtube_channel_name"):
                st.success(f'Canal autorizado: {item["youtube_channel_name"]} ({item.get("youtube_channel_id") or "ID não informado"})')
            elif not item.get("google_client_id") or not item.get("google_client_secret"):
                st.warning("Configure o Client ID e o Client Secret para autorizar este canal.")
            col_connect, col_test, col_disc = st.columns(3)
            if col_connect.button(f"Conectar canal {slot}", key=f"connect_yt_slot_{slot}"):
                try:
                    with st.spinner("Abrindo autorização Google..."):
                        channel = connect_youtube_integration(slot)
                    st.success(f"Canal YouTube {slot} conectado: {channel}")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Falha ao conectar YouTube {slot}: {exc}")
            if col_test.button(f"Testar canal {slot}", key=f"test_yt_slot_{slot}"):
                try:
                    channel = test_youtube_integration(slot)
                    st.success(f'Conexão válida: {channel["name"]} · {channel["id"]}')
                except Exception as exc:
                    st.error(f"Falha na integração YouTube {slot}: {exc}")
            if col_disc.button(f"Desconectar canal {slot}", key=f"disc_yt_slot_{slot}"):
                try:
                    disconnect_youtube_integration(slot)
                    st.success(f"Autorização do YouTube {slot} removida.")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Falha ao desconectar YouTube {slot}: {exc}")

st.divider()
st.header("Link na Bio — destaque nos anúncios")
st.caption("O destaque entra no topo da legenda de todos os anúncios na hora do envio, valendo para as 10 integrações "
           "(Meta 1-5 e YouTube 1-5). Anúncios já aprovados ou agendados também recebem.")
from modules import bio_link
with st.form("bio_link_form"):
    bio_on = st.checkbox("Adicionar “Link na Bio” em destaque", value=bio_link.enabled())
    bio_text = st.text_area("Texto do destaque", bio_link.block_text(), height=90)
    bio_channels = st.multiselect(
        "Canais que recebem o destaque",
        ["Instagram", "Facebook", "Página do Facebook", "YouTube", "stores"],
        default=[c for c in bio_link.channels() if c in
                 ("Instagram", "Facebook", "Página do Facebook", "YouTube", "stores")],
        help="“stores” são os grupos de WhatsApp; por padrão ficam sem o destaque.")
    if st.form_submit_button("Salvar Link na Bio", type="primary"):
        set_setting("bio_link_enabled", "1" if bio_on else "0")
        set_setting("bio_link_text", bio_text.strip())
        set_setting("bio_link_channels", ",".join(bio_channels))
        st.success("Configuração do Link na Bio salva.")
        st.rerun()
st.info("O link em si precisa estar no campo de site da bio do perfil do Instagram: a API da Meta não permite "
        "alterar a bio. Aqui o app só garante o aviso em destaque em cada postagem.")
with st.expander("Prévia da legenda"):
    st.code(bio_link.apply("✨ Nome do produto\n\nDescrição do anúncio…", "Instagram"), language=None)

st.divider()
from modules.page_manager_ui import render_page_manager
render_page_manager()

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
