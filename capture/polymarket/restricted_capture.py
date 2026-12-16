"""Bounded capture of Polymarket social and identity-related documented GETs."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from .. import db
from ..config import settings
from .client import PolymarketClient

logger = logging.getLogger(__name__)

COMMENTS = "/comments"
COMMENT_BY_ID = "/comments/{id}"
COMMENTS_BY_ADDRESS = "/comments/user_address/{user_address}"
PUBLIC_PROFILE = "/public-profile"
PUBLIC_SEARCH = "/public-search"


def _key(path: str) -> str:
    return f"polymarket.gamma:GET:{path}"


def _eligible(conn) -> set[str]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT endpoint FROM operations.endpoint_registry WHERE capture_decision = 'captured' AND execution_scope = 'restricted'"
        )
        return {row[0] for row in cur.fetchall()}


def _values(payload: Any, fields: tuple[str, ...]) -> set[str]:
    found: set[str] = set()
    if isinstance(payload, dict):
        for field in fields:
            value = payload.get(field)
            if isinstance(value, (str, int)) and str(value):
                found.add(str(value))
        for value in payload.values():
            found.update(_values(value, fields))
    elif isinstance(payload, list):
        for value in payload:
            found.update(_values(value, fields))
    return found


def _search_terms(payload: Any) -> set[str]:
    """Extract bounded discovery terms from public taxonomy, never profiles."""
    tags = payload.get("tags") if isinstance(payload, dict) else payload if isinstance(payload, list) else []
    if not isinstance(tags, list):
        return set()
    terms: set[str] = set()
    for tag in tags:
        if isinstance(tag, dict):
            for field in ("label", "slug"):
                value = tag.get(field)
                if isinstance(value, str) and value.strip():
                    terms.add(value)
    return terms


def seed_restricted_tasks(conn) -> int:
    """Seed social roots and derive identities only from already captured data."""
    eligible = _eligible(conn)
    seeded = 0
    if _key(COMMENTS) in eligible:
        db.enqueue_capture_task(conn, endpoint_key=_key(COMMENTS), request_parameters={"get_positions": True}, priority=35)
        seeded += 1
    with conn.cursor() as cur:
        cur.execute(
            "SELECT payload_json FROM restricted_raw.endpoint_responses WHERE endpoint_key = %s AND http_status BETWEEN 200 AND 299 ORDER BY _id DESC LIMIT 200",
            (_key(COMMENTS),),
        )
        comment_payloads = [row[0] for row in cur.fetchall()]
    for payload in comment_payloads:
        if _key(COMMENT_BY_ID) in eligible:
            for comment_id in _values(payload, ("id",)):
                db.enqueue_capture_task(conn, endpoint_key=_key(COMMENT_BY_ID), resource_key=comment_id, priority=60)
                seeded += 1
        for address in _values(payload, ("userAddress", "replyAddress", "proxyWallet", "baseAddress")):
            if _key(COMMENTS_BY_ADDRESS) in eligible:
                db.enqueue_capture_task(conn, endpoint_key=_key(COMMENTS_BY_ADDRESS), resource_key=address, priority=70)
                seeded += 1
            if _key(PUBLIC_PROFILE) in eligible:
                db.enqueue_capture_task(conn, endpoint_key=_key(PUBLIC_PROFILE), resource_key=address, priority=70)
                seeded += 1
    if _key(PUBLIC_SEARCH) in eligible:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT payload_json FROM raw.endpoint_responses WHERE endpoint_key = %s AND http_status BETWEEN 200 AND 299 ORDER BY _id DESC LIMIT 50",
                (_key("/tags"),),
            )
            tag_payloads = [row[0] for row in cur.fetchall()]
        terms = sorted({term for payload in tag_payloads for term in _search_terms(payload) if term.strip()})[:500]
        for term in terms:
            db.enqueue_capture_task(
                conn, endpoint_key=_key(PUBLIC_SEARCH), resource_key=term,
                request_parameters={"q": term, "search_profiles": True, "limit_per_type": 100, "page": 1}, priority=90,
            )
            seeded += 1
    return seeded


def _execute_offset_pages(client: PolymarketClient, path: str, params: dict[str, Any], checkpoint: dict[str, Any], max_pages: int) -> tuple[int, bool, dict[str, Any]]:
    offset = int(checkpoint.get("offset", 0))
    responses = 0
    for _ in range(max_pages):
        page = client.get_public(path, params={**params, "limit": 100, "offset": offset})
        responses += 1
        batch = page if isinstance(page, list) else page.get("data", []) if isinstance(page, dict) else []
        if not isinstance(batch, list) or not batch:
            return responses, True, {}
        offset += len(batch)
    return responses, False, {"offset": offset}


def _execute_task(conn, task: db.CaptureTask, *, max_pages: int = 10) -> tuple[int, bool, dict[str, Any]]:
    template = task.endpoint_key.removeprefix("polymarket.gamma:GET:")
    if template not in {COMMENTS, COMMENT_BY_ID, COMMENTS_BY_ADDRESS, PUBLIC_PROFILE, PUBLIC_SEARCH}:
        raise ValueError(f"restricted Polymarket endpoint has no approved strategy: {template}")
    if template in {COMMENT_BY_ID, COMMENTS_BY_ADDRESS} and not task.resource_key:
        raise ValueError(f"restricted Polymarket endpoint requires an identifier: {template}")
    run_id = db.log_run_start(conn, source="polymarket", resource=f"restricted:{template}")
    try:
        with PolymarketClient(response_observer=db.response_observer(conn, run_id, storage_schema="restricted_raw")) as client:
            if template == COMMENTS:
                responses, complete, checkpoint = _execute_offset_pages(client, template, task.request_parameters, task.checkpoint, max_pages)
            elif template == COMMENTS_BY_ADDRESS:
                path = template.replace("{user_address}", task.resource_key)
                responses, complete, checkpoint = _execute_offset_pages(client, path, task.request_parameters, task.checkpoint, max_pages)
            else:
                path = template.replace("{id}", task.resource_key) if template == COMMENT_BY_ID else template
                params = {**task.request_parameters, **({"address": task.resource_key} if template == PUBLIC_PROFILE else {})}
                client.get_public(path, params=params)
                responses, complete, checkpoint = 1, True, {}
        db.log_run_finish(conn, run_id, rows_written=responses)
        return responses, complete, checkpoint
    except Exception as exc:  # noqa: BLE001
        db.log_run_finish(conn, run_id, rows_written=0, error=str(exc))
        raise


def run_restricted_worker(conn, *, worker_id: str, max_tasks: int = 25, cadence: timedelta = timedelta(minutes=15)) -> int:
    """Collect social reads when the global restricted-data feature is enabled."""
    if not settings.restricted_capture_enabled:
        logger.info("Polymarket restricted capture disabled by RESTRICTED_CAPTURE_ENABLED")
        return 0
    db.recover_stale_runs(conn)
    seed_restricted_tasks(conn)
    completed = 0
    for _ in range(max_tasks):
        task = db.claim_capture_task(
            conn, worker_id=worker_id, execution_scope="restricted", endpoint_prefix="polymarket.gamma:"
        )
        if task is None:
            break
        if not task.endpoint_key.startswith("polymarket.gamma:GET:"):
            db.finish_capture_task(conn, task_id=task.task_id, worker_id=worker_id, success=False,
                                   next_attempt_at=datetime.now(timezone.utc) + timedelta(hours=1),
                                   error="restricted Polymarket worker refuses non-Gamma GET task")
            continue
        try:
            _responses, complete, checkpoint = _execute_task(conn, task)
        except Exception as exc:  # noqa: BLE001
            db.finish_capture_task(conn, task_id=task.task_id, worker_id=worker_id, success=False,
                                   next_attempt_at=datetime.now(timezone.utc) + timedelta(minutes=5), error=str(exc))
            logger.exception("restricted Polymarket task failed: %s", task.endpoint_key)
        else:
            db.finish_capture_task(conn, task_id=task.task_id, worker_id=worker_id, success=True,
                                   next_attempt_at=datetime.now(timezone.utc) + (cadence if complete else timedelta()),
                                   checkpoint=checkpoint, terminal=complete)
            completed += 1
    return completed
