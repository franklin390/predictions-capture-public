# Predictions Capture

Um observatório de dados das APIs da Kalshi e da Polymarket. O projeto coleta
respostas HTTP de leitura, preserva os dados recebidos no PostgreSQL e oferece
ferramentas para explorá-los, identificar termos configurados e gerar pacotes
para análise posterior.

O projeto é experimental. Não envia ordens, não movimenta fundos e não oferece
uma plataforma de negociação. Sua classificação é baseada em regras simples e
deve ser revisada por pessoas; os rótulos não são decisões jurídicas.

## Como funciona

```text
APIs de leitura → respostas preservadas → projeções → detecção → evidências
                         ↓                                ↓
                   PostgreSQL                     API e dashboard locais
```

- **Coleta:** o scheduler executa tarefas limitadas, com paginação e checkpoints
  persistidos. O inventário distingue endpoints documentados dos que estão
  prontos e dos que já produziram respostas bem-sucedidas.
- **Preservação:** `raw.endpoint_responses` guarda o corpo recebido, metadados,
  status, horários e hash; respostas JSON válidas também ficam em JSONB.
- **Projeção:** registros compatíveis alimentam tabelas por domínio, como
  `raw.markets` e `raw.events`, sem substituir a resposta preservada.
- **Detecção:** `jurisdictions.yaml` define exemplos de entidades e categorias.
  Correspondências são candidatas à revisão, não prova de irregularidade.
- **Evidências:** um processo separado cria pacotes a partir dos dados locais.
  O hash ajuda a detectar alterações quando comparado com referência confiável;
  ele não comprova autoria, veracidade, horário independente ou validade jurídica.

Os bancos lógicos `kalshi` e `polymarket` são separados. Leituras financeiras,
de conta, perfil e identidade são restritas e ficam desabilitadas por padrão;
se habilitadas por um operador autorizado, são armazenadas em `restricted_raw`,
sem acesso pelo papel BI padrão. Sua utilização exige governança específica.
Detecção, evidências e dashboard leem dados capturados localmente.

## Começando com Docker

Requisitos: Docker, Docker Compose e uma cópia deste repositório. No diretório
do projeto, copie `.env.example` para `.env` e escolha senhas locais próprias
antes da primeira criação dos volumes:

```bash
cp .env.example .env
docker compose up --build -d
docker compose ps
docker compose logs -f scheduler
```

No PowerShell, copie com `Copy-Item .env.example .env`. Deixe
`RESTRICTED_CAPTURE_ENABLED` desabilitado para coletar apenas dados públicos.
Não compartilhe o arquivo `.env` nem pacotes de evidência gerados.

O painel está em [http://127.0.0.1:8000](http://127.0.0.1:8000). O scheduler
coleta e projeta dados em ciclos limitados. Resultados podem demorar, estar
vazios ou incompletos devido à rede, disponibilidade dos provedores ou
requisitos de cada endpoint. API e banco são expostos somente no host local.

Ao atualizar uma instalação existente, revise a [reconstrução em banco
separado](docs/reconstrucao.md) e as migrações 005 e 006. O reprocessamento no
volume antigo pode duplicar projeções; preserve a origem até validar o destino.

Depois que houver dados capturados, execute:

```bash
docker compose run --rm app python run_projection.py
docker compose run --rm app python run_detection.py --jurisdiction BR
docker compose run --rm app python run_evidence.py --out-dir /app/evidence
```

A projeção também é executada pelo scheduler. O volume de evidências é
compartilhado pelos contêineres da aplicação. Para listar os arquivos:

```bash
docker compose run --rm app python -c "from pathlib import Path; [print(p) for p in Path('/app/evidence').rglob('*') if p.is_file()]"
```

Para interromper os serviços preservando os volumes, use `docker compose down`.
A opção `-v` descarta os volumes e seus dados.

## Explorando os dados

Conecte ao banco de uma fonte com `docker compose exec db psql -U postgres -d kalshi`
(ou `-d polymarket`) e consulte as respostas realmente recebidas:

```sql
SELECT endpoint_key, count(*) AS respostas_2xx, max(_stored_at) AS ultima
FROM raw.endpoint_responses
WHERE http_status BETWEEN 200 AND 299
GROUP BY endpoint_key
ORDER BY respostas_2xx DESC;
```

Essa contagem se refere a respostas HTTP, não a mercados únicos. Para consultar
os candidatos detectados, em cada banco:

```sql
WITH latest AS (
    SELECT DISTINCT ON (source, market_id, jurisdiction)
           source, market_id, jurisdiction, classification, matched_entities, detected_at, _id
    FROM compliance.detections
    ORDER BY source, market_id, jurisdiction, detected_at DESC, _id DESC
)
SELECT source, market_id, jurisdiction, classification, matched_entities, detected_at
FROM latest
WHERE classification <> 'no-match'
ORDER BY detected_at DESC, _id DESC
LIMIT 20;
```

O painel, `/api/summary`, `/api/detections` e `/api/evidence` consultam os
dados locais. Configure `API_KEY` para exigir `X-API-Key` em `/api/*`: trata-se
de uma chave compartilhada simples; o painel e `/health` continuam sem essa
proteção. A configuração local não constitui implantação de produção.

O [tutorial em português](docs/publicacao/artigo-medium.md) mostra mais
exemplos e cuidados na interpretação. O [manifesto de endpoints](docs/endpoint-manifest.md)
é a referência versionada da superfície documentada; estar no manifesto não
garante execução ou cobertura real. Veja também a [documentação](docs/README.md)
e as [decisões de arquitetura](docs/adr/README.md).

## Testes

```bash
docker compose run --rm app python -m pytest -q
```

Para incluir os testes de integração com PostgreSQL, execute no host:

```bash
python tools/run_integration_tests.py
```

O comando cria um projeto Compose temporário com nome aleatório e bancos
próprios, valida uma marca exclusiva antes de gravar e remove os volumes desse
projeto ao terminar. Não use os testes de integração com bancos existentes.

## Licença

Licenciado sob a [licença MIT](LICENSE). Copyright © 2026 Franklin Ferreira.
Para citar o projeto, consulte [CITATION.cff](CITATION.cff).
