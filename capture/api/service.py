"""Query layer for the API — pure read functions: connection in, JSON-ready
dicts out. Kept separate from the WSGI plumbing (app.py) so it's testable with a
fake cursor, no Postgres and no HTTP needed.

These are read-only reporting queries specific to the API surface, so they live
here rather than in capture.db (which is the capture/detection write path).
"""
from __future__ import annotations

from typing import Any

# Cap page sizes so a caller can't ask for an unbounded scan.
MAX_LIMIT = 500
DEFAULT_LIMIT = 50
OBSERVABILITY_HOURS = frozenset({1, 3, 6, 12, 24, 72, 120, 168})

def _clamp_limit(limit: int | None) -> int:
    if not limit or limit < 1:
        return DEFAULT_LIMIT
    return min(limit, MAX_LIMIT)


def _clamp_offset(offset: int | None) -> int:
    """Offsets are never negative; callers get the first page instead."""
    if offset is None or offset < 0:
        return 0
    return offset


def summary(conn, source: str) -> dict[str, Any]:
    """Dashboard headline for both live ingestion and compliance output.

    Raw snapshots are exposed through sequence-backed live counters, so the
    page can refresh while a large historical backfill runs without repeatedly
    counting hundreds of thousands of JSONB rows.
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT jurisdiction, classification, COUNT(*) AS n
            FROM (
                SELECT DISTINCT ON (source, market_id, jurisdiction)
                       jurisdiction, classification
                FROM compliance.detections
                ORDER BY source, market_id, jurisdiction, detected_at DESC, _id DESC
            ) latest
            WHERE classification <> 'no-match'
            GROUP BY jurisdiction, classification
            ORDER BY jurisdiction, classification
            """
        )
        by_class = [
            {"jurisdiction": r[0], "classification": r[1], "markets": r[2]}
            for r in cur.fetchall()
        ]
        cur.execute("SELECT COUNT(*) FROM compliance.evidence_packages")
        evidence_total = cur.fetchone()[0]
        cur.execute(
            """
            SELECT endpoint, COALESCE(SUM(rows_written), 0)::bigint AS snapshots
            FROM operations.endpoint_runs
            GROUP BY endpoint
            ORDER BY endpoint
            """
        )
        raw_snapshots = [
            {"source": source, "resource": r[0], "snapshots": r[1]}
            for r in cur.fetchall()
        ]
        cur.execute(
            """
            SELECT DISTINCT ON (endpoint)
                   endpoint, started_at, finished_at, rows_written, error, status, heartbeated_at
            FROM operations.endpoint_runs
            ORDER BY endpoint, started_at DESC
            """
        )
        last_runs = [
            {
                "source": source,
                "resource": r[0],
                "started_at": r[1],
                "finished_at": r[2],
                "rows_written": r[3],
                "error": r[4],
                "status": r[5],
                "heartbeated_at": r[6],
            }
            for r in cur.fetchall()
        ]
        cur.execute("SELECT pg_database_size(current_database()), now()")
        db_size_bytes, generated_at = cur.fetchone()
    return {
        "source": source,
        "detections_by_classification": by_class,
        "evidence_packages_total": evidence_total,
        "raw_snapshots": raw_snapshots,
        "last_runs": last_runs,
        "database_size_bytes": db_size_bytes,
        "generated_at": generated_at,
    }


def _observability_hours(hours: int | None) -> int:
    """Permit only dashboard windows with bounded, predictable query cost."""
    return hours if hours in OBSERVABILITY_HOURS else 168


