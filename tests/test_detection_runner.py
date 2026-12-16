"""Test the detection runner's orchestration by monkeypatching the DB layer:
verifies it reads each source, runs the engine, and writes a detection row only
for records that actually match — no Postgres involved.
"""
from __future__ import annotations

from contextlib import nullcontext

from capture import db
from capture.detection.config import Entity, Jurisdiction
from capture.detection.runner import run_detection

LULA = Entity(name="Lula", category="prohibited", theme="politics")
BR = Jurisdiction(code="BR", name="Brazil", entities=(LULA,))

# Fake raw rows keyed by source: (raw_ref, market_id, raw_json)
FAKE_RAW = {
    "kalshi_market": [
        (1, "KXPRES-BR", {"title": "Will Lula win the election?"}),
        (2, "KXWEATHER", {"title": "Will it rain in Ohio?"}),  # no match
    ],
    "kalshi_event": [],
    "polymarket_market": [
        (7, "0xabc", {"question": "Lula approval above 50%?"}),
    ],
    "polymarket_event": [],
}


def test_run_detection_writes_only_matches(monkeypatch) -> None:
    inserted: list[dict] = []

    monkeypatch.setattr(db, "iter_latest_raw", lambda conn, source: iter(FAKE_RAW[source]))
    monkeypatch.setattr(db, "detection_run_lock", lambda conn: nullcontext())
    monkeypatch.setattr(db, "log_run_start", lambda conn, source, resource: 99)
    monkeypatch.setattr(db, "log_run_finish", lambda *a, **k: None)
    monkeypatch.setattr(
        db, "insert_market_detection", lambda conn, **kw: inserted.append(kw)
    )

    written = run_detection(conn=object(), jurisdictions={"BR": BR})

    assert written == 2  # the two Lula markets, not the Ohio weather one
    by_id = {row["market_id"]: row for row in inserted}
    assert set(by_id) == {"KXPRES-BR", "KXWEATHER", "0xabc"}
    assert by_id["KXWEATHER"]["classification"] == "no-match"
    assert by_id["KXPRES-BR"]["classification"] == "prohibited"
    assert by_id["KXPRES-BR"]["raw_ref"] == 1
    assert by_id["KXPRES-BR"]["matched_entities"][0]["name"] == "Lula"
    assert by_id["0xabc"]["source"] == "polymarket_market"
