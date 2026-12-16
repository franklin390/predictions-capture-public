"""Pull the human-readable text fields out of each raw record shape, so the
engine matches on titles/descriptions/rules rather than on tickers and ids.

Which fields carry meaning differs by source and by Kalshi's own schema drift
(title/subtitle -> yes_sub_title/no_sub_title), so this is deliberately a
generous, forgiving extraction: it takes any of the known text keys that are
present, ignores the rest, and never assumes a field exists.
"""
from __future__ import annotations

from typing import Any

# Text-bearing fields per source. Missing keys are simply skipped.
TEXT_FIELDS: dict[str, list[str]] = {
    "kalshi_market": [
        "title", "subtitle", "yes_sub_title", "no_sub_title",
        "rules_primary", "rules_secondary",
    ],
    "kalshi_event": ["title", "sub_title", "category"],
    "kalshi_series": ["title", "category"],
    "polymarket_market": ["question", "description", "groupItemTitle"],
    "polymarket_event": ["title", "description"],
}


def _stringify(value: Any) -> list[str]:
    """A field may be a plain string, or a list (Kalshi series `tags`,
    Polymarket JSON-encoded arrays). Flatten to a list of strings; ignore
    numbers/bools/nulls, which never carry entity names.
    """
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        out: list[str] = []
        for item in value:
            out.extend(_stringify(item))
        return out
    return []


def _nested_event_texts(value: Any) -> list[str]:
    """Polymarket markets carry their parent event(s) inline as `events`: a list
    of objects. A market's own question can be just a candidate's name ("Will
    Fernando Haddad win...") while the jurisdiction/election context ("Brazil
    Presidential Election") lives only on the nested event's `title` — so
    without this, that market's text never mentions the election at all and no
    entity list, however complete, would catch it.

    Deliberately TITLE ONLY, not `description`: the event description is long
    boilerplate resolution-rules prose shared verbatim across thousands of
    unrelated markets (e.g. every sports/esports market says "...resolve based
    on the underlying real-world match..."), which false-triggers ambiguous
    `review`-category entities like "Real" at massive scale — found 2026-08-25
    when this addition initially also pulled `description` and inflated
    needs-manual-review by ~1,270 markets. The event title is short, structured,
    and is where 99%+ of the jurisdiction signal actually lives (verified against
    the Brazilian-election reconciliation gap).
    """
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for item in value:
        if isinstance(item, dict):
            out.extend(_stringify(item.get("title")))
    return out


def extract_texts(source: str, raw: dict[str, Any]) -> list[str]:
    """Return the list of text strings to match for one raw record.

    `source` is a key of TEXT_FIELDS (e.g. "kalshi_market"). Also always folds
    in `tags` if present (both platforms use it, shape varies), since Kalshi's
    own category/tag signal is a stronger classifier than free-text titles. A
    Polymarket market additionally folds in its nested parent event's TITLE
    (see `_nested_event_texts` — title only, not description) — Kalshi markets
    carry only an `event_ticker` id, not an inline event object, so no
    equivalent is needed there; the Kalshi event's own text is already covered
    by the separate `kalshi_event` detection source.
    """
    fields = TEXT_FIELDS.get(source)
    if fields is None:
        raise ValueError(f"unknown detection source {source!r}")
    texts: list[str] = []
    for field in fields:
        texts.extend(_stringify(raw.get(field)))
    texts.extend(_stringify(raw.get("tags")))
    if source == "polymarket_market":
        texts.extend(_nested_event_texts(raw.get("events")))
    return texts
