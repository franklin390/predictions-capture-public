#!/usr/bin/env python3
"""Diff this project's endpoint manifest (docs/endpoint-manifest.md) against a live
OpenAPI spec, and print what the spec has that the manifest doesn't.

This exists because a one-time review — human or AI — of "did we capture
everything" is a point-in-time claim about a target that changes on its own
schedule (Kalshi ships spec updates most Tuesday/Wednesdays). This script
turns that claim into something checked by machine against the primary
source, every time it's run, instead of asserted once and trusted forever.

Usage:
    python tools/check_endpoint_coverage.py kalshi \
        --spec-url https://docs.kalshi.com/openapi.yaml

    python tools/check_endpoint_coverage.py kalshi --spec-file openapi.yaml
    python tools/check_endpoint_coverage.py polymarket-gamma --spec-file gamma.yaml

Must be run somewhere with real internet access to the target domain — this
was built and unit-tested in a sandbox that can reach PyPI but not
docs.kalshi.com or polymarket.com, so the --spec-url path is exercised here
only against a local fixture (see tests/), not the live endpoint. Run it for
real from your own machine before trusting its output.

Exit code is 1 if the live spec has paths the manifest doesn't list — so
this is CI-friendly: wire it into a weekly scheduled job (matching Kalshi's
own release cadence) and it'll fail loudly the moment new API surface
appears, rather than that surface sitting undiscovered for months.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Iterable

import httpx
import yaml

MANIFEST_PATH = Path(__file__).resolve().parent.parent / "docs" / "endpoint-manifest.md"


def _section_lines(section: str, manifest_path: Path) -> list[str]:
    text = manifest_path.read_text(encoding="utf-8")
    match = re.search(rf"^\[{re.escape(section)}\]\s*$(.*?)(?=^\[|\Z)", text, re.M | re.S)
    if not match:
        raise ValueError(f"No [{section}] section in {manifest_path}")
    return [ln.strip() for ln in match.group(1).splitlines()]


def load_manifest(section: str, manifest_path: Path = MANIFEST_PATH) -> set[str]:
    """Parse the [section] block of the endpoint manifest into "METHOD /path" entries.

    Lines beginning with `!` declare deliberately-out-of-scope surface (see
    load_ignore) and are NOT captured endpoints, so they're excluded here.
    """
    endpoints = set()
    for line in _section_lines(section, manifest_path):
        if line and not line.startswith("#") and not line.startswith("!"):
            endpoints.add(_normalize(line))
    return endpoints


def load_ignore(section: str, manifest_path: Path = MANIFEST_PATH) -> list[str]:
    """Parse `!`-prefixed lines in the [section] block into ignore patterns.

    These are endpoints this project *deliberately* doesn't capture (trading,
    account, custody — see docs/project-context.md "Explicitly out of scope"). Without this,
    the checker would flag ~90 portfolio/order/account endpoints against Kalshi's
    real spec every run and drown a genuine new in-scope gap in the noise.

    A pattern is `METHOD PATH`, where METHOD may be `*` (any verb) and PATH may
    contain `*` (matches any run of characters, including `/`). Paths are
    normalized the same way as endpoints, so `{param}` segments collapse to `{}`.
    Example: `! * /portfolio/*` acknowledges every method under /portfolio.
    """
    patterns = []
    for line in _section_lines(section, manifest_path):
        if line.startswith("!"):
            # Strip the `!` marker and any trailing `# reason` comment; API paths
            # never contain `#`, so splitting on it is safe.
            pattern = line[1:].split("#", 1)[0].strip()
            if pattern:
                patterns.append(pattern)
    return patterns


def _pattern_to_regex(pattern: str) -> re.Pattern[str]:
    """Compile a `METHOD PATH` ignore pattern (with `*` wildcards) to a regex
    matched against a normalized "METHOD /path" entry.
    """
    method, path = pattern.split(" ", 1)
    method = method.upper()
    path = re.sub(r"\{[^}]+\}", "{}", path.rstrip("/") or "/")
    method_re = r"[A-Z]+" if method == "*" else re.escape(method)
    # Escape everything, then turn the escaped wildcard (\*) back into `.*`.
    path_re = re.escape(path).replace(r"\*", ".*")
    return re.compile(rf"^{method_re} {path_re}$")


def partition_ignored(
    entries: set[str], patterns: Iterable[str]
) -> tuple[set[str], set[str]]:
    """Split entries into (in_scope, out_of_scope) by the ignore patterns."""
    compiled = [_pattern_to_regex(p) for p in patterns]
    out_of_scope = {e for e in entries if any(rx.match(e) for rx in compiled)}
    return entries - out_of_scope, out_of_scope


def load_live_spec(
    *, spec_url: str | None = None, spec_file: Path | None = None
) -> set[str]:
    """Fetch (or read) an OpenAPI/Swagger doc and return every "METHOD /path"
    it declares, normalized the same way as the manifest.
    """
    if spec_file is not None:
        raw = spec_file.read_text(encoding="utf-8")
    elif spec_url is not None:
        resp = httpx.get(spec_url, timeout=30, follow_redirects=True)
        resp.raise_for_status()
        raw = resp.text
    else:
        raise ValueError("must pass spec_url or spec_file")

    spec = yaml.safe_load(raw)
    endpoints = set()
    for path, methods in (spec.get("paths") or {}).items():
        for method in methods:
            if method.upper() in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
                endpoints.add(_normalize(f"{method.upper()} {path}"))
    return endpoints


def _normalize(entry: str) -> str:
    """Collapse any {param}-style path segment to {} so manifest and live
    spec compare on shape, not on the specific placeholder name used.
    """
    method, path = entry.split(" ", 1)
    path = re.sub(r"\{[^}]+\}", "{}", path.rstrip("/") or "/")
    return f"{method.upper()} {path}"


def diff(manifest: set[str], live: set[str]) -> tuple[set[str], set[str]]:
    """Returns (missing_from_manifest, manifest_entries_not_in_live)."""
    return live - manifest, manifest - live


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("section", help="Section name in docs/endpoint-manifest.md, e.g. kalshi")
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--spec-url")
    src.add_argument("--spec-file", type=Path)
    parser.add_argument(
        "--show-ignored",
        action="store_true",
        help="Also list the out-of-scope endpoints suppressed by `!` patterns.",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    manifest = load_manifest(args.section)
    ignore = load_ignore(args.section)
    live = load_live_spec(spec_url=args.spec_url, spec_file=args.spec_file)

    missing, stale = diff(manifest, live)
    gaps, out_of_scope = partition_ignored(missing, ignore)

    if gaps:
        print(f"NOT CAPTURED — in the live spec, in scope, but not in endpoint manifest [{args.section}]:")
        for entry in sorted(gaps):
            print(f"  {entry}")
    if stale:
        print(f"STALE — in endpoint manifest [{args.section}] but not in the live spec (removed upstream?):")
        for entry in sorted(stale):
            print(f"  {entry}")
    if out_of_scope:
        if args.show_ignored:
            print(f"OUT OF SCOPE — acknowledged, not captured on purpose [{args.section}]:")
            for entry in sorted(out_of_scope):
                print(f"  {entry}")
        else:
            print(
                f"({len(out_of_scope)} out-of-scope endpoints acknowledged and suppressed; "
                "re-run with --show-ignored to list them.)"
            )

    if not gaps and not stale:
        print(
            f"[{args.section}] no drift: {len(manifest)} captured, "
            f"{len(out_of_scope)} out-of-scope, everything in the live spec accounted for."
        )
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
