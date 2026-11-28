# Vitrine Ads Manager

Aplicação Streamlit para cadastrar produtos de qualquer segmento, fotos, links do Mercado Livre e preparar/publicar anúncios no Facebook.

## Instalação no Linux

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip unzip
unzip fashion_ads_manager.zip
cd fashion_ads_manager
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
playwright install firefox          # navegador Firefox usado na importação do Mercado Livre
sudo .venv/bin/playwright install-deps firefox   # só se faltarem bibliotecas do sistema
streamlit run app.py
```

Acesse `http://localhost:8501`.

## Funcionalidades
- Cadastro de produtos, preços, descrição, categoria, cor, tamanhos, links e várias imagens.
- Banco SQLite local.
- Geração de cinco anúncios personalizados por produto com Google Gemini 3.5 Flash: Facebook, Instagram, TikTok, stores e YouTube.
- Ao salvar um produto, geração automática dos cinco anúncios e gravação individual como rascunhos (Facebook, Instagram, TikTok, stores e YouTube).
- Redirecionamento automático para Agendar e publicar, com agendamento em lote dos rascunhos do produto.
- Em stores, a interface disponibiliza somente a primeira foto do produto.
- Fila, agendamento e histórico.
- Publicação em Página do Facebook pela Meta Graph API quando token e permissões estiverem configurados.
- Fluxo assistido para grupos e Marketplace.


## Geração automática de anúncios com Gemini
Ao salvar um produto em **Cadastrar produto**, o sistema usa os dados salvos e a descrição importada do Mercado Livre como base principal para gerar cinco textos específicos: Facebook, Instagram, TikTok, stores e YouTube. Os cinco anúncios são gravados individualmente como **Rascunho** e o sistema abre automaticamente **Agendar e publicar**. Nessa tela, selecione os canais e escolha uma data e um horário para agendar os rascunhos em lote. Também é possível revisar cada texto antes de agendar.

A página **Criar anúncio** continua disponível para regenerar os textos e editar rascunhos já salvos. Em **stores**, a interface disponibiliza exclusivamente a primeira foto do produto.

Configure a chave em **Configurações → Google Gemini** ou, de forma recomendada, defina `GEMINI_API_KEY` no ambiente ou em `.streamlit/secrets.toml`. O modelo utilizado é `gemini-3.5-flash`. Gere sua chave em https://aistudio.google.com/apikey. Se salvar a chave diretamente no painel, ela ficará no banco SQLite local; prefira secrets/variável de ambiente para maior segurança.

A geração dos textos é independente da publicação. Com as credenciais e permissões corretas, Facebook, Instagram e WhatsApp (`stores`) podem ser publicados automaticamente pelo agendador. TikTok e YouTube continuam em fluxo assistido: revise o texto e as imagens na fila e conclua a publicação na plataforma correspondente.

## Cadastro pelo link do Mercado Livre
Em **Cadastrar produto**, cole o link do anúncio e pressione Enter. O app tenta importar título, preço, categoria, cor, tamanhos, fotos e a descrição que estiver disponível na página pública. Para a descrição, procura o bloco HTML do anúncio, lê o texto do DOM renderizado pelo Firefox, examina dados estruturados/JSON embutidos e, por último, usa metadados públicos como alternativa. **Não é necessário configurar token OAuth para essa tentativa de scraping.** Se o Mercado Livre não incluir a descrição na página ou bloquear a consulta, o campo permanece editável para você colar/revisar manualmente. O importador não tenta contornar CAPTCHA nem acessar conteúdo privado.

A extração por página é uma tentativa de melhor esforço: o Mercado Livre pode alterar o HTML, carregar o conteúdo somente em algumas sessões ou limitar consultas automatizadas. A leitura depende do HTML público e pode falhar se o Mercado Livre alterar a página ou limitar consultas automatizadas; por isso, não há garantia de que todos os campos estejam sempre disponíveis. Consulte https://developers.mercadolivre.com.br/devcenter/boas-praticas-para-usar-a-plataforma e https://developers.mercadolivre.com.br/pt_br/relatorios-de-faturamento/descricao-de-produtos.

As fotos são baixadas na **maior resolução disponível** e convertidas para JPEG. Fotos encontradas na página que talvez sejam de outros produtos aparecem à parte, desmarcadas. Links de perfil, lista ou afiliado (que abrem um cartão com o botão "Ir para produto") são seguidos automaticamente até a página real do produto. A importação tenta primeiro uma consulta HTTP simples. Se a página vier incompleta, tenta ler o DOM renderizado com Firefox headless; isso exige `playwright install firefox`. Se o site bloquear a leitura, use **Enviar a página salva**: salve a página do produto pelo navegador (Ctrl+S, HTML completo) e envie o arquivo para o importador. Campos ausentes permanecem editáveis e o painel informa o que não foi encontrado.

