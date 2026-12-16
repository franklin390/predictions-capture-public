"""Tests for the detection engine, config loader, and source adapters — the
part with real logic. All DB-free (the engine is pure), so no Postgres needed.
"""
from __future__ import annotations

import pytest

from capture.detection.adapters import extract_texts
from capture.detection.config import (
    Entity,
    Jurisdiction,
    load_jurisdictions,
)
from capture.detection.engine import (
    FINANCIAL,
    PROHIBITED,
    REVIEW,
    classify,
    detect,
    find_matches,
    normalize,
)


def _jur(*entities: Entity) -> Jurisdiction:
    return Jurisdiction(code="BR", name="Brazil", entities=tuple(entities))


LULA = Entity(name="Lula", category="prohibited", theme="politics")
IBOV = Entity(name="Ibovespa", category="financial-referential", theme="financial", aliases=("IBOV",))
LOUD = Entity(name="LOUD", category="review", theme="esports")
ELEICAO = Entity(name="eleição presidencial", category="prohibited", theme="politics")


# --- normalize -------------------------------------------------------------

def test_normalize_strips_accents_and_lowercases() -> None:
    assert normalize("Eleição Presidencial") == "eleicao presidencial"
    assert normalize("BRASILEIRÃO") == "brasileirao"
    assert normalize("Tarcísio") == "tarcisio"


# --- matching --------------------------------------------------------------

def test_find_matches_is_accent_and_case_insensitive() -> None:
    matches = find_matches(["Quem vence a ELEICAO presidencial?"], (ELEICAO,))
    assert len(matches) == 1
    assert matches[0].entity is ELEICAO
    # snippet preserves the original text
    assert "ELEICAO" in matches[0].snippet


def test_find_matches_respects_word_boundaries() -> None:
    # "LOUD" must not fire inside "cloudy"; "Lula" must not fire inside "Lulafan"
    assert find_matches(["a cloudy day"], (LOUD,)) == []
    assert find_matches(["Lulafanpage"], (LULA,)) == []
    assert len(find_matches(["cloudy but LOUD won"], (LOUD,))) == 1


def test_find_matches_uses_aliases() -> None:
    matches = find_matches(["IBOV hits record"], (IBOV,))
    assert len(matches) == 1
    assert matches[0].term == "IBOV"


# --- classification --------------------------------------------------------

def test_classify_prohibited_only() -> None:
    matches = find_matches(["Will Lula win?"], (LULA, IBOV))
    assert classify(matches) == PROHIBITED


def test_classify_financial_only() -> None:
    matches = find_matches(["Ibovespa above 140k?"], (LULA, IBOV))
    assert classify(matches) == FINANCIAL


def test_classify_conflicting_signals_needs_review() -> None:
    # references both a prohibited and a financial-referential entity
    matches = find_matches(["Ibovespa up the day Lula wins?"], (LULA, IBOV))
    assert classify(matches) == REVIEW


def test_classify_review_entity_forces_review_even_alone() -> None:
    matches = find_matches(["Does LOUD win the major?"], (LOUD, IBOV))
    assert classify(matches) == REVIEW


def test_classify_no_matches_is_none() -> None:
    assert classify([]) is None


# --- detect (end to end, still DB-free) ------------------------------------

def test_detect_returns_none_when_market_is_unrelated() -> None:
    result = detect(["Will it rain in Ohio tomorrow?"], _jur(LULA, IBOV))
    assert result is None


def test_detect_reports_matched_entities_and_themes() -> None:
    result = detect(["Ibovespa close and the eleição presidencial"], _jur(IBOV, ELEICAO))
    assert result is not None
    assert result.classification == REVIEW  # financial + prohibited -> review
    assert set(result.matched_entity_names) == {"Ibovespa", "eleição presidencial"}
    assert set(result.themes) == {"financial", "politics"}


# --- adapters --------------------------------------------------------------

def test_extract_texts_kalshi_market_pulls_known_fields() -> None:
    raw = {
        "ticker": "KXPRES-BR",
        "title": "Brazil presidential election winner",
        "yes_sub_title": "Lula",
        "rules_primary": "Settles YES if...",
        "volume": 123,  # non-text, ignored
    }
    texts = extract_texts("kalshi_market", raw)
    assert "Brazil presidential election winner" in texts
    assert "Lula" in texts
    assert 123 not in texts  # numbers dropped


