-- This file runs after source-specific raw tables exist. It supplies a
-- complete PostgreSQL-native data dictionary and an assertion function used by
-- CI and the bootstrap acceptance check.

\connect kalshi
\ir /docker-entrypoint-initdb.d/catalog-comments.psql
\connect polymarket
\ir /docker-entrypoint-initdb.d/catalog-comments.psql