## Integrações de publicação: Meta + WAHA

### WAHA local (Docker)

1. Instale e inicie o Docker Desktop.
2. Na pasta do projeto, copie `.env.waha.example` para `.env.waha`.
3. Edite `.env.waha` e defina `WAHA_API_KEY`, `WAHA_DASHBOARD_USERNAME` e `WAHA_DASHBOARD_PASSWORD` com valores fortes.
4. Inicie o serviço com:

   ```bash
   docker compose --env-file .env.waha -f docker-compose.waha.yml up -d
   ```

5. Em **Configurações > WhatsApp — WAHA**, informe `http://127.0.0.1:3000`, a mesma chave `WAHA_API_KEY`, o destino padrão e clique em **Conectar WhatsApp / gerar QR Code**.
6. No WhatsApp do celular: **Aparelhos conectados > Conectar aparelho** e leia o QR Code.

A sessão é persistida no volume Docker `waha_sessions`. O canal `stores` (apresentado como WhatsApp na interface) envia a legenda e somente a primeira foto para o destino configurado. Para telefone, use DDI + DDD + número seguido de `@c.us` (ex.: `5511999999999@c.us`). Grupos usam o respectivo identificador de grupo. O WAHA automatiza uma sessão do WhatsApp Web; não é a API oficial WhatsApp Business Cloud. Use por sua conta e risco, respeite os termos aplicáveis e envie mensagens somente a destinatários que aceitaram recebê-las. Evite disparos em massa.

### Meta (Facebook e Instagram)

