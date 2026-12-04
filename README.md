# Testador de credenciais Meta — KedaStore

Complemento de integração para testar um token da Meta Graph API em modo somente leitura.

## Conteúdo
- `modules/meta_credentials.py`: consulta `/me`, `/me/permissions` e `/me/accounts`.
- `exemplo/bloco_streamlit_meta.py`: exemplo de bloco para a tela de configurações.

## Instalação
1. Copie `modules/meta_credentials.py` para a pasta `modules/` do projeto.
2. Instale a dependência, se ainda não existir: `pip install requests`.
3. Adapte o exemplo de `exemplo/bloco_streamlit_meta.py` à sua página de configurações. O exemplo pressupõe que a raiz do projeto esteja no `PYTHONPATH`.

## Observações importantes
- O teste é somente leitura: não cria publicações, não altera páginas e não salva o token.
- O endpoint `/me/accounts` só retorna páginas e dados do Instagram que o token e as permissões autorizam.
- A versão Graph API está definida como `v23.0` em `modules/meta_credentials.py`; ajuste para a versão habilitada no seu aplicativo Meta.
- Este ZIP é um complemento de código, não uma versão completa do Fashion Ads Manager nem uma integração automática na tela existente.


## Credenciais Meta via secrets.toml

O projeto lê as cinco integrações Meta diretamente de `.streamlit/secrets.toml`.
Esse arquivo é privado, está no `.gitignore` e não deve ser incluído em ZIPs.
Copie `.streamlit/secrets.toml.example` para `.streamlit/secrets.toml` e preencha
os campos necessários. As seções são `[meta_1]` até `[meta_5]`, com `access_token`,
`facebook_page_id`, `instagram_user_id` e `graph_version`. Valores do arquivo têm
prioridade sobre os dados Meta correspondentes no banco local. Os processos Streamlit,
workers e scripts usam o mesmo leitor central.