def endpoint_observability(conn, source: str, hours: int | None = None) -> dict[str, Any]:
    """Return endpoint-level status and a compact capture history for one source.

    This deliberately derives all metrics from our own operation log.  The
    dashboard therefore remains useful when an upstream API is unavailable and
    never needs to make a live market-data request just to render a chart.
    """
    hours = _observability_hours(hours)
    with conn.cursor() as cur:
        cur.execute(
            """
            WITH latest AS (
                SELECT DISTINCT ON (endpoint)
                    endpoint, started_at, finished_at, status, rows_written, error, heartbeated_at
                FROM operations.endpoint_runs
                ORDER BY endpoint, started_at DESC
            ), totals AS (
                SELECT endpoint, COUNT(*)::bigint AS attempts,
                       COUNT(*) FILTER (WHERE status = 'succeeded')::bigint AS successes,
                       COUNT(*) FILTER (WHERE status = 'failed')::bigint AS failures,
                       COALESCE(SUM(rows_written), 0)::bigint AS snapshots
                FROM operations.endpoint_runs
                GROUP BY endpoint
            )
            SELECT latest.endpoint, latest.started_at, latest.finished_at,
                   latest.status, latest.rows_written, latest.error, latest.heartbeated_at,
                   totals.attempts, totals.successes, totals.failures, totals.snapshots
            FROM latest JOIN totals USING (endpoint)
            ORDER BY latest.endpoint
            """
        )
        endpoints = [
            {
                "source": source, "endpoint": r[0], "started_at": r[1], "finished_at": r[2],
                "status": r[3], "rows_written": r[4], "error": r[5], "heartbeated_at": r[6],
                "attempts": r[7], "successes": r[8], "failures": r[9], "snapshots": r[10],
            }
            for r in cur.fetchall()
        ]
        cur.execute(
            """
            SELECT date_trunc('hour', started_at) AS bucket,
                   COALESCE(SUM(rows_written), 0)::bigint AS snapshots,
                   COUNT(*) FILTER (WHERE status = 'succeeded')::bigint AS successes,
                   COUNT(*) FILTER (WHERE status = 'failed')::bigint AS failures
            FROM operations.endpoint_runs
            WHERE started_at >= now() - make_interval(hours => %s)
            GROUP BY date_trunc('hour', started_at)
            ORDER BY bucket
            """, (hours,)
        )
        history = [
            {"source": source, "bucket": r[0], "snapshots": r[1],
             "successes": r[2], "failures": r[3]}
            for r in cur.fetchall()
        ]
        cur.execute(
            """
            SELECT endpoint, date_trunc('hour', started_at) AS bucket,
                   COALESCE(SUM(rows_written), 0)::bigint AS snapshots,
                   COUNT(*) FILTER (WHERE status = 'succeeded')::bigint AS successes,
                   COUNT(*) FILTER (WHERE status = 'failed')::bigint AS failures
            FROM operations.endpoint_runs
            WHERE started_at >= now() - make_interval(hours => %s)
            GROUP BY endpoint, date_trunc('hour', started_at)
            ORDER BY endpoint, bucket
            """, (hours,)
        )
        endpoint_history = [
            {"source": source, "endpoint": r[0], "bucket": r[1], "snapshots": r[2],
             "successes": r[3], "failures": r[4]}
            for r in cur.fetchall()
        ]
    return {"source": source, "hours": hours, "endpoints": endpoints, "history": history,
            "endpoint_history": endpoint_history}


