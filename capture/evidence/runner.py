"""Orchestrate evidence-package generation: for each flagged market, build the
package, write it to disk (JSON + a markdown cover page), and record it in the
evidence_packages table.

The DB row is the queryable index; the files are portable artifacts for review.
"""
from __future__ import annotations

import json
import logging
import re
import hashlib
from pathlib import Path
from typing import Any

from .. import db
from ..detection.config import Jurisdiction, load_jurisdictions
from .builder import build_package, render_markdown

logger = logging.getLogger(__name__)

# Only market-level sources carry price/volume timelines; events don't.
EVIDENCE_SOURCES = ("kalshi_market", "polymarket_market")


def _safe_filename(source: str, market_id: str, package_sha256: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]", "_", market_id)[:120]
    identity = hashlib.sha256(market_id.encode("utf-8")).hexdigest()[:16]
    return f"{source}__{slug}__{identity}__{package_sha256}"


def _write_files(out_dir: Path, package: dict[str, Any]) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    base = _safe_filename(package["market"]["source"], package["market"]["market_id"], package["integrity"]["package_sha256"])
    json_path = out_dir / f"{base}.json"
    json_path.write_text(json.dumps(package, indent=2, ensure_ascii=False), encoding="utf-8")
    (out_dir / f"{base}.md").write_text(render_markdown(package), encoding="utf-8")
    return json_path


def run_evidence(
    conn,
    out_root: Path | str = "evidence",
    jurisdictions: dict[str, Jurisdiction] | None = None,
    classification: str | None = None,
) -> int:
    """Build an evidence package for every flagged market (optionally filtered to
    one `classification`, e.g. only 'prohibited'). Returns the count generated.
    """
    juris = jurisdictions if jurisdictions is not None else load_jurisdictions()
    out_root = Path(out_root)
    run_id = db.log_run_start(conn, source="evidence", resource="package")
    generated = 0
    try:
        for source, market_id, jur_code in db.iter_detected_markets(
            conn, classification=classification
        ):
            if source not in EVIDENCE_SOURCES:
                continue
            jur = juris.get(jur_code)
            if jur is None:
                logger.warning("detection references jurisdiction %r not in config; skipping", jur_code)
                continue

            package = build_package(conn, source, market_id, jur)
            if package is None:
                continue

            db.insert_evidence_package(
                conn,
                source=source,
                market_id=market_id,
                jurisdiction=jur_code,
                classification=package["detection"]["classification"],
                package_sha256=package["integrity"]["package_sha256"],
                package_json=package,
            )
            _write_files(out_root / jur_code, package)
            generated += 1
            logger.info(
                "evidence: %s %s -> %s (%s)",
                source, market_id, package["detection"]["classification"],
                package["integrity"]["package_sha256"][:12],
            )
        db.log_run_finish(conn, run_id, rows_written=generated)
    except Exception as exc:  # noqa: BLE001
        db.log_run_finish(conn, run_id, rows_written=generated, error=str(exc))
        logger.exception("evidence run failed after %d packages", generated)
        raise
    return generated
