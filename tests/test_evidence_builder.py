"""Tests for evidence-package assembly. DB reads are monkeypatched — no Postgres.
Covers the package shape, the upstream-edit flag, timeline wiring per platform,
and the integrity hash (that it verifies and that it actually covers the data).
"""
from __future__ import annotations

import json

from capture import db
from capture.detection.config import Jurisdiction
from capture.evidence import builder
from capture.evidence.builder import build_package, render_markdown

BR = Jurisdiction(code="BR", name="Brazil", entities=(), basis="Example review policy")


def _wire(monkeypatch, *, detection, snapshots, timeline=None) -> None:
    monkeypatch.setattr(db, "get_detection_summary", lambda *a, **k: detection)
    monkeypatch.setattr(db, "get_raw_snapshot_bounds", lambda *a, **k: snapshots)
    monkeypatch.setattr(db, "get_latest_timeline", lambda conn, table, col, key: timeline)
    monkeypatch.setattr(db, "get_raw_snapshot_by_ref", lambda conn, source, market, ref: next((snap for snap in snapshots.values() if snap["raw_ref"] == ref), None) if snapshots else None)


def _recompute_hash(package: dict) -> str:
    stripped = {k: v for k, v in package.items() if k != "integrity"}
    canonical = json.dumps(stripped, sort_keys=True, separators=(",", ":"), default=builder._iso)
    import hashlib

    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def test_build_package_none_when_no_detection(monkeypatch) -> None:
    _wire(monkeypatch, detection=None, snapshots=None)
    assert build_package(object(), "polymarket_market", "0xabc", BR) is None


def test_build_package_polymarket_shape_and_timeline(monkeypatch) -> None:
    detection = {
        "first_detected_at": "2026-08-01T00:00:00Z",
        "latest_detected_at": "2026-08-23T00:00:00Z",
        "classification": "prohibited",
        "matched_entities": [{"name": "Lula", "category": "prohibited", "theme": "politics"}],
        "raw_ref": 7,
    }
    raw = {
        "question": "Will Lula win the 2026 election?",
        "clobTokenIds": json.dumps(["tok-yes", "tok-no"]),
    }
    snapshots = {
        "first": {"raw_ref": 5, "fetched_at": "2026-08-01T00:00:00Z", "raw_json": raw},
        "latest": {"raw_ref": 7, "fetched_at": "2026-08-23T00:00:00Z", "raw_json": raw},
    }
    timeline = {"fetched_at": "2026-08-23T00:00:00Z", "raw_json": {"history": [{"t": 1, "p": 0.4}]}}
    _wire(monkeypatch, detection=detection, snapshots=snapshots, timeline=timeline)

    pkg = build_package(object(), "polymarket_market", "0xabc", BR)
    assert pkg is not None
    assert pkg["market"]["platform"] == "polymarket"
    assert pkg["market"]["title"] == "Will Lula win the 2026 election?"
    assert pkg["detection"]["classification"] == "prohibited"
    assert pkg["detection"]["legal_basis"] == "Example review policy"
    assert pkg["snapshots"]["edited_upstream"] is False
    # both token ids were resolved to timeline series
    assert [e["key"] for e in pkg["timeline"]["entries"]] == ["tok-yes", "tok-no"]
    assert pkg["timeline"]["kind"] == "price_history"


def test_build_package_flags_upstream_edit(monkeypatch) -> None:
    detection = {
        "first_detected_at": "2026-08-01T00:00:00Z",
        "latest_detected_at": "2026-08-23T00:00:00Z",
        "classification": "prohibited",
        "matched_entities": [],
        "raw_ref": 2,
    }
    snapshots = {
        "first": {"raw_ref": 1, "fetched_at": "t1", "raw_json": {"question": "Original?"}},
        "latest": {"raw_ref": 2, "fetched_at": "t2", "raw_json": {"question": "Edited later?"}},
    }
    _wire(monkeypatch, detection=detection, snapshots=snapshots, timeline=None)

    pkg = build_package(object(), "polymarket_market", "0xabc", BR)
    assert pkg["snapshots"]["edited_upstream"] is True
    assert pkg["timeline"]["entries"] == []  # no timeline stored


def test_integrity_hash_verifies_and_covers_payload(monkeypatch) -> None:
    detection = {
        "first_detected_at": "t1", "latest_detected_at": "t2",
        "classification": "prohibited", "matched_entities": [], "raw_ref": 1,
    }
    raw = {"question": "Q", "clobTokenIds": json.dumps(["tok"])}
    snapshots = {
        "first": {"raw_ref": 1, "fetched_at": "t1", "raw_json": raw},
        "latest": {"raw_ref": 1, "fetched_at": "t1", "raw_json": raw},
    }
    _wire(monkeypatch, detection=detection, snapshots=snapshots, timeline=None)

    pkg = build_package(object(), "polymarket_market", "0xabc", BR)
    stored = pkg["integrity"]["package_sha256"]
    assert stored == _recompute_hash(pkg)

    # tampering with the frozen verdict must break the hash
    pkg["detection"]["classification"] = "financial-referential"
    assert _recompute_hash(pkg) != stored


def test_render_markdown_has_key_facts(monkeypatch) -> None:
    detection = {
        "first_detected_at": "2026-08-01", "latest_detected_at": "2026-08-23",
        "classification": "prohibited",
        "matched_entities": [{"name": "Lula", "category": "prohibited", "theme": "politics"}],
        "raw_ref": 1,
    }
    raw = {"question": "Will Lula win?", "clobTokenIds": json.dumps(["tok"])}
    snapshots = {
        "first": {"raw_ref": 1, "fetched_at": "t1", "raw_json": raw},
        "latest": {"raw_ref": 1, "fetched_at": "t1", "raw_json": raw},
    }
    timeline = {"fetched_at": "t", "raw_json": {"history": [{"t": 1, "p": 0.4}, {"t": 2, "p": 0.5}]}}
    _wire(monkeypatch, detection=detection, snapshots=snapshots, timeline=timeline)

    md = render_markdown(build_package(object(), "polymarket_market", "0xabc", BR))
    assert "Will Lula win?" in md
    assert "**prohibited**" in md
    assert "Lula (prohibited)" in md
    assert "2 points" in md  # timeline point count rolled up