def contract_observability(conn, source: str) -> dict[str, Any]:
    """Expose the local contract baseline and recent detected changes.

    This reads only the durable contract ledger.  It never fetches source
    documentation while serving the dashboard, so an upstream outage cannot
    hide a previously detected API change.
    """
    prefix = f"{source}%"
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT capture_decision, COUNT(*)::bigint
            FROM operations.endpoint_registry
            WHERE endpoint LIKE %s AND endpoint NOT LIKE %s
            GROUP BY capture_decision
            """,
            (prefix, "%:documentation:%"),
        )
        decisions = {row[0]: row[1] for row in cur.fetchall()}
        cur.execute(
            """
            SELECT strategy.readiness, COUNT(*)::bigint
            FROM operations.endpoint_registry registry
            JOIN operations.endpoint_execution_strategies strategy
              ON strategy.endpoint_key = registry.endpoint
            WHERE registry.endpoint LIKE %s AND registry.endpoint NOT LIKE %s
            GROUP BY strategy.readiness
            """,
            (prefix, "%:documentation:%"),
        )
        readiness = {row[0]: row[1] for row in cur.fetchall()}
        cur.execute(
            """
            SELECT endpoint_key, change_kind, severity, change_summary,
                   detected_at, triage_status
            FROM operations.contract_changes
            WHERE endpoint_key LIKE %s
            ORDER BY detected_at DESC, _id DESC
            LIMIT 25
            """,
            (prefix,),
        )
        changes = [
            {"endpoint": row[0], "kind": row[1], "severity": row[2],
             "summary": row[3], "detected_at": row[4], "triage_status": row[5]}
            for row in cur.fetchall()
        ]
    return {
        "source": source,
        "capturable_operations": decisions.get("captured", 0),
        "inventory_only_operations": decisions.get("out_of_scope", 0),
        "execution_readiness": readiness,
        "recent_changes": changes,
    }


def list_detections(
    conn,
    jurisdiction: str | None = None,
    classification: str | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> dict[str, Any]:
    """The latest verdict per flagged market, newest first, optionally filtered."""
    limit = _clamp_limit(limit)
    offset = _clamp_offset(offset)
    clauses = ["classification <> 'no-match'"]
    params: list[Any] = []
    if jurisdiction:
        clauses.append("jurisdiction = %s")
        params.append(jurisdiction)
    if classification:
        clauses.append("classification = %s")
        params.append(classification)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with conn.cursor() as cur:
        # DISTINCT ON gives one row per market (its latest detection).
        cur.execute(
            f"""
            SELECT source, market_id, jurisdiction, classification, matched_entities, detected_at
            FROM (
                SELECT DISTINCT ON (source, market_id, jurisdiction)
                       source, market_id, jurisdiction, classification, matched_entities, detected_at
                FROM compliance.detections
                ORDER BY source, market_id, jurisdiction, detected_at DESC, _id DESC
            ) latest
            {where}
            ORDER BY detected_at DESC, source DESC, market_id DESC, jurisdiction DESC
            LIMIT %s OFFSET %s
            """,
            (*params, limit, offset),
        )
        items = [
            {
                "source": r[0],
                "market_id": r[1],
                "jurisdiction": r[2],
                "classification": r[3],
                "matched_entities": r[4],
                "detected_at": r[5],
            }
            for r in cur.fetchall()
        ]
    return {"items": items, "limit": limit, "offset": offset, "count": len(items)}


def get_detection(conn, source: str, market_id: str) -> dict[str, Any] | None:
    """One market's full detection history plus any evidence packages built for it."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT source, market_id, jurisdiction, classification,
                   matched_entities, raw_ref, detected_at
            FROM compliance.detections
            WHERE source = %s AND market_id = %s
            ORDER BY detected_at DESC
            """,
            (source, market_id),
        )
        history = [
            {
                "source": r[0],
                "market_id": r[1],
                "jurisdiction": r[2],
                "classification": r[3],
                "matched_entities": r[4],
                "raw_ref": r[5],
                "detected_at": r[6],
            }
            for r in cur.fetchall()
        ]
        if not history:
            return None
        cur.execute(
            """
            SELECT _id, jurisdiction, classification, package_sha256, generated_at
            FROM compliance.evidence_packages
            WHERE source = %s AND market_id = %s
            ORDER BY generated_at DESC, source DESC, _id DESC
            """,
            (source, market_id),
        )
        packages = [
            {
                "id": r[0],
                "jurisdiction": r[1],
                "classification": r[2],
                "package_sha256": r[3],
                "generated_at": r[4],
            }
            for r in cur.fetchall()
        ]
    return {
        "source": source,
        "market_id": market_id,
        "detections": history,
        "evidence_packages": packages,
    }


def list_evidence(
    conn,
    jurisdiction: str | None = None,
    classification: str | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> dict[str, Any]:
    limit = _clamp_limit(limit)
    offset = _clamp_offset(offset)
    clauses = []
    params: list[Any] = []
    if jurisdiction:
        clauses.append("jurisdiction = %s")
        params.append(jurisdiction)
    if classification:
        clauses.append("classification = %s")
        params.append(classification)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT _id, source, market_id, jurisdiction, classification,
                   package_sha256, generated_at
            FROM compliance.evidence_packages
            {where}
            ORDER BY generated_at DESC, source DESC, _id DESC
            LIMIT %s OFFSET %s
            """,
            (*params, limit, offset),
        )
        items = [
            {
                "id": r[0],
                "source": r[1],
                "market_id": r[2],
                "jurisdiction": r[3],
                "classification": r[4],
                "package_sha256": r[5],
                "generated_at": r[6],
            }
            for r in cur.fetchall()
        ]
    return {"items": items, "limit": limit, "offset": offset, "count": len(items)}


def get_evidence(conn, package_id: int) -> dict[str, Any] | None:
    """The full stored evidence package (the frozen, hash-verified bundle)."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT package_json FROM compliance.evidence_packages WHERE _id = %s",
            (package_id,),
        )
        row = cur.fetchone()
    if row is None:
        return None
    return row[0]
