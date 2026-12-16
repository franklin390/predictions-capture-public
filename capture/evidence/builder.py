"""Assemble one market's evidence package from the stored capture + detection
data. DB reads go through capture.db; this module is the shape/logic and is
tested with those reads monkeypatched, no Postgres required.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from .. import db
from ..detection.config import Jurisdiction

PACKAGE_VERSION = "1.0"


def _iso(value: Any) -> Any:
    """datetime -> ISO-8601 string; pass through strings/None unchanged."""
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _kalshi_timeline_key(raw: dict[str, Any], market_id: str) -> list[str]:
    return [market_id]  # candlesticks are keyed by the market ticker


def _polymarket_timeline_key(raw: dict[str, Any], market_id: str) -> list[str]:
    """Polymarket price-history is keyed by ERC-1155 token id, which lives in the
    market's `clobTokenIds` (a JSON-encoded string of the yes/no token ids).
    """
    raw_ids = raw.get("clobTokenIds")
    if isinstance(raw_ids, str):
        try:
            return list(json.loads(raw_ids))
        except (ValueError, TypeError):
            return []
    if isinstance(raw_ids, list):
        return [str(t) for t in raw_ids]
    return []


# Per-source wiring: how to read a title, which timeline table/key to pull, and
# how to describe the platform in the package. Values are heterogeneous
# (strings + a callable), so this stays a plain dict.
SOURCE_META: dict[str, dict[str, Any]] = {
    "kalshi_market": {
        "platform": "kalshi",
        "title_fields": ["title", "subtitle", "yes_sub_title"],
        "timeline_table": "raw.candlesticks",
        "timeline_key_col": "ticker",
        "timeline_keys": _kalshi_timeline_key,
        "timeline_kind": "candlesticks",
    },
    "polymarket_market": {
        "platform": "polymarket",
        "title_fields": ["question", "groupItemTitle"],
        "timeline_table": "raw.price_history",
        "timeline_key_col": "token_id",
        "timeline_keys": _polymarket_timeline_key,
        "timeline_kind": "price_history",
    },
}


def _first_present(raw: dict[str, Any], fields: list[str]) -> str | None:
    for f in fields:
        v = raw.get(f)
        if isinstance(v, str) and v.strip():
            return v
    return None


def _sha256(payload: dict[str, Any]) -> str:
    # Canonical form (sorted keys, no whitespace drift) so the hash is stable
    # and reproducible by whoever receives the package and wants to verify it.
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=_iso)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build_package(
    conn,
    source: str,
    market_id: str,
    jurisdiction: Jurisdiction,
) -> dict[str, Any] | None:
    """Build the evidence package for one flagged market. Returns None if the
    market has no detection for this jurisdiction (nothing to evidence).

    The returned dict carries an `integrity.package_sha256` computed over the
    rest of the package, so any later tampering with the frozen snapshot,
    verdict, or timeline is detectable.
    """
    if source not in SOURCE_META:
        raise ValueError(f"no evidence builder for source {source!r}")
    meta = SOURCE_META[source]

    detection = db.get_detection_summary(conn, source, market_id, jurisdiction.code)
    if detection is None or detection["classification"] == "no-match":
        return None

    snapshots = db.get_raw_snapshot_bounds(conn, source, market_id)
    if snapshots is None:
        return None

    matched = db.get_raw_snapshot_by_ref(conn, source, market_id, detection["raw_ref"])
    if matched is None:
        raise ValueError("detection references a missing source snapshot")

    latest_raw = snapshots["latest"]["raw_json"]
    first_raw = snapshots["first"]["raw_json"]

    # Timeline: latest stored candlesticks / price-history for the market's key(s).
    timeline_keys: list[str] = meta["timeline_keys"](latest_raw, market_id)
    timeline_entries = []
    for key in timeline_keys:
        row = db.get_latest_timeline(conn, meta["timeline_table"], meta["timeline_key_col"], key)
        if row is not None:
            timeline_entries.append(
                {
                    "key": key,
                    "fetched_at": _iso(row["fetched_at"]),
                    "data": row["raw_json"],
                }
            )

    package: dict[str, Any] = {
        "package_version": PACKAGE_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "market": {
            "platform": meta["platform"],
            "source": source,
            "market_id": market_id,
            "title": _first_present(matched["raw_json"], meta["title_fields"]),
        },
        "detection": {
            "jurisdiction": jurisdiction.code,
            "jurisdiction_name": jurisdiction.name,
            "legal_basis": jurisdiction.basis,
            "classification": detection["classification"],
            "matched_entities": detection["matched_entities"],
            "first_detected_at": _iso(detection["first_detected_at"]),
            "latest_detected_at": _iso(detection["latest_detected_at"]),
            "raw_ref": detection["raw_ref"],
        },
        "snapshots": {
            "at_detection": {
                "raw_ref": matched["raw_ref"],
                "fetched_at": _iso(matched["fetched_at"]),
                "raw_json": matched["raw_json"],
            },
            "first": {
                "raw_ref": snapshots["first"]["raw_ref"],
                "fetched_at": _iso(snapshots["first"]["fetched_at"]),
                "raw_json": first_raw,
            },
            "latest": {
                "raw_ref": snapshots["latest"]["raw_ref"],
                "fetched_at": _iso(snapshots["latest"]["fetched_at"]),
                "raw_json": latest_raw,
            },
            "edited_upstream": first_raw != latest_raw,
        },
        "timeline": {
            "kind": meta["timeline_kind"],
            "source_table": meta["timeline_table"],
            "entries": timeline_entries,
        },
    }
    package["integrity"] = {
        "algorithm": "sha256",
        "covers": "the entire package except this integrity block",
        "package_sha256": _sha256(package),
    }
    return package


def render_markdown(package: dict[str, Any]) -> str:
    """A concise human-readable summary of a package — the cover page a compliance
    reader sees before the raw JSON. The JSON stays the authoritative artifact.
    """
    m = package["market"]
    d = package["detection"]
    s = package["snapshots"]
    t = package["timeline"]
    entities = ", ".join(
        f"{e['name']} ({e['category']})" for e in d["matched_entities"]
    ) or "—"
    n_points = sum(
        len(e["data"].get("history", e["data"].get("candlesticks", [])))
        if isinstance(e.get("data"), dict) else 0
        for e in t["entries"]
    )
    lines = [
        f"# Evidence package — {m['title'] or m['market_id']}",
        "",
        f"- **Platform:** {m['platform']}",
        f"- **Market id:** `{m['market_id']}`",
        f"- **Jurisdiction:** {d['jurisdiction_name']} ({d['jurisdiction']})",
        f"- **Classification:** **{d['classification']}**",
        f"- **Legal basis:** {d['legal_basis'] or '—'}",
        f"- **Matched entities:** {entities}",
        f"- **First detected:** {d['first_detected_at']}",
        f"- **Latest snapshot:** {s['latest']['fetched_at']}"
        + ("  ⚠ edited upstream since first capture" if s["edited_upstream"] else ""),
        f"- **Timeline:** {t['kind']}, {n_points} points across {len(t['entries'])} series",
        f"- **Integrity (sha256):** `{package['integrity']['package_sha256']}`",
        "",
        "_Frozen snapshot — the live market may have since been edited or removed._",
    ]
    return "\n".join(lines)
