"""Exemplo de interface Streamlit para testar token Meta."""
import streamlit as st
from modules.meta_credentials import test_meta_credentials, MetaCredentialsError

st.subheader("Teste de credenciais Meta")
st.caption("Consulta somente leitura. Não publica conteúdo nem altera configurações.")

token = st.text_input("Token de acesso", type="password", key="meta_test_token")
if st.button("Testar credenciais", type="primary"):
    if not token.strip():
        st.warning("Informe o token de acesso.")
    else:
        try:
            result = test_meta_credentials(token)
            st.success(f"Token válido para: {result['user'].get('name') or 'conta Meta'}")
            st.write("**Permissões concedidas**")
            st.dataframe(result["permissions"], use_container_width=True)
            st.write("**Páginas do Facebook e Instagram vinculados**")
            if result["pages"]:
                st.dataframe(result["pages"], use_container_width=True)
            else:
                st.info("Nenhuma página foi retornada. Verifique as permissões do token.")
        except MetaCredentialsError as exc:
            st.error(f"Falha no teste: {exc}")
        except Exception as exc:
            st.error(f"Erro inesperado: {exc}")
