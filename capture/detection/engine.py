"""The matching + classification engine. Pure and DB-free: it takes a market's
text and a jurisdiction's entity list, and returns which entities matched and
what legal bucket the market falls into.

Matching is case- AND accent-insensitive because the targets are Portuguese
("eleição", "Brasileirão", "Tarcísio") and the same market may spell them with
or without diacritics. Terms match on word boundaries so "LOUD" doesn't fire
inside "cloudy" and "Real" doesn't fire inside "really".
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from .config import Entity, Jurisdiction

# Classification outputs (what goes in market_detections.classification).
PROHIBITED = "prohibited"
FINANCIAL = "financial-referential"
REVIEW = "needs-manual-review"


def normalize(text: str) -> str:
    """Lowercase and strip accents (NFKD + drop combining marks). 'Eleição' and
    'ELEICAO' both become 'eleicao', so one config term matches every spelling.
    """
    decomposed = unicodedata.normalize("NFKD", text)
    without_marks = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return without_marks.lower()


def _term_pattern(term: str) -> re.Pattern[str]:
    # Word-boundary match on the normalized term. `(?<!\w)`/`(?!\w)` rather than
    # \b so multi-word terms and terms next to punctuation still anchor cleanly.
    norm = re.escape(normalize(term))
    return re.compile(rf"(?<!\w){norm}(?!\w)")


@dataclass(frozen=True)
class EntityMatch:
    entity: Entity
    term: str          # the specific surface form that matched
    snippet: str       # a bit of surrounding source text, for the evidence trail


@dataclass(frozen=True)
class DetectionResult:
    jurisdiction: str
    classification: str          # PROHIBITED | FINANCIAL | REVIEW
    matches: tuple[EntityMatch, ...]

    @property
    def matched_entity_names(self) -> list[str]:
        # De-duplicated, order-preserving.
        seen: dict[str, None] = {}
        for m in self.matches:
            seen.setdefault(m.entity.name, None)
        return list(seen)

    @property
    def themes(self) -> list[str]:
        seen: dict[str, None] = {}
        for m in self.matches:
            if m.entity.theme:
                seen.setdefault(m.entity.theme, None)
        return list(seen)


def _snippet(haystack: str, match: re.Match[str], radius: int = 40) -> str:
    start = max(0, match.start() - radius)
    end = min(len(haystack), match.end() + radius)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(haystack) else ""
    return f"{prefix}{haystack[start:end].strip()}{suffix}"


def find_matches(texts: list[str], entities: tuple[Entity, ...]) -> list[EntityMatch]:
    """Every (entity, term) that appears in any of `texts`. A market's fields are
    normalized once; the ORIGINAL text is used for the snippet so evidence keeps
    the real spelling/accents.
    """
    matches: list[EntityMatch] = []
    for original in texts:
        if not original:
            continue
        normalized = normalize(original)
        for entity in entities:
            for term in entity.terms:
                m = _term_pattern(term).search(normalized)
                if m:
                    matches.append(
                        EntityMatch(entity=entity, term=term, snippet=_snippet(original, m))
                    )
                    break  # one hit per entity per field is enough
    return matches


def classify(matches: list[EntityMatch]) -> str | None:
    """Reduce a market's matches to one legal bucket, or None if nothing matched.

    Conflicting signals (a market that name-drops both a prohibited entity and a
    financial-referential one — e.g. "Ibovespa closes up the day Lula wins") and
    any `review`-category match both resolve to needs-manual-review: the tool
    surfaces the ambiguity rather than guessing on the load-bearing legal call.
    """
    if not matches:
        return None
    categories = {m.entity.category for m in matches}
    if "review" in categories:
        return REVIEW
    if "prohibited" in categories and "financial-referential" in categories:
        return REVIEW
    if "prohibited" in categories:
        return PROHIBITED
    if "financial-referential" in categories:
        return FINANCIAL
    return REVIEW  # unreachable given VALID_CATEGORIES, but explicit


def detect(texts: list[str], jurisdiction: Jurisdiction) -> DetectionResult | None:
    """Run one market's text fields against one jurisdiction. Returns None when
    the market doesn't reference the jurisdiction at all (the common case).
    """
    matches = find_matches(texts, jurisdiction.entities)
    classification = classify(matches)
    if classification is None:
        return None
    return DetectionResult(
        jurisdiction=jurisdiction.code,
        classification=classification,
        matches=tuple(matches),
    )
