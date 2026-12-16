-- The Docker volume is intentionally disposable in development.  This script
-- runs only on a new PostgreSQL cluster and creates the two logical databases
-- hosted by the single predictions PostgreSQL instance.
CREATE DATABASE kalshi;
CREATE DATABASE polymarket;
