from __future__ import annotations

from pathlib import Path

from tools.check_endpoint_coverage import (
    diff,
    load_ignore,
    load_live_spec,
    load_manifest,
    partition_ignored,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def test_load_manifest_reads_kalshi_section() -> None:
    manifest = load_manifest("kalshi")
    assert "GET /markets" in manifest
    assert "GET /events/multivariate" in manifest
    assert "GET /search/tags_by_categories" in manifest
    # the evidence-timeline reads are captured now too
    assert "GET /markets/{}/orderbook" in manifest
    assert "GET /markets/candlesticks" in manifest
    # Every documented GET is explicitly represented, including restricted reads.
    assert "GET /portfolio/orders" in manifest
    # sanity: shouldn't accidentally pull in the polymarket section
    assert len(manifest) >= 75


def test_load_ignore_reads_out_of_scope_patterns() -> None:
    patterns = load_ignore("kalshi")
    # inline `# reason` comments must be stripped off the pattern
    assert "POST /*" in patterns
    assert "DELETE /*" in patterns
    assert all("#" not in p for p in patterns)


def test_partition_ignored_splits_in_scope_from_out_of_scope() -> None:
    entries = {
        "GET /portfolio/orders",
        "POST /portfolio/events/orders",
        "DELETE /api_keys/{}",
        "GET /exchange/status",  # captured public operational read
        "GET /historical/orders",
        "GET /historical/markets",  # captured historical backfill read
        "GET /markets/{}/liquidity",  # hypothetical new in-scope surface, not ignored
    }
    in_scope, out_of_scope = partition_ignored(entries, load_ignore("kalshi"))
    assert out_of_scope == {"POST /portfolio/events/orders", "DELETE /api_keys/{}"}
    assert in_scope == {
        "GET /portfolio/orders", "GET /exchange/status", "GET /historical/orders",
        "GET /historical/markets", "GET /markets/{}/liquidity",
    }


def test_load_manifest_reads_polymarket_section() -> None:
    manifest = load_manifest("polymarket-gamma")
    assert {"GET /markets", "GET /events", "GET /tags", "GET /markets/{}"} <= manifest
    assert len(manifest) >= 15


def test_load_live_spec_extracts_paths_and_methods_from_fixture() -> None:
    live = load_live_spec(spec_file=FIXTURES / "kalshi_openapi_fixture.yaml")
    assert "GET /markets" in live
    assert "GET /portfolio/orders" in live
    assert "POST /portfolio/orders" in live  # same path, two methods -> two entries


def test_path_param_segments_normalize_for_comparison() -> None:
    live = load_live_spec(spec_file=FIXTURES / "kalshi_openapi_fixture.yaml")
    # {ticker} in the fixture must normalize to {} so it compares by shape
    assert "GET /markets/{}/orderbook" in live
    assert "GET /markets/{ticker}/orderbook" not in live


def test_diff_flags_real_gaps_against_current_manifest() -> None:
    """This is the actual point of the tool: given what's really in
    the endpoint manifest today, does the fixture (which intentionally includes a
    newly documented GET is flagged, while a mutation is acknowledged by the
    universal no-mutation policy?
    """
    manifest = load_manifest("kalshi")
    live = load_live_spec(spec_file=FIXTURES / "kalshi_openapi_fixture.yaml")

    missing, stale = diff(manifest, live)

    # A new GET is a true gap. Existing restricted and detail GETs are present.
    assert "GET /markets/{}/liquidity" in missing  # hypothetical new in-scope surface
    assert "GET /markets/{}" not in missing
    assert "GET /portfolio/orders" not in missing
    assert "POST /portfolio/orders" in missing
    # ...endpoints now captured (orderbook, candlesticks) must NOT be flagged
    assert "GET /markets/{}/orderbook" not in missing
    assert "GET /markets/candlesticks" not in missing
    assert "GET /markets" not in missing
    # The small fixture intentionally predates the expanded live catalog, so
    # current captured endpoints absent from it are reported as stale here.
    assert "GET /account/endpoint_costs" in stale

    # The mutation is suppressed; the new GET remains actionable.
    gaps, out_of_scope = partition_ignored(missing, load_ignore("kalshi"))
    assert gaps == {"GET /markets/{}/liquidity"}
    assert out_of_scope == {"POST /portfolio/orders"}


def test_diff_is_clean_when_manifest_and_spec_match_exactly() -> None:
    manifest = {"GET /markets", "GET /events"}
    live = {"GET /markets", "GET /events"}
    missing, stale = diff(manifest, live)
    assert missing == set()
    assert stale == set()
