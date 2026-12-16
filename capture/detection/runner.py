"""Orchestrate a detection pass over the latest stored snapshots.

Reads from the *_raw tables, never the live APIs (docs/project-context.md) — so it can run
on its own cadence, decoupled from capture, and re-run cheaply when the entity
list in jurisdictions.yaml grows.
"""
from __future__ import annotations

import logging
from typing import Any

from .. import db
from .adapters import extract_texts
from .config import Jurisdiction, load_jurisdictions
from .engine import DetectionResult, detect

logger = logging.getLogger(__name__)

# The raw sources detection walks. Kalshi series carry category/tags — a useful
# structured signal — but are classified via their markets/events, so the
# primary market-level sources are these four.
DETECTION_SOURCES = (
    "kalshi_market",
    "kalshi_event",
    "polymarket_market",
    "polymarket_event",
)


def _matches_to_json(result: DetectionResult) -> list[dict[str, Any]]:
    return [
        {
            "name": m.entity.name,
            "category": m.entity.category,
            "theme": m.entity.theme,
            "term": m.term,
            "snippet": m.snippet,
        }
        for m in result.matches
    ]


def run_detection(
    conn,
    jurisdictions: dict[str, Jurisdiction] | None = None,
    sources: tuple[str, ...] = DETECTION_SOURCES,
) -> int:
    """Classify the latest snapshot of every record in `sources` against every
    jurisdiction. Records matches and no-match states; returns the number of
    matches. Passes are serialized per database.
    """
    with db.detection_run_lock(conn):
        return _run_detection_locked(conn, jurisdictions, sources)


def _run_detection_locked(conn, jurisdictions, sources) -> int:
    juris = jurisdictions if jurisdictions is not None else load_jurisdictions()
    run_id = db.log_run_start(conn, source="detection", resource="classify")
    written = 0
    try:
        for source in sources:
            for raw_ref, market_id, raw_json in db.iter_latest_raw(conn, source):
                texts = extract_texts(source, raw_json)
                for jur in juris.values():
                    result = detect(texts, jur)
                    if result is None:
                        db.insert_market_detection(
                            conn, source=source, market_id=market_id,
                            jurisdiction=jur.code, classification="no-match",
                            matched_entities=[], raw_ref=raw_ref,
                        )
                        continue
                    db.insert_market_detection(
                        conn,
                        source=source,
                        market_id=market_id,
                        jurisdiction=jur.code,
                        classification=result.classification,
                        matched_entities=_matches_to_json(result),
                        raw_ref=raw_ref,
                    )
                    written += 1
                    logger.info(
                        "detection: %s %s -> %s (%s)",
                        source, market_id, result.classification,
                        ", ".join(result.matched_entity_names),
                    )
        db.log_run_finish(conn, run_id, rows_written=written)
    except Exception as exc:  # noqa: BLE001
        db.log_run_finish(conn, run_id, rows_written=written, error=str(exc))
        logger.exception("detection run failed after %d rows", written)
        raise
    return written
