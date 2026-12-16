"""Bounded, checkpointed capture of registry-approved Polymarket public reads.

Gamma is the discovery surface.  It supplies catalogue IDs and the CLOB token
IDs used to fan out individual public market-data calls.  Every HTTP response
is persisted by the observer before any identifier extraction happens, keeping
the raw landing zone complete even when an upstream shape changes.
"""
from __future__ import annotations

import json
import logging
import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from .. import db
from .client import PolymarketClient, PolymarketClobClient

logger = logging.getLogger(__name__)

GAMMA_ROOT_PAGINATED = ("/markets", "/events", "/series", "/tags", "/sports", "/teams")
GAMMA_KEYSET_PAGINATED = ("/markets/keyset", "/events/keyset")
GAMMA_ROOT_SINGLETON = ("/sports/market-types",)
FANOUT_POLICY_VERSION = "public-v5"
# Gamma rejects offset values above this bound and instructs callers to use the
# independently captured keyset endpoints for the deeper catalogue walk.
GAMMA_OFFSET_MAX = 2_000
FANOUT_RESPONSE_LIMIT = 1
# Token IDs are long ERC-1155 integers. Although the documented API permits up
# to 500 values, intermediary URI limits are much lower than that theoretical
# maximum. Ten keeps every GET query comfortably below common proxy limits.
MAX_CLOB_BATCH_TOKENS = 10

GAMMA_FANOUT: dict[str, tuple[str, tuple[str, ...]]] = {
    "/markets/{id}": ("/markets", ("id",)),
    "/markets/{id}/tags": ("/markets", ("id",)),
    "/markets/slug/{slug}": ("/markets", ("slug",)),
    "/events/{id}": ("/events", ("id",)),
    "/events/{id}/tags": ("/events", ("id",)),
    "/events/slug/{slug}": ("/events", ("slug",)),
    "/series/{id}": ("/series", ("id",)),
    "/tags/{id}": ("/tags", ("id",)),
    "/tags/{id}/related-tags": ("/tags", ("id",)),
    "/tags/{id}/related-tags/tags": ("/tags", ("id",)),
    "/tags/slug/{slug}": ("/tags", ("slug",)),
    "/tags/slug/{slug}/related-tags": ("/tags", ("slug",)),
    "/tags/slug/{slug}/related-tags/tags": ("/tags", ("slug",)),
}

# These calls use a Gamma market's ERC-1155 outcome token.  The CLOB has
# batch variants too, but their POST request bodies are deliberately excluded:
# the public-capture policy executes GET only.
CLOB_TOKEN_READS: dict[str, dict[str, Any]] = {
    "/book": {"token_id": "{token_id}"},
    "/fee-rate": {"token_id": "{token_id}"},
    "/fee-rate/{token_id}": {},
    "/last-trade-price": {"token_id": "{token_id}"},
    "/midpoint": {"token_id": "{token_id}"},
    "/price": {"token_id": "{token_id}", "side": "BUY"},
    "/prices-history": {"market": "{token_id}", "interval": "1d", "fidelity": 60},
    "/spread": {"token_id": "{token_id}"},
    "/tick-size": {"token_id": "{token_id}"},
    "/tick-size/{token_id}": {},
}

# Documented CLOB GET batch endpoints.  The complete token group is retained in
# request_parameters while resource_key is a compact digest, keeping the unique
# task index well below PostgreSQL's index-row size limit.
CLOB_BATCH_READS = ("/last-trades-prices", "/midpoints", "/prices")
CLOB_ROOT_SINGLETON = ("/fee-rate", "/tick-size")


@dataclass(frozen=True)
class TaskExecution:
    responses: int
    complete: bool
    checkpoint: dict[str, Any]


def _gamma_key(path: str) -> str:
    return f"polymarket.gamma:GET:{path}"


def _clob_key(path: str) -> str:
    return f"polymarket.clob:GET:{path}"


