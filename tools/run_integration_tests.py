#!/usr/bin/env python3
"""Run the full suite in a new, randomly named, disposable Compose project."""
import os
from pathlib import Path
import socket
import subprocess
import sys
import uuid


ROOT = Path(__file__).resolve().parents[1]


def main():
    token = uuid.uuid4().hex
    project = "predictions-test-" + token
    env = os.environ.copy()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        env["POSTGRES_HOST_PORT"] = str(sock.getsockname()[1])
    for key in ("POSTGRES_PASSWORD", "KALSHI_APP_PASSWORD", "POLYMARKET_APP_PASSWORD", "KALSHI_BI_PASSWORD", "POLYMARKET_BI_PASSWORD"):
        env[key] = "disposable_test_password"
    env["RESTRICTED_CAPTURE_ENABLED"] = "false"
    env["KALSHI_ACCESS_KEY_ID"] = ""
    env["KALSHI_PRIVATE_KEY_PEM_BASE64"] = ""
    env["API_KEY"] = ""
    compose = ["docker", "compose", "-p", project, "--env-file", str(ROOT / ".env.example")]

    def run(args, **kwargs):
        return subprocess.run(args, cwd=ROOT, env=env, check=True, **kwargs)

    # Refuse to touch even an astronomically unlikely preexisting project.
    for command in (["docker", "ps", "-aq"], ["docker", "volume", "ls", "-q"], ["docker", "network", "ls", "-q"]):
        existing = run(command + ["--filter", "label=com.docker.compose.project=" + project], capture_output=True, text=True)
        if existing.stdout.strip():
            raise RuntimeError("Refusing to reuse a nonempty test project")

    try:
        run(compose + ["up", "-d", "--wait", "db"])
        for source in ("kalshi", "polymarket"):
            sql = (
                "CREATE TABLE operations.integration_test_marker (token text NOT NULL); "
                "INSERT INTO operations.integration_test_marker VALUES ('" + token + "'); "
                "GRANT SELECT ON operations.integration_test_marker TO " + source + "_app;"
            )
            run(compose + ["exec", "-T", "db", "psql", "-v", "ON_ERROR_STOP=1", "-U", "postgres", "-d", source], input=sql, text=True)
        run(compose + ["exec", "-T", "db", "psql", "-v", "ON_ERROR_STOP=1", "-U", "postgres", "-d", "postgres", "-c", "CREATE DATABASE kalshi_rebuild TEMPLATE kalshi"])
        run(compose + ["exec", "-T", "db", "psql", "-v", "ON_ERROR_STOP=1", "-U", "postgres", "-d", "postgres", "-c", "CREATE DATABASE kalshi_rebuild_cli TEMPLATE kalshi"])
        run(compose + ["exec", "-T", "db", "psql", "-v", "ON_ERROR_STOP=1", "-U", "postgres", "-d", "postgres", "-c", "CREATE DATABASE kalshi_migration TEMPLATE kalshi"])
        rebuild_url = "postgresql://postgres:disposable_test_password@db:5432/kalshi_rebuild"
        rebuild_cli_url = "postgresql://postgres:disposable_test_password@db:5432/kalshi_rebuild_cli"
        migration_url = "postgresql://postgres:disposable_test_password@db:5432/kalshi_migration"
        run(compose + ["run", "--no-deps", "--build", "--rm", "-e", "RUN_POSTGRES_INTEGRATION=1", "-e", "INTEGRATION_TEST_TOKEN=" + token, "-e", "REBUILD_TEST_DESTINATION_URL=" + rebuild_url, "-e", "REBUILD_TEST_CLI_URL=" + rebuild_cli_url, "-e", "MIGRATION_TEST_URL=" + migration_url, "app", "python", "-m", "pytest", "-q"])
    finally:
        run(compose + ["down", "--volumes"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
