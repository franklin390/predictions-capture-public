"""Detection / classification layer (roadmap step 3).

Reads the raw capture tables (NOT the live APIs — see docs/project-context.md) and flags
markets that reference a configured jurisdiction's entities, classifying each
into a legal bucket. The matching engine is pure and DB-free (engine.py); the
jurisdiction/entity lists live in jurisdictions.yaml so expansion to a new
jurisdiction is config + sales, not a rewrite.
"""
