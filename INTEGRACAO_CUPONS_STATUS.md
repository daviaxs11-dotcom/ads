# Fashion Ads Manager — integração inicial de anúncios com cupom

Este pacote combina o projeto principal com a página e as funções de cupons fornecidas no segundo ZIP.

## O que foi integrado
- Página `pages/8_Anuncios_com_cupom.py`.
- Módulo `modules/coupon_ads.py`.
- Banco `modules/db.py` com migração idempotente de `coupons`, `coupon_id` e `video_options`.
- Entrada da página de cupons no menu lateral.
- Preservação dos módulos principais de WhatsApp, lotes, IA, música e publicação do projeto-base.

## Limitação importante — automação WhatsApp ainda não concluída
Esta versão disponibiliza o cadastro e a associação de produtos pelo painel, mas **não implementa ainda** o recebimento de cupons por WhatsApp nem a associação automática do lote ao cupom. O fluxo de aprovação da página de cupons fornecida também continua manual. Não iniciar publicação de cupons em produção com base neste pacote.

Para concluir o fluxo solicitado ainda é necessário:
1. Adaptar o esquema de cupom para `external_id` (ID Mercado Livre) e link de acesso, sem tratar o ID como código digitável.
2. Implementar a interpretação do texto de cupom por IA no webhook WAHA.
3. Adicionar `coupon_id` à fila de produtos e comandos para selecionar o cupom ativo antes do lote.
4. Alterar o processamento do lote para gerar descrições/vídeos com o cupom, validar validade/estoque e liberar publicação automática.
5. Testar com banco de cópia e contas de teste das plataformas.

## Instalação segura
1. Faça backup do projeto e do banco `data/fashion_ads.db`.
2. Extraia este ZIP em uma pasta de teste, não sobre o projeto em execução.
3. Instale dependências conforme `requirements.txt`.
4. Execute `python -m compileall -q modules pages app.py`.
5. Inicie Streamlit e valide o painel de cupons com um banco de teste.

Nenhum segredo, `.env`, token ou banco de dados foi incluído intencionalmente.