def _page_fingerprint(payload: Any) -> str:
    """Return a stable identity for a catalogue page returned by Gamma.

    Gamma catalogue endpoints normally advance through ``offset``.  Some
    routes can instead return the same page after an offset has been supplied.
    Treating that repeated payload as another page would create an endless
    append-only capture loop.  The response itself is still retained by the
    observer; this fingerprint only tells the queue to close the current walk.
    """
    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _catalogue_records(payload: Any) -> list[dict[str, Any]]:
    """Return only entities from the captured catalogue page itself.

    Gamma embeds related entities inside a market or event. Recursing into the
    complete JSON document makes a child route receive values from unrelated
    nested objects (for example, a market slug as an event slug). Fan-out is
    therefore intentionally one level deep: either a bare list response or
    the documented ``data`` list envelope.
    """
    if isinstance(payload, list):
        return [record for record in payload if isinstance(record, dict)]
    if isinstance(payload, dict):
        data = payload.get("data")
        if isinstance(data, list):
            return [record for record in data if isinstance(record, dict)]
    return []


def _identifiers(payload: Any, fields: tuple[str, ...]) -> set[str]:
    return {
        str(record[field])
        for record in _catalogue_records(payload)
        for field in fields
        if isinstance(record.get(field), (str, int)) and str(record[field])
    }


def _token_ids(payload: Any) -> set[str]:
    found: set[str] = set()
    for record in _catalogue_records(payload):
        value = record.get("clobTokenIds")
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except json.JSONDecodeError:
                value = []
        if isinstance(value, list):
            found.update(str(token) for token in value if isinstance(token, (str, int)) and str(token))
    return found


def _eligible(conn) -> set[str]:
    with conn.cursor() as cur:
        cur.execute("SELECT endpoint FROM operations.endpoint_registry WHERE capture_decision = 'captured'")
        return {row[0] for row in cur.fetchall()}


def _batch_parameters(path: str, token_ids: list[str]) -> dict[str, str]:
    """Build the documented query contract for one <=500-token CLOB batch."""
    tokens = ",".join(token_ids)
    if path == "/prices":
        # The API pairs each token with the matching side.  Repeat every token
        # once for BUY and once for SELL so both public prices are preserved.
        doubled = token_ids + token_ids
        return {"token_ids": ",".join(doubled), "sides": ",".join(["BUY"] * len(token_ids) + ["SELL"] * len(token_ids))}
    return {"token_ids": tokens}


def _batch_resource_key(path: str, token_ids: list[str]) -> str:
    material = f"{path}:{','.join(token_ids)}".encode("utf-8")
    return f"batch:{hashlib.sha256(material).hexdigest()}"


def seed_public_tasks(conn) -> int:
    """Queue only registry-approved root Gamma catalogue reads."""
    eligible = _eligible(conn)
    seeded = 0
    for path in (*GAMMA_ROOT_PAGINATED, *GAMMA_KEYSET_PAGINATED, *GAMMA_ROOT_SINGLETON):
        if _gamma_key(path) in eligible:
            db.enqueue_capture_task(conn, endpoint_key=_gamma_key(path), priority=20)
            seeded += 1
    for path in CLOB_ROOT_SINGLETON:
        if _clob_key(path) in eligible:
            db.enqueue_capture_task(conn, endpoint_key=_clob_key(path), priority=25)
            seeded += 1
    return seeded