def test_extract_texts_flattens_list_valued_tags() -> None:
    raw = {"title": "Fed decision", "tags": ["Economics", "Rates"]}
    texts = extract_texts("kalshi_series", raw)
    assert "Economics" in texts
    assert "Rates" in texts


def test_extract_texts_unknown_source_raises() -> None:
    with pytest.raises(ValueError):
        extract_texts("mystery_source", {})


def test_extract_texts_polymarket_market_pulls_nested_event_title() -> None:
    # A market whose OWN text is just a candidate's name still needs to surface
    # the election/jurisdiction context that lives only on its parent event.
    raw = {
        "conditionId": "0xabc",
        "question": "Will Fernando Haddad win the 2026 Brazilian presidential election?",
        "events": [{"title": "Brazil Presidential Election", "description": "2026 race"}],
    }
    texts = extract_texts("polymarket_market", raw)
    assert "Brazil Presidential Election" in texts
    # description is deliberately NOT pulled in: it's long boilerplate
    # resolution-rules prose shared across thousands of unrelated markets and
    # false-triggers ambiguous entities at scale (found 2026-08-25 — see the
    # docstring on _nested_event_texts).
    assert "2026 race" not in texts


def test_extract_texts_polymarket_market_tolerates_missing_events() -> None:
    assert extract_texts("polymarket_market", {"question": "no events key"}) == ["no events key"]
    assert extract_texts("polymarket_market", {"question": "q", "events": []}) == ["q"]
    assert extract_texts("polymarket_market", {"question": "q", "events": "not-a-list"}) == ["q"]


def test_extract_texts_kalshi_market_ignores_nested_event_key() -> None:
    # Kalshi markets carry only an event_ticker id, not an inline event object —
    # the nested-event extraction must be Polymarket-only and never raise here.
    raw = {"title": "t", "events": [{"title": "should be ignored"}]}
    assert extract_texts("kalshi_market", raw) == ["t"]


# --- config loader ---------------------------------------------------------

def test_load_jurisdictions_reads_shipped_config() -> None:
    juris = load_jurisdictions()
    assert "BR" in juris
    names = {e.name for e in juris["BR"].entities}
    assert "Lula" in names
    assert "Ibovespa" in names
    # every category is valid (the loader would have raised otherwise)
    assert all(e.category in {"prohibited", "financial-referential", "review"} for e in juris["BR"].entities)


def test_shipped_config_catches_presidential_and_legislative_election_via_event_title() -> None:
    # Regression for the reconciliation gap found 2026-08-24: the entity engine
    # was missing ~US$78.7M of Brazilian election markets because (a) a market's
    # own question is just a candidate's name with no election context, and (b)
    # legislative races never say "presidential". Both close via jurisdictions.yaml
    # aliases + nested event-title extraction (adapters.py).
    br = load_jurisdictions()["BR"]

    haddad_market = {
        "question": "Will Fernando Haddad win the 2026 Brazilian presidential election?",
        "events": [{"title": "Brazil Presidential Election"}],
    }
    result = detect(extract_texts("polymarket_market", haddad_market), br)
    assert result is not None and result.classification == PROHIBITED

    senate_market = {
        "question": "Will Partido Liberal (PL) win the most seats in the next Brazilian Senate election?",
        "events": [{"title": "Next Brazil Senate Election: Most Seats Won"}],
    }
    result = detect(extract_texts("polymarket_market", senate_market), br)
    assert result is not None and result.classification == PROHIBITED

    chamber_market = {
        "question": "Will Partido Liberal (PL) hold the most seats in the Brazilian Chamber?",
        "events": [{"title": "Brazil Chamber of Deputies Election Winner"}],
    }
    result = detect(extract_texts("polymarket_market", chamber_market), br)
    assert result is not None and result.classification == PROHIBITED


def test_load_jurisdictions_rejects_bad_category(tmp_path) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text(
        "jurisdictions:\n"
        "  BR:\n"
        "    name: Brazil\n"
        "    entities:\n"
        "      - name: Lula\n"
        "        category: not-a-real-bucket\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        load_jurisdictions(bad)
