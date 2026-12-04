# Módulo de 15 páginas nichadas

## Nichos configurados

- Facebook: Eletrônicos; Casa e decoração; Beleza; Moda; Infantil.
- Instagram: Moda feminina; Beleza e cuidados pessoais; Decoração; Acessórios; Achadinhos.
- YouTube: Ofertas e promoções; Tecnologia; Casa e utilidades; Beleza; Produtos curiosos.

## Arquivos novos

- `modules/page_manager.py`: cria e mantém os cadastros, palavras-chave, credenciais por destino e filas independentes.
- `pages/9_Gerenciar_Paginas.py`: interface Streamlit para configurar os 15 destinos, ativar/pausar, editar descrições e hashtags e distribuir uma publicação para os nichos compatíveis.

As tabelas `publishing_pages` e `page_publications` são criadas automaticamente na primeira abertura da página 9. O banco local mantém as credenciais no mesmo arquivo protegido por permissões de usuário que o aplicativo já utiliza.

## Limite desta entrega

Esta entrega implementa cadastro, separação e enfileiramento por destino. A publicação externa com cada token Meta e cada autorização OAuth do YouTube ainda requer a próxima etapa de integração dos adaptadores do agendador. Não habilite envio automático em lote por esta fila antes dessa integração e dos testes de cada uma das 15 conexões.

As credenciais não devem ser incluídas em ZIPs ou enviadas por chat. Configure-as diretamente na interface local.