def seed_fanout_tasks(conn) -> int:
    """Derive child tasks once per preserved raw response, using watermarks."""
    eligible = _eligible(conn)
    seeded = 0
    parents = {parent for parent, _fields in GAMMA_FANOUT.values()}
    for parent in parents:
        parent_key = _gamma_key(parent)
        checkpoint_key = f"{parent_key}:fanout:{FANOUT_POLICY_VERSION}"
        children = [(child, fields) for child, (candidate, fields) in GAMMA_FANOUT.items() if candidate == parent]
        for response_id, payload in db.unprocessed_fanout_responses(
            conn, parent_endpoint_key=parent_key, checkpoint_key=checkpoint_key,
            limit=FANOUT_RESPONSE_LIMIT, latest_first=True,
        ):
            for child, fields in children:
                key = _gamma_key(child)
                if key in eligible:
                    for identifier in _identifiers(payload, fields):
                        db.enqueue_capture_task(conn, endpoint_key=key, resource_key=identifier, priority=60)
                        seeded += 1
            if parent == "/markets":
                token_ids = sorted(_token_ids(payload))
                for token_id in token_ids:
                    for path, parameters in CLOB_TOKEN_READS.items():
                        key = _clob_key(path)
                        if key in eligible:
                            db.enqueue_capture_task(conn, endpoint_key=key, resource_key=token_id, request_parameters=parameters, priority=80)
                            seeded += 1
                for path in CLOB_BATCH_READS:
                    key = _clob_key(path)
                    if key in eligible:
                        for offset in range(0, len(token_ids), MAX_CLOB_BATCH_TOKENS):
                            group = token_ids[offset:offset + MAX_CLOB_BATCH_TOKENS]
                            if group:
                                db.enqueue_capture_task(conn, endpoint_key=key, resource_key=_batch_resource_key(path, group), request_parameters=_batch_parameters(path, group), priority=75)
                                seeded += 1
            db.advance_fanout_checkpoint(
                conn, parent_endpoint_key=parent_key, response_id=response_id,
                checkpoint_key=checkpoint_key,
            )
    return seeded


def execute_task(conn, task: db.CaptureTask, *, max_pages: int = 10) -> TaskExecution:
    """Perform one task, preserving each HTTP response and checkpointing pages."""
    gamma_prefix, clob_prefix = "polymarket.gamma:GET:", "polymarket.clob:GET:"
    is_gamma = task.endpoint_key.startswith(gamma_prefix)
    prefix = gamma_prefix if is_gamma else clob_prefix
    if not task.endpoint_key.startswith(prefix):
        raise ValueError(f"not a supported Polymarket task: {task.endpoint_key}")
    template = task.endpoint_key.removeprefix(prefix)
    path = (template.replace("{id}", task.resource_key)
            .replace("{slug}", task.resource_key)
            .replace("{token_id}", task.resource_key))
    params = {key: (task.resource_key if value == "{token_id}" else value) for key, value in task.request_parameters.items()}
    run_id = db.log_run_start(conn, source="polymarket", resource=f"queue:{template}")
    responses = 0
    try:
        if is_gamma:
            with PolymarketClient(response_observer=db.response_observer(conn, run_id, endpoint_key_override=task.endpoint_key)) as client:
                if template in GAMMA_KEYSET_PAGINATED:
                    cursor = task.checkpoint.get("after_cursor")
                    seen_cursors: set[str] = set()
                    for _ in range(max_pages):
                        query = {"limit": 100}
                        if cursor:
                            query["after_cursor"] = cursor
                        page = client.get_public(path, params=query)
                        responses += 1
                        next_cursor = page.get("next_cursor") if isinstance(page, dict) else None
                        if not next_cursor:
                            db.log_run_finish(conn, run_id, rows_written=responses)
                            return TaskExecution(responses, True, {})
                        next_cursor = str(next_cursor)
                        if next_cursor == cursor or next_cursor in seen_cursors:
                            logger.warning("Gamma keyset cursor repeated; closing public walk for %s", template)
                            db.log_run_finish(conn, run_id, rows_written=responses)
                            return TaskExecution(responses, True, {})
                        seen_cursors.add(next_cursor)
                        cursor = next_cursor
                    db.log_run_finish(conn, run_id, rows_written=responses)
                    return TaskExecution(responses, False, {"after_cursor": cursor})
                if template in GAMMA_ROOT_PAGINATED:
                    offset = int(task.checkpoint.get("offset", 0))
                    previous_page = task.checkpoint.get("last_page_sha256")
                    seen_pages: set[str] = set()
                    for page in client.iter_public_pages(
                        path, params={**params, "offset": offset}, max_offset=GAMMA_OFFSET_MAX,
                    ):
                        responses += 1
                        batch = page if isinstance(page, list) else page.get("data", []) if isinstance(page, dict) else []
                        if not isinstance(batch, list) or not batch:
                            db.log_run_finish(conn, run_id, rows_written=responses)
                            return TaskExecution(responses, True, {})
                        page_fingerprint = _page_fingerprint(page)
                        if page_fingerprint == previous_page or page_fingerprint in seen_pages:
                            logger.warning(
                                "Gamma ignored offset or repeated a page; closing public walk for %s at offset %s",
                                template,
                                offset,
                            )
                            db.log_run_finish(conn, run_id, rows_written=responses)
                            return TaskExecution(responses, True, {})
                        seen_pages.add(page_fingerprint)
                        offset += len(batch)
                        if responses >= max_pages:
                            db.log_run_finish(conn, run_id, rows_written=responses)
                            return TaskExecution(
                                responses,
                                False,
                                {"offset": offset, "last_page_sha256": page_fingerprint},
                            )
                else:
                    client.get_public(path, params=params)
                    responses = 1
        else:
            with PolymarketClobClient(response_observer=db.response_observer(conn, run_id, endpoint_key_override=task.endpoint_key)) as client:
                client.get_public(path, params=params)
                responses = 1
        db.log_run_finish(conn, run_id, rows_written=responses)
        return TaskExecution(responses, True, {})
    except Exception as exc:  # noqa: BLE001
        db.log_run_finish(conn, run_id, rows_written=responses, error=str(exc))
        raise


