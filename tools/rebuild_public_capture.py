#!/usr/bin/env python3
"""Copy public response envelopes into a fresh database and rebuild projections.

Credentials come from REBUILD_SOURCE_URL and REBUILD_DESTINATION_URL in .env
or the environment. The source is read-only. The destination must be a fresh,
separately initialized database for the same platform, with workers stopped.
Restricted data, detections and evidence packages are not copied.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from capture.detection.runner import run_detection  # noqa: E402
from capture.projection import project_pending  # noqa: E402

TABLES = (("operations", "capture_runs"), ("operations", "endpoint_runs"), ("raw", "endpoint_responses"))
SOURCES = {"kalshi": ("kalshi_market", "kalshi_event"), "polymarket": ("polymarket_market", "polymarket_event")}


def _columns(conn, schema, table):
    with conn.cursor() as cur:
        cur.execute("""
            SELECT a.attname, format_type(a.atttypid, a.atttypmod)
            FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid
            JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname=%s AND c.relname=%s AND a.attnum>0 AND NOT a.attisdropped
            ORDER BY a.attnum
        """, (schema, table))
        return cur.fetchall()


def _identity(conn):
    with conn.cursor() as cur:
        # The postmaster start time is the same through different listener
        # addresses; comparing host/port alone can mistake aliases for two DBs.
        cur.execute("SELECT current_database(), pg_postmaster_start_time()")
        return cur.fetchone()


def _check_destination_empty(conn):
    with conn.cursor() as cur:
        cur.execute("""
            SELECT n.nspname, c.relname FROM pg_class c
            JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname IN ('raw', 'restricted_raw', 'compliance') AND c.relkind IN ('r', 'p')
        """)
        tables = cur.fetchall() + [("operations", "capture_runs"), ("operations", "endpoint_runs"), ("operations", "projected_responses")]
        for schema, table in tables:
            cur.execute(sql.SQL("SELECT EXISTS (SELECT 1 FROM {}.{})").format(sql.Identifier(schema), sql.Identifier(table)))
            if cur.fetchone()[0]:
                raise ValueError(f"destination is not empty: {schema}.{table}")


def _copy_table(source, destination, schema, table):
    columns = _columns(source, schema, table)
    if not columns or columns != _columns(destination, schema, table):
        raise ValueError(f"source and destination schemas differ for {schema}.{table}")
    names = [name for name, _ in columns]
    query = sql.SQL("SELECT {} FROM {}.{} ORDER BY _id").format(
        sql.SQL(", ").join(map(sql.Identifier, names)), sql.Identifier(schema), sql.Identifier(table))
    insert = sql.SQL("INSERT INTO {}.{} ({}) OVERRIDING SYSTEM VALUE VALUES ({})").format(
        sql.Identifier(schema), sql.Identifier(table), sql.SQL(", ").join(map(sql.Identifier, names)),
        sql.SQL(", ").join(sql.Placeholder() for _ in names))
    count = 0
    with source.cursor(name=f"rebuild_{table}") as reader, destination.cursor() as writer:
        reader.execute(query)
        while rows := reader.fetchmany(500):
            converted = [tuple(Jsonb(value) if typ == "jsonb" and value is not None else value
                               for value, (_, typ) in zip(row, columns)) for row in rows]
            writer.executemany(insert, converted)
            count += len(rows)
        # Preserve surrogate IDs and ensure future inserts use a fresh identity.
        writer.execute(sql.SQL("SELECT setval(pg_get_serial_sequence(%s, '_id'), COALESCE(MAX(_id), 1), COUNT(*) > 0) FROM {}.{}").format(
            sql.Identifier(schema), sql.Identifier(table)), (f"{schema}.{table}",))
    return count


def rebuild(source_url: str, destination_url: str, platform: str) -> dict[str, int]:
    if platform not in SOURCES:
        raise ValueError("unknown source platform")
    with psycopg.connect(source_url) as source, psycopg.connect(destination_url) as destination:
        source.read_only = True
        source.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        if _identity(source) == _identity(destination):
            raise ValueError("source and destination must be different databases")
        expected = "ticker" if platform == "kalshi" else "condition_id"
        if expected not in {name for name, _ in _columns(source, "raw", "markets")} or expected not in {name for name, _ in _columns(destination, "raw", "markets")}:
            raise ValueError("source and destination must match the selected platform")
        _check_destination_empty(destination)
        copied = {f"{schema}.{table}": _copy_table(source, destination, schema, table) for schema, table in TABLES}
        destination.commit()
        result = project_pending(destination)
        copied["projected_responses"] = result["responses"]
        copied["projected_records"] = result["records"]
        copied["detections"] = run_detection(destination, sources=SOURCES[platform])
        destination.commit()
        return copied


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", choices=tuple(SOURCES), required=True)
    args = parser.parse_args()
    source_url, destination_url = os.environ.get("REBUILD_SOURCE_URL"), os.environ.get("REBUILD_DESTINATION_URL")
    if not source_url or not destination_url:
        parser.error("set REBUILD_SOURCE_URL and REBUILD_DESTINATION_URL in .env")
    try:
        print(rebuild(source_url, destination_url, args.source))
    except (ValueError, psycopg.Error) as exc:
        print(f"Rebuild failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
