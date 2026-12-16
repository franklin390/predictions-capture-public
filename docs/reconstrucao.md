# Reconstrução de dados públicos em um banco separado

Este procedimento serve para recuperar projeções a partir de respostas
preservadas, sem alterar o banco de origem. Use-o, por exemplo, antes de
atualizar uma instalação anterior à migração 005. Ele foi testado com dados
sintéticos; faça backup e confira seus resultados antes de trocar de banco.

## O que é copiado

O comando copia `operations.capture_runs`, `operations.endpoint_runs` e
`raw.endpoint_responses`, incluindo identificadores, horários, bytes, hashes e
vínculos de execução. Depois projeta as respostas públicas e executa a detecção
para a fonte escolhida. A leitura da origem usa uma transação somente leitura
com snapshot consistente; alterações posteriores a esse snapshot não entram.

Ele **não copia** `restricted_raw`, arquivos gerados, detecções ou pacotes
anteriores, registros de contrato, tarefas, checkpoints ou demais tabelas
operacionais. Guarde a origem e os backups para preservar esse histórico.
Os pacotes antigos não são automaticamente recriados: gere e revise novos
pacotes depois da reconstrução, se necessário.

## Passo a passo

1. Faça e teste um backup da instalação de origem. Interrompa seus coletores
   para que não apareçam novas respostas depois do início da cópia.
2. Crie **outra instância PostgreSQL descartável**, com o esquema atual do
   projeto e a mesma fonte lógica (`kalshi` ou `polymarket`). Por exemplo,
   suba somente `db` em um projeto Compose com nome e porta próprios. Não
   inicie scheduler ou aplicação apontando para o destino durante a cópia.

   Exemplo em PowerShell, após verificar que o nome e a porta estão livres:

   ```powershell
   $env:POSTGRES_HOST_PORT = '15438'
   docker compose -p predictions-rebuild up -d --wait db
   Remove-Item Env:POSTGRES_HOST_PORT
   ```

   A nova instância terá os bancos `kalshi` e `polymarket` acessíveis pela
   porta escolhida. O comando não remove nenhum volume existente.
3. No `.env` local, mantenha `REBUILD_SOURCE_URL` apontando ao banco de origem
   com permissão de leitura e `REBUILD_DESTINATION_URL` apontando ao banco
   novo com permissão administrativa para inserir IDs e ajustar sequências.
   Use endereços acessíveis a partir do ambiente onde o Python será executado.
   Não versione nem compartilhe essas URLs. Senhas em URLs devem ser codificadas
   quando contiverem caracteres reservados.
4. Com Python e as dependências de `requirements.txt` instalados, execute:

   ```bash
   python tools/rebuild_public_capture.py --source kalshi
   # Ou, para o outro banco, configure as duas URLs e use --source polymarket.
   ```

5. Compare a contagem impressa de `raw.endpoint_responses` com a origem; confira
   amostras de IDs, timestamps, `payload_sha256`, bytes e resultados de
   detecção. Só passe a usar o destino após validar a reconstrução.

O programa recusa origem e destino iguais, fonte incompatível, esquemas
incompatíveis e destino com dados nas tabelas protegidas. A cópia inicial é uma
transação; a projeção é feita em lotes. Se houver erro depois da cópia, o destino
pode ficar parcialmente reconstruído: preserve-o para diagnóstico e tente
novamente em **outro banco vazio**, sem descartar a origem.

Em vez de reconstruir dados, instalações que não precisem corrigir projeções
antigas podem aplicar `db/migrations/005-projection-ledger-and-raw-privileges.sql`
e, depois, `006-projection-disposition.sql`, como administrador, em cada banco.
A migração 005 em uma instalação anterior pode reprocessar e duplicar
projeções antigas; veja ADR-009. Os scripts não são executados automaticamente
em volumes já existentes.
