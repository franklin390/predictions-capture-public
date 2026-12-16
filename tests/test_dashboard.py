"""Guardrails for the operational dashboard markup.

The dashboard ships as a single self-contained HTML string served straight from
memory (capture/api/dashboard.py). These checks fail the build if a future edit
either (a) reaches out to an external resource — which would break the "opening
this page never makes a third-party request" guarantee and stop it working
offline — or (b) drops one of the structural anchors the front-end JS and the
API contract depend on.
"""
from __future__ import annotations

import re

from capture.api.dashboard import DASHBOARD_HTML


def test_page_is_fully_self_contained():
    """No external network resources: the page must render with zero outbound
    requests except to this API's own /api/* JSON routes (which are relative)."""
    offenders = []
    for match in re.finditer(r"https?://[^\s\"')]+", DASHBOARD_HTML):
        offenders.append(f"absolute URL: {match.group(0)}")
    for pattern, why in [
        (r"<link\b", "<link> (external stylesheet/resource)"),
        (r"<script[^>]*\bsrc=", "<script src> (external script)"),
        (r"@import", "@import (external CSS)"),
        (r"url\(\s*['\"]?https?:", "CSS url() to a remote host"),
        (r"<img\b", "<img> (needs an external/asset source)"),
    ]:
        if re.search(pattern, DASHBOARD_HTML, re.I):
            offenders.append(why)
    assert not offenders, "dashboard is no longer self-contained: " + "; ".join(offenders)


def test_structural_anchors_present():
    """IDs / hooks the front-end script and tests rely on must all exist."""
    required = [
        # views + navigation
        'id="executive"', 'id="kalshi"', 'id="polymarket"',
        'data-view="executive"', 'data-view="kalshi"', 'data-view="polymarket"',
        # charts + their tooltips
        'id="executive-chart"', 'id="kalshi-chart"', 'id="polymarket-chart"',
        'id="executive-tip"', 'id="kalshi-tip"', 'id="polymarket-tip"',
        # tables + endpoint filters
        'id="kalshi-table"', 'id="polymarket-table"',
        'id="kalshi-endpoint-filter"', 'id="polymarket-endpoint-filter"',
        # controls
        'id="range-controls"', 'id="tz-controls"', 'id="theme-toggle"', 'id="refresh"',
        'data-hours="168"', 'data-tz="America/Sao_Paulo"', 'data-tz="UTC"',
        # dropdown triggers + page-wide tooltips
        'id="range-trigger"', 'id="tz-trigger"', 'data-tip=',
        # copy / feature markers the API test also pins
        "Capture operations", "API contract watch", "need configuration", "need discovery",
    ]
    missing = [marker for marker in required if marker not in DASHBOARD_HTML]
    assert not missing, f"dashboard lost required markers: {missing}"


def test_consumes_the_documented_api_routes():
    """The client must call exactly the routes the WSGI app serves."""
    for route in (
        "/api/summary",
        "/api/observability/kalshi/endpoints?hours=",
        "/api/observability/polymarket/endpoints?hours=",
        "/api/observability/kalshi/contracts",
        "/api/observability/polymarket/contracts",
    ):
        assert route in DASHBOARD_HTML, f"dashboard stopped requesting {route}"


def test_auto_refresh_is_wired():
    assert "setInterval(load,10000)" in DASHBOARD_HTML


def test_three_view_sections_are_balanced():
    """Open/close tag balance on the <section> and <main> scaffolding."""
    assert DASHBOARD_HTML.count('<section') == 3
    assert DASHBOARD_HTML.count('</section>') == 3
    assert DASHBOARD_HTML.count('<main') == DASHBOARD_HTML.count('</main>') == 1