1. Crie/configure um aplicativo em [Meta for Developers](https://developers.facebook.com/).
2. Gere um token de acesso de Página com as permissões solicitadas pela Meta: `pages_show_list`, `pages_read_engagement`, `pages_manage_posts`, `instagram_basic` e `instagram_content_publish`.
3. Vincule uma conta Instagram profissional (Business/Creator) à Página do Facebook.
4. Em **Configurações > Meta**, preencha ID da Página, ID da conta profissional do Instagram, token e versão Graph API.
5. Para o Instagram, publique o Vitrine Ads Manager em uma URL pública HTTPS e informe essa URL no campo **URL pública HTTPS deste aplicativo**. O sistema copia as imagens para `static/fashion_ads/`, servidas pelo Streamlit em `/app/static/...`; a Meta precisa conseguir buscar essas URLs publicamente. `localhost` e IP privado não funcionam para a Meta.
6. Use **Testar conexão Meta** e **Verificar configuração do Instagram**.

O Facebook recebe upload multipart direto do app. Para Instagram, a API da Meta busca as fotos por URL pública HTTPS; portanto, a publicação no Instagram só funcionará quando o app estiver acessível pela internet via HTTPS. A Meta pode exigir App Review / Advanced Access antes de liberar publicação para contas externas.

### Agendador

As publicações agendadas para Página do Facebook, Instagram e `stores` (WhatsApp) são processadas pelo agendador. A interface inicia um worker em segundo plano enquanto o Streamlit estiver ativo; para operação mais confiável, execute também `python run_scheduler.py` em um terminal/serviço separado. O computador precisa permanecer ligado, conectado à internet e com Docker/WAHA ativo. O agendador não deve ser considerado um serviço de nuvem se o computador for desligado.

**Segurança:** não envie tokens, chaves ou senhas pelo chat. Use `.streamlit/secrets.toml` / variáveis de ambiente e mantenha `.env.waha` e `secrets.toml` fora de backups públicos e do Git.

### Como as fotos do anúncio são obtidas (sem API, sem CNPJ)

Nenhuma conta de desenvolvedor é necessária. O sistema lê a página pública do anúncio e pega **somente a galeria daquele anúncio**, na ordem em que o Mercado Livre mostra (até 10 fotos), ignorando carrosséis de produtos recomendados. Depois baixa cada foto na maior resolução disponível.

1. **Leitura simples** (rápida). Se a galeria vier completa, é isso.
2. **Navegador de reserva**: se a leitura simples vier incompleta (por exemplo só a foto principal) ou o site bloquear, o sistema abre a página num navegador de verdade (Firefox ou, se não houver, Chromium), passa o mouse pelas miniaturas para carregar todas as fotos e lê de novo. Isso exige `playwright install firefox`.
3. **Plano C**: em **Cadastrar produto > Enviar a página salva**, envie o HTML salvo com Ctrl+S, ou anexe as fotos manualmente.

No campo do link você também pode digitar só o código do anúncio (`MLB1234567890`). Para conferir o que o sistema enxerga em qualquer anúncio, use **Configurações > Mercado Livre — diagnóstico das fotos**. A importação não utiliza a API oficial nem exige rota de API, Client ID, Client Secret ou token OAuth.

### Cadastro de produtos pelo seu próprio WhatsApp

#### Modo lote: vários links, uma aprovação em massa

O modo lote vem ligado (Configurações > Cadastro em lote pelo WhatsApp). Funciona assim, sempre no seu chat pessoal:

1. Envie links do Mercado Livre, quantos quiser (juntos ou em mensagens separadas). Eles só entram numa fila; nada é consultado ainda.
2. Envie **INICIAR PROGRAMA**. O sistema olha um link por vez: importa o produto, gera os anúncios com o Gemini e deixa cada um *Aguardando aprovação*. Para cada produto você recebe a foto, o texto de cada canal e o ID de cada anúncio.
3. No fim vem um resumo (prontos, com atenção, falhas). Então aprove em massa:

| Comando | Efeito |
|---|---|
| `APROVAR TUDO` | aprova todos os anúncios do último lote |
| `APROVAR TUDO MENOS 41 45` | aprova o lote, exceto esses IDs |
| `APROVAR 41-45` ou `APROVAR 41 42 43` | aprova um intervalo ou uma lista |
| `REPROVAR 44` / `REPROVAR TUDO` | reprova |
| `PUBLICAR 41` | aprova e publica na hora um anúncio |

Outros comandos: `FILA`, `LIMPAR FILA`, `CANAIS 1,2,5` (padrão: todos), `AGENDAR 25/11/2026 14:30` e `INTERVALO 30` (publicações escalonadas a cada 30 min), `AJUDA`.

Observações: links com problema (bloqueio do Mercado Livre, sem foto) não interrompem o lote e aparecem no resumo; reenviar o link de um produto já cadastrado reaproveita o produto. Links enviados durante um lote ficam para o próximo `INICIAR PROGRAMA`. Se o servidor reiniciar no meio, os links pendentes voltam à fila. Nada é publicado sem sua aprovação.


O aplicativo também pode receber um link do Mercado Livre enviado no chat pessoal do próprio número conectado ao WAHA. Ele importa o anúncio, pergunta pelo WhatsApp os campos que não conseguiu identificar, aceita uma foto enviada como anexo e, quando os dados obrigatórios estiverem completos, salva o produto, tenta gerar os cinco rascunhos e devolve um resumo no mesmo chat.

1. Em **Configurações > WhatsApp**, conecte a sessão WAHA pelo QR Code.
2. Em **Cadastro de produtos pelo seu próprio WhatsApp**, salve seu número completo com DDI e DDD (ex.: `5511999999999`). O processamento aceita somente mensagens `fromMe=true` do número autorizado.
3. Copie `.env.waha.example` para `.env.waha` e defina `WAHA_WEBHOOK_TOKEN` com uma chave aleatória longa. Use exatamente o mesmo token no final da `WHATSAPP_HOOK_URL`, por exemplo:
   `WHATSAPP_HOOK_URL=http://host.docker.internal:8765/webhook/SEU_TOKEN_LONGO`
   `WHATSAPP_HOOK_EVENTS=message.any`
4. No Linux, o `docker-compose.waha.yml` já inclui o alias `host.docker.internal` via `host-gateway`. Reinicie o WAHA para aplicar o webhook:
   `docker compose -f docker-compose.waha.yml up -d --force-recreate`
5. Em outro terminal, na pasta do projeto, inicie o receptor:
   `python run_whatsapp_webhook.py`
6. Deixe o Streamlit, o receptor e o Docker/WAHA ativos. Envie o link do Mercado Livre para o chat pessoal do próprio número conectado.

O receptor fica na porta `8765`; o endpoint exige o token configurado no caminho do webhook. Não exponha essa porta diretamente à internet sem HTTPS e proteção adicional. Para uso remoto, publique o endpoint por um proxy HTTPS seguro e ajuste `WHATSAPP_HOOK_URL`. O WAHA deve conseguir alcançar o host que executa o receptor. O fluxo não publica nada sem a sua aprovação.


## Mercado Livre sem API
A importação não faz chamadas a `api.mercadolibre.com` nem a rotas de API do Mercado Livre. Os dados são extraídos da página pública do anúncio; se o HTML inicial estiver incompleto, o app tenta renderizar a mesma página com Playwright (Firefox/Chromium). Se o site bloquear ou não exibir algum campo, esse campo permanece editável e pode ser preenchido manualmente. Não configure Client ID, Client Secret ou OAuth para essa funcionalidade.
