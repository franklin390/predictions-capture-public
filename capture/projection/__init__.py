"""Envelope -> normalized-table projection.

`raw.endpoint_responses` is the append-only preservation copy (ADR-005). This
package projects each captured response into the resource-specific `raw.*` tables
(markets, events, series, trades, clob_books, price_history), which are the
read-optimized surface the detection layer and analytics read from. The envelope
stays as redundancy; reads no longer hit the same table as the capture writes.

Decoupled by design: the projector maintains a per-response ledger over
`raw.endpoint_responses._id`, so it can run incrementally after each capture
cycle and backfill the whole history idempotently.
"""
from .projector import project_pending, resolve_record_type, ensure_checkpoint

__all__ = ["project_pending", "resolve_record_type", "ensure_checkpoint"]
