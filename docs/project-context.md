# Contexto do projeto

O Predictions Capture é um observatório experimental de dados para análise de
mercados publicados pela Kalshi e pela Polymarket. Ele preserva respostas de
leitura e permite explorar observações, aplicar regras configuráveis e gerar
pacotes de dados para revisão humana.

O sistema não negocia, não movimenta fundos, não faz custódia e não fornece uma
experiência de mercado para consumidores. Não executa métodos HTTP mutativos e
não usa WebSocket ou FIX. Leituras restritas estão desativadas por padrão e
exigem configuração, autorização e governança adequadas ao uso pretendido.

A captura preserva respostas de forma append-only; projeção, detecção,
evidências e API usam dados locais. Os termos em `jurisdictions.yaml` são um
exemplo de classificação por palavras, não um modelo jurídico nem uma afirmação
sobre a legalidade de mercados ou operadores. Resultados exigem revisão humana.

`docs/endpoint-manifest.md` é a referência versionada de endpoints. Um endpoint
no inventário não indica necessariamente execução, sucesso ou cobertura
completa. O README contém a inicialização e os limites de operação locais.
