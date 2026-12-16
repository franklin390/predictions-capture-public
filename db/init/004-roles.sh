#!/bin/sh
# Executed only when the disposable development cluster is first initialized.
# Passwords are supplied by Compose/.env and never written to the repository.
set -eu

configure_database() {
  database="$1"
  app_role="$2"
  app_password="$3"
  bi_role="$4"
  bi_password="$5"

  psql --username "$POSTGRES_USER" --dbname "$database" \
    --set=app_role="$app_role" --set=app_password="$app_password" \
    --set=bi_role="$bi_role" --set=bi_password="$bi_password" <<'SQL'
SELECT format('CREATE ROLE %I LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT', :'app_role', :'app_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'app_role') \gexec
SELECT format('CREATE ROLE %I LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT', :'bi_role', :'bi_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'bi_role') \gexec

REVOKE CONNECT ON DATABASE :DBNAME FROM PUBLIC;
GRANT CONNECT ON DATABASE :DBNAME TO :"app_role", :"bi_role";
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA raw, restricted_raw, operations, compliance, analytics, reference_data TO :"app_role";
GRANT USAGE ON SCHEMA raw, operations, compliance, analytics, reference_data TO :"bi_role";

GRANT SELECT, INSERT ON ALL TABLES IN SCHEMA raw, restricted_raw TO :"app_role";
GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA operations, compliance TO :"app_role";
GRANT SELECT ON ALL TABLES IN SCHEMA analytics, reference_data TO :"app_role";
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA raw, operations, compliance TO :"app_role";
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA restricted_raw TO :"app_role";

GRANT SELECT ON ALL TABLES IN SCHEMA raw, operations, compliance, analytics, reference_data TO :"bi_role";
ALTER DEFAULT PRIVILEGES IN SCHEMA raw GRANT SELECT, INSERT ON TABLES TO :"app_role";
ALTER DEFAULT PRIVILEGES IN SCHEMA restricted_raw GRANT SELECT, INSERT ON TABLES TO :"app_role";
ALTER DEFAULT PRIVILEGES IN SCHEMA operations GRANT SELECT, INSERT, UPDATE ON TABLES TO :"app_role";
ALTER DEFAULT PRIVILEGES IN SCHEMA compliance GRANT SELECT, INSERT, UPDATE ON TABLES TO :"app_role";
ALTER DEFAULT PRIVILEGES IN SCHEMA raw GRANT SELECT ON TABLES TO :"bi_role";
ALTER DEFAULT PRIVILEGES IN SCHEMA operations GRANT SELECT ON TABLES TO :"bi_role";
ALTER DEFAULT PRIVILEGES IN SCHEMA compliance GRANT SELECT ON TABLES TO :"bi_role";
SQL
}

configure_database kalshi kalshi_app "$KALSHI_APP_PASSWORD" kalshi_bi "$KALSHI_BI_PASSWORD"
configure_database polymarket polymarket_app "$POLYMARKET_APP_PASSWORD" polymarket_bi "$POLYMARKET_BI_PASSWORD"
