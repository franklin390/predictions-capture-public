"""Load and validate jurisdictions.yaml into typed objects.

Kept separate from the matching engine so the engine can be unit-tested with
hand-built Entity objects, no YAML file needed.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

# The three legal buckets a match can imply (mirrors the dim_categoria_legal
# concept). `review` = a match isn't conclusive on its own; a human decides.
VALID_CATEGORIES = {"prohibited", "financial-referential", "review"}

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent.parent / "jurisdictions.yaml"


@dataclass(frozen=True)
class Entity:
    name: str
    category: str
    theme: str = ""
    aliases: tuple[str, ...] = ()

    @property
    def terms(self) -> tuple[str, ...]:
        """Every surface form to match: the canonical name plus any aliases."""
        return (self.name, *self.aliases)


@dataclass(frozen=True)
class Jurisdiction:
    code: str
    name: str
    entities: tuple[Entity, ...]
    basis: str = ""


def _parse_entity(raw: dict) -> Entity:
    name = raw.get("name")
    category = raw.get("category")
    if not name:
        raise ValueError(f"entity missing 'name': {raw!r}")
    if category not in VALID_CATEGORIES:
        raise ValueError(
            f"entity {name!r} has category {category!r}; must be one of "
            f"{sorted(VALID_CATEGORIES)}"
        )
    aliases = tuple(raw.get("aliases") or ())
    return Entity(name=name, category=category, theme=raw.get("theme", ""), aliases=aliases)


def load_jurisdictions(config_path: Path | str = DEFAULT_CONFIG_PATH) -> dict[str, Jurisdiction]:
    """Parse the config file into {code: Jurisdiction}. Raises ValueError on a
    malformed entity so a typo in the config fails loudly, not silently.
    """
    text = Path(config_path).read_text(encoding="utf-8")
    data = yaml.safe_load(text) or {}
    result: dict[str, Jurisdiction] = {}
    for code, block in (data.get("jurisdictions") or {}).items():
        entities = tuple(_parse_entity(e) for e in (block.get("entities") or []))
        result[code] = Jurisdiction(
            code=code,
            name=block.get("name", code),
            entities=entities,
            basis=block.get("basis", ""),
        )
    if not result:
        raise ValueError(f"no jurisdictions found in {config_path}")
    return result