def _disable_oversized_legacy_batches(conn) -> None:
    """Keep pre-policy CLOB batches from repeatedly exceeding URI limits."""
    keys = [_clob_key(path) for path in CLOB_BATCH_READS]
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE operations.capture_tasks
            SET status = 'disabled', lease_owner = NULL, lease_expires_at = NULL,
                last_error = COALESCE(last_error, 'Disabled legacy CLOB batch above URI-safe token limit.')
            WHERE endpoint_key = ANY(%s)
              AND status <> 'leased'
              AND (length(request_parameters->>'token_ids')
                   - length(replace(request_parameters->>'token_ids', ',', '')) + 1) > %s
            """,
            (keys, MAX_CLOB_BATCH_TOKENS),
        )


def run_public_worker(conn, *, worker_id: str, max_tasks: int = 25, cadence: timedelta = timedelta(minutes=15)) -> int:
    db.recover_stale_runs(conn)
    _disable_oversized_legacy_batches(conn)
    seed_public_tasks(conn)
    seed_fanout_tasks(conn)
    db.prioritize_unobserved_endpoint_tasks(conn, endpoint_prefix="polymarket.")
    completed = 0
    for _ in range(max_tasks):
        task = db.claim_capture_task(
            conn, worker_id=worker_id, execution_scope="public", endpoint_prefix="polymarket."
        )
        if task is None:
            break
        try:
            execution = execute_task(conn, task)
        except Exception as exc:  # noqa: BLE001
            status_code = getattr(getattr(exc, "response", None), "status_code", None)
            if task.endpoint_key in {_clob_key(path) for path in CLOB_BATCH_READS} and status_code == 400:
                db.disable_other_endpoint_tasks(
                    conn, endpoint_key=task.endpoint_key, keep_task_id=task.task_id,
                    reason=(
                        "Paused sibling CLOB batch tasks after Polymarket returned 400 Invalid payload "
                        "for the documented GET query; the retained task is the periodic contract probe."
                    ),
                )
            backoff = min(3600, 60 * (2 ** min(task.task_id, 6)))
            db.finish_capture_task(conn, task_id=task.task_id, worker_id=worker_id, success=False, next_attempt_at=datetime.now(timezone.utc) + timedelta(seconds=backoff), error=str(exc))
            logger.exception("Polymarket queued task failed: %s", task.endpoint_key)
        else:
            db.finish_capture_task(conn, task_id=task.task_id, worker_id=worker_id, success=True, next_attempt_at=datetime.now(timezone.utc) + (cadence if execution.complete else timedelta()), checkpoint=execution.checkpoint, terminal=execution.complete)
            completed += 1
    return completed
