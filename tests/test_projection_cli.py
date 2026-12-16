"""Projection failures must be visible to the caller without skipping a source."""
import sys

import run_projection


def test_projection_returns_failure_after_attempting_both_sources(monkeypatch):
    seen = []

    def run_source(source, batch_limit, drain):
        seen.append(source)
        if source == "kalshi":
            raise RuntimeError("database unavailable")
        return {"responses": 0, "records": 0}

    monkeypatch.setattr(sys, "argv", ["run_projection.py"])
    monkeypatch.setattr(run_projection, "run_source", run_source)
    assert run_projection.main() == 1
    assert seen == ["kalshi", "polymarket"]
