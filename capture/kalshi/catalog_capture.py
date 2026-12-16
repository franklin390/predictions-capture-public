"""Capture public Kalshi catalog operations that do not need child IDs yet."""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timedelta, timezone
from dataclasses import dataclass
from typing import Any

from .. import db
from .client import KalshiClient

logger = logging.getLogger(__name__)

# These paths are public, read-only, and have no required path parameter.
# The registry synchronizer is the authority that verifies this classification.
SINGLETON_OPERATIONS = (
    "/account/endpoint_costs",
    "/exchange/schedule",
    "/exchange/status",
    "/exchange/user_data_timestamp",
    "/historical/cutoff",
    "/search/filters_by_sport",
    "/search/tags_by_categories",
)

# Default parameters provide a complete cursor walk while avoiding endpoints
# that require a parent identifier or a mandatory time window.
PAGINATED_OPERATIONS: tuple[tuple[str, dict[str, Any]], ...] = (
    # Both optional fields are documented.  They provide the source-local
    # relationship needed for safe event, market and milestone fan-out.
    ("/events", {"with_nested_markets": True, "with_milestones": True}),
    ("/events/fee_changes", {}),
    ("/events/multivariate", {}),
    ("/historical/markets", {}),
    ("/historical/trades", {}),
    ("/incentive_programs", {}),
    ("/markets", {}),
    ("/markets/trades", {}),
    ("/milestones", {"limit": 500}),
    ("/multivariate_event_collections", {}),
    ("/series", {"include_volume": True}),
    ("/series/fee_changes", {}),
    ("/structured_targets", {"page_size": 2000}),
)

# Versioned public-input policy.  The version is documented in ADR-008 and
# represented in the execution ledger; only the parameters below are sent to
# Kalshi.  A seven-day hourly window bounds each candle response while keeping
# a useful compliance timeline.
PUBLIC_INPUT_POLICY_VERSION = "public-v2"
FANOUT_POLICY_VERSION = "public-v4"
CANDLE_WINDOW = timedelta(days=7)
CANDLE_PERIOD_MINUTES = 60
MAX_MARKETS_PER_CANDLE_BATCH = 50
MAX_MILESTONES_PER_LIVE_DATA_BATCH = 100
FANOUT_RESPONSE_LIMIT = 1
_PATH_PARAMETERS = "_path_parameters"
# ``miami`` is the city ID explicitly exemplified by Kalshi's live OpenAPI
# contract. It is a documented seed, not a value inferred from an event title
# or ticker. A bounded trailing window makes its capture reproducible.
WEATHER_CITY_IDS = ("miami",)
WEATHER_LAST_SECONDS = 86_400


def _endpoint_key(path: str) -> str:
    return f"kalshi:GET:{path}"


@dataclass(frozen=True)
class TaskExecution:
    responses: int
    complete: bool
    checkpoint: dict[str, Any]


# Child operation -> (parent response operation, identifier field candidates).
# The extractor deliberately reads the preserved JSON rather than a projection:
# a source field rename leaves the parent response intact and makes the task
# count visibly drop, instead of silently manufacturing an incorrect ID.
FANOUT_OPERATIONS: dict[str, tuple[str, tuple[str, ...]]] = {
    "/events/{event_ticker}": ("/events", ("event_ticker",)),
    "/events/{event_ticker}/metadata": ("/events", ("event_ticker",)),
    "/markets/{ticker}": ("/markets", ("ticker",)),
    "/historical/markets/{ticker}": ("/historical/markets", ("ticker",)),
    "/historical/markets/{ticker}/candlesticks": ("/historical/markets", ("ticker",)),
    "/milestones/{milestone_id}": ("/milestones", ("milestone_id", "id")),
    "/live_data/milestone/{milestone_id}": ("/milestones", ("milestone_id", "id")),
    "/live_data/milestone/{milestone_id}/game_stats": ("/milestones", ("milestone_id", "id")),
    "/multivariate_event_collections/{collection_ticker}": (
        "/multivariate_event_collections", ("collection_ticker",),
    ),
    "/series/{series_ticker}": ("/series", ("ticker", "series_ticker")),
    "/structured_targets/{structured_target_id}": ("/structured_targets", ("structured_target_id", "id")),
}

# Derived query-only public calls.  Their required values are sourced from a
# raw parent response and a bounded, versioned policy — never a guessed value.
FANOUT_QUERY_OPERATIONS = {"/live_data/batch", "/markets/candlesticks"}
SPECIAL_PATH_FANOUT_OPERATIONS = {
    "/live_data/events/{event_ticker}",
    "/live_data/{type}/milestone/{milestone_id}",
    "/live_data/weather/{city}",
    "/series/{series_ticker}/events/{ticker}/candlesticks",
    "/series/{series_ticker}/markets/{ticker}/candlesticks",
}


def _request_parameters(parameters: dict[str, Any]) -> dict[str, Any]:
    """Strip task-local metadata before sending documented query parameters."""
    return {key: value for key, value in parameters.items() if not key.startswith("_")}


def _compact_batch_key(path: str, identifiers: list[str]) -> str:
    material = f"{path}:{','.join(identifiers)}".encode("utf-8")
    return f"batch:{hashlib.sha256(material).hexdigest()}"


def _candle_parameters(now: datetime | None = None) -> dict[str, int]:
    end = int((now or datetime.now(timezone.utc)).timestamp())
    return {
        "start_ts": end - int(CANDLE_WINDOW.total_seconds()),
        "end_ts": end,
        "period_interval": CANDLE_PERIOD_MINUTES,
    }


def _task_path_parameters(task: db.CaptureTask, template: str) -> dict[str, str]:
    stored = task.request_parameters.get(_PATH_PARAMETERS, {})
    values = {str(key): str(value) for key, value in stored.items()} if isinstance(stored, dict) else {}
    names = [fragment.split("}", 1)[0] for fragment in template.split("{")[1:]]
    if len(names) == 1 and names[0] not in values and task.resource_key:
        values[names[0]] = task.resource_key
    missing = [name for name in names if not values.get(name)]
    if missing:
        raise ValueError(f"missing Kalshi path parameters {missing} for {template}")
    return values


def _render_task_path(task: db.CaptureTask, template: str) -> str:
    path = template
    for name, value in _task_path_parameters(task, template).items():
        path = path.replace("{" + name + "}", value)
    return path


def _enqueue_path_task(
    conn, *, path: str, path_parameters: dict[str, str], priority: int,
    query_parameters: dict[str, Any] | None = None,
) -> None:
    parameters = {**(query_parameters or {}), _PATH_PARAMETERS: path_parameters}
    db.enqueue_capture_task(
        conn,
        endpoint_key=_endpoint_key(path),
        resource_key=json.dumps(path_parameters, sort_keys=True, separators=(",", ":")),
        request_parameters=parameters,
        priority=priority,
    )


def seed_top_level_public_tasks(conn) -> int:
    """Queue only documented public top-level reads allowed by the registry."""
    configured = {path: {} for path in SINGLETON_OPERATIONS}
    configured.update({path: parameters for path, parameters in PAGINATED_OPERATIONS})
    with conn.cursor() as cur:
        cur.execute("SELECT endpoint FROM operations.endpoint_registry WHERE capture_decision = 'captured'")
        eligible = {row[0] for row in cur.fetchall()}
    seeded = 0
    for path, parameters in configured.items():
        endpoint_key = _endpoint_key(path)
        if endpoint_key not in eligible:
            continue
        db.enqueue_capture_task(
            conn, endpoint_key=endpoint_key, request_parameters=parameters,
            priority=10 if path in SINGLETON_OPERATIONS else 50,
        )
        seeded += 1
    weather = "/live_data/weather/{city}"
    if _endpoint_key(weather) in eligible:
        for city in WEATHER_CITY_IDS:
            _enqueue_path_task(
                conn, path=weather, path_parameters={"city": city},
                query_parameters={"last_sec": WEATHER_LAST_SECONDS, "detailed": False}, priority=45,
            )
            seeded += 1
    return seeded


def _catalogue_records(payload: Any) -> list[dict[str, Any]]:
    """Return just the immediate entities in a Kalshi catalogue response.

    Nested arrays frequently contain related markets, parties or statistics.
    Treating every nested object as a sibling catalogue item can send a valid
    identifier to the wrong path template. The response itself remains raw;
    only fan-out eligibility is deliberately kept to the immediate list.
    """
    if isinstance(payload, list):
        return [record for record in payload if isinstance(record, dict)]
    if isinstance(payload, dict):
        records: list[dict[str, Any]] = []
        for value in payload.values():
            if isinstance(value, list):
                records.extend(record for record in value if isinstance(record, dict))
        return records
    return []


def _resource_ids(payload: Any, candidates: tuple[str, ...]) -> set[str]:
    """Extract source-local child identifiers without crossing entity edges."""
    return {
        record[field]
        for record in _catalogue_records(payload)
        for field in candidates
        if isinstance(record.get(field), str) and record[field]
    }


def _event_series_pairs(payload: Any) -> tuple[set[tuple[str, str]], set[tuple[str, str]]]:
    """Discover the documented event/series and nested market/series edges."""
    events: set[tuple[str, str]] = set()
    markets: set[tuple[str, str]] = set()
    for record in _catalogue_records(payload):
        series = record.get("series_ticker")
        event = record.get("event_ticker")
        if not isinstance(series, str) or not series or not isinstance(event, str) or not event:
            continue
        events.add((series, event))
        nested_markets = record.get("markets")
        if isinstance(nested_markets, list):
            for market in nested_markets:
                ticker = market.get("ticker") if isinstance(market, dict) else None
                if isinstance(ticker, str) and ticker:
                    markets.add((series, ticker))
    return events, markets


def _milestone_type_pairs(payload: Any) -> set[tuple[str, str]]:
    pairs: set[tuple[str, str]] = set()
    for record in _catalogue_records(payload):
        milestone_id = record.get("milestone_id", record.get("id"))
        kind = record.get("type")
        if isinstance(milestone_id, (str, int)) and str(milestone_id) and isinstance(kind, str) and kind:
            pairs.add((str(milestone_id), kind))
    return pairs


def _milestone_event_tickers(payload: Any) -> set[str]:
    """Return event links explicitly published by the milestone catalogue."""
    tickers: set[str] = set()
    for record in _catalogue_records(payload):
        linked = record.get("related_event_tickers")
        if isinstance(linked, list):
            tickers.update(ticker for ticker in linked if isinstance(ticker, str) and ticker)
        primary = record.get("primary_event_tickers")
        if isinstance(primary, list):
            tickers.update(ticker for ticker in primary if isinstance(ticker, str) and ticker)
    return tickers


def _eligible_endpoint_keys(conn) -> set[str]:
    with conn.cursor() as cur:
        cur.execute("SELECT endpoint FROM operations.endpoint_registry WHERE capture_decision = 'captured'")
        return {row[0] for row in cur.fetchall()}


def seed_fanout_tasks(conn) -> int:
    """Derive documented public child calls from preserved parent responses."""
    eligible = _eligible_endpoint_keys(conn)
    seeded = 0
    parents = {parent for parent, _fields in FANOUT_OPERATIONS.values()}
    parents.update({"/events", "/markets", "/milestones", "/historical/markets"})
    for parent_path in parents:
        parent_key = _endpoint_key(parent_path)
        checkpoint_key = f"{parent_key}:fanout:{FANOUT_POLICY_VERSION}"
        for response_id, payload in db.unprocessed_fanout_responses(
            conn, parent_endpoint_key=parent_key, checkpoint_key=checkpoint_key,
            limit=FANOUT_RESPONSE_LIMIT, latest_first=True,
        ):
            for child_path, (configured_parent, candidates) in FANOUT_OPERATIONS.items():
                if configured_parent != parent_path or _endpoint_key(child_path) not in eligible:
                    continue
                parameter_name = child_path.split("{", 1)[1].split("}", 1)[0]
                for identifier in _resource_ids(payload, candidates):
                    _enqueue_path_task(
                        conn, path=child_path, path_parameters={parameter_name: identifier}, priority=60,
                    )
                    seeded += 1

            if parent_path == "/events":
                live_event = "/live_data/events/{event_ticker}"
                if _endpoint_key(live_event) in eligible:
                    for record in _catalogue_records(payload):
                        event_ticker = record.get("event_ticker")
                        milestones = record.get("milestones")
                        if isinstance(event_ticker, str) and event_ticker and isinstance(milestones, list) and milestones:
                            _enqueue_path_task(
                                conn, path=live_event,
                                path_parameters={"event_ticker": event_ticker}, priority=75,
                            )
                            seeded += 1
                event_pairs, market_pairs = _event_series_pairs(payload)
                event_candles = "/series/{series_ticker}/events/{ticker}/candlesticks"
                if _endpoint_key(event_candles) in eligible:
                    for series, event in event_pairs:
                        _enqueue_path_task(
                            conn, path=event_candles,
                            path_parameters={"series_ticker": series, "ticker": event},
                            query_parameters=_candle_parameters(), priority=70,
                        )
                        seeded += 1
                market_candles = "/series/{series_ticker}/markets/{ticker}/candlesticks"
                if _endpoint_key(market_candles) in eligible:
                    for series, market in market_pairs:
                        _enqueue_path_task(
                            conn, path=market_candles,
                            path_parameters={"series_ticker": series, "ticker": market},
                            query_parameters=_candle_parameters(), priority=70,
                        )
                        seeded += 1
                # City values are accepted only if a public response supplies a
                # dedicated city field.  Titles and taxonomy labels are never
                # parsed into a city query.
                weather = "/live_data/weather/{city}"
                if _endpoint_key(weather) in eligible:
                    for city in _resource_ids(payload, ("weather_city", "city")):
                        _enqueue_path_task(conn, path=weather, path_parameters={"city": city}, priority=75)
                        seeded += 1

            if parent_path == "/historical/markets":
                candles = "/historical/markets/{ticker}/candlesticks"
                if _endpoint_key(candles) in eligible:
                    for ticker in _resource_ids(payload, ("ticker",)):
                        _enqueue_path_task(
                            conn, path=candles, path_parameters={"ticker": ticker},
                            query_parameters=_candle_parameters(), priority=70,
                        )
                        seeded += 1

            if parent_path == "/markets" and _endpoint_key("/markets/candlesticks") in eligible:
                tickers = sorted(_resource_ids(payload, ("ticker",)))
                for offset in range(0, len(tickers), MAX_MARKETS_PER_CANDLE_BATCH):
                    batch = tickers[offset:offset + MAX_MARKETS_PER_CANDLE_BATCH]
                    if batch:
                        db.enqueue_capture_task(
                            conn, endpoint_key=_endpoint_key("/markets/candlesticks"),
                            resource_key=_compact_batch_key("/markets/candlesticks", batch),
                            request_parameters={"market_tickers": ",".join(batch), **_candle_parameters()}, priority=70,
                        )
                        seeded += 1

            if parent_path == "/milestones":
                milestone_ids = sorted(_resource_ids(payload, ("milestone_id", "id")))
                if _endpoint_key("/live_data/batch") in eligible:
                    for offset in range(0, len(milestone_ids), MAX_MILESTONES_PER_LIVE_DATA_BATCH):
                        batch = milestone_ids[offset:offset + MAX_MILESTONES_PER_LIVE_DATA_BATCH]
                        if batch:
                            db.enqueue_capture_task(
                                conn, endpoint_key=_endpoint_key("/live_data/batch"),
                                resource_key=_compact_batch_key("/live_data/batch", batch),
                                request_parameters={"milestone_ids": batch, "include_player_stats": False}, priority=70,
                            )
                            seeded += 1
                legacy = "/live_data/{type}/milestone/{milestone_id}"
                if _endpoint_key(legacy) in eligible:
                    for milestone_id, kind in _milestone_type_pairs(payload):
                        _enqueue_path_task(
                            conn, path=legacy,
                            path_parameters={"type": kind, "milestone_id": milestone_id}, priority=75,
                        )
                        seeded += 1
                event_live = "/live_data/events/{event_ticker}"
                if _endpoint_key(event_live) in eligible:
                    for event_ticker in _milestone_event_tickers(payload):
                        _enqueue_path_task(
                            conn, path=event_live,
                            path_parameters={"event_ticker": event_ticker}, priority=75,
                        )
                        seeded += 1
            db.advance_fanout_checkpoint(
                conn, parent_endpoint_key=parent_key, response_id=response_id,
                checkpoint_key=checkpoint_key,
            )
    return seeded


def execute_top_level_task(
    conn, task: db.CaptureTask, *, capture_run_id: int | None = None, max_pages: int = 10
) -> TaskExecution:
    """Execute one queued operation and preserve every raw response page."""
    prefix = "kalshi:GET:"
    if not task.endpoint_key.startswith(prefix):
        raise ValueError(f"not a Kalshi GET task: {task.endpoint_key}")
    path = task.endpoint_key.removeprefix(prefix)
    configured_pages = dict(PAGINATED_OPERATIONS)
    if path not in SINGLETON_OPERATIONS and path not in configured_pages:
        raise ValueError(f"unsupported top-level task path: {path}")
    run_id = db.log_run_start(conn, source="kalshi", resource=f"queue:{path}", capture_run_id=capture_run_id)
    responses = 0
    try:
        with KalshiClient(response_observer=db.response_observer(conn, run_id, endpoint_key_override=task.endpoint_key)) as client:
            if path in configured_pages:
                parameters = {**_request_parameters(task.request_parameters), **task.checkpoint}
                for page in client.iter_public_pages(path, params=parameters):
                    responses += 1
                    cursor = page.get("cursor") or None
                    if not cursor:
                        db.log_run_finish(conn, run_id, rows_written=responses)
                        return TaskExecution(responses=responses, complete=True, checkpoint={})
                    if responses >= max_pages:
                        db.log_run_finish(conn, run_id, rows_written=responses)
                        return TaskExecution(responses=responses, complete=False, checkpoint={"cursor": cursor})
            else:
                client.get_public(path, params=_request_parameters(task.request_parameters))
                responses = 1
        db.log_run_finish(conn, run_id, rows_written=responses)
        return TaskExecution(responses=responses, complete=True, checkpoint={})
    except Exception as exc:  # noqa: BLE001
        db.log_run_finish(conn, run_id, rows_written=responses, error=str(exc))
        raise


def execute_fanout_task(conn, task: db.CaptureTask, *, capture_run_id: int | None = None) -> TaskExecution:
    """Execute a single identifier-derived public read and preserve its response."""
    prefix = "kalshi:GET:"
    if not task.endpoint_key.startswith(prefix):
        raise ValueError(f"invalid Kalshi fan-out task: {task.endpoint_key}")
    template = task.endpoint_key.removeprefix(prefix)
    if template not in FANOUT_OPERATIONS and template not in FANOUT_QUERY_OPERATIONS and template not in SPECIAL_PATH_FANOUT_OPERATIONS:
        raise ValueError(f"unsupported Kalshi fan-out template: {template}")
    path = _render_task_path(task, template)
    run_id = db.log_run_start(conn, source="kalshi", resource=f"queue:{template}", capture_run_id=capture_run_id)
    try:
        with KalshiClient(response_observer=db.response_observer(conn, run_id, endpoint_key_override=task.endpoint_key)) as client:
            client.get_public(path, params=_request_parameters(task.request_parameters))
        db.log_run_finish(conn, run_id, rows_written=1)
        return TaskExecution(responses=1, complete=True, checkpoint={})
    except Exception as exc:  # noqa: BLE001
        db.log_run_finish(conn, run_id, rows_written=0, error=str(exc))
        raise


def run_top_level_worker(
    conn, *, worker_id: str, max_tasks: int = 25, cadence: timedelta = timedelta(minutes=15)
) -> int:
    """Lease a bounded batch and reschedule successful tasks at their cadence."""
    db.recover_stale_runs(conn)
    seed_top_level_public_tasks(conn)
    seed_fanout_tasks(conn)
    db.prioritize_unobserved_endpoint_tasks(conn, endpoint_prefix="kalshi:")
    completed = 0
    for _ in range(max_tasks):
        task = db.claim_capture_task(
            conn, worker_id=worker_id, execution_scope="public", endpoint_prefix="kalshi:"
        )
        if task is None:
            break
        try:
            execution = (
                execute_top_level_task(conn, task)
                if task.endpoint_key.removeprefix("kalshi:GET:") not in FANOUT_OPERATIONS
                and task.endpoint_key.removeprefix("kalshi:GET:") not in FANOUT_QUERY_OPERATIONS
                and task.endpoint_key.removeprefix("kalshi:GET:") not in SPECIAL_PATH_FANOUT_OPERATIONS
                else execute_fanout_task(conn, task)
            )
        except Exception as exc:  # noqa: BLE001
            status_code = getattr(getattr(exc, "response", None), "status_code", None)
            if (
                task.endpoint_key == _endpoint_key("/live_data/events/{event_ticker}")
                and status_code == 404
            ):
                db.disable_other_endpoint_tasks(
                    conn, endpoint_key=task.endpoint_key, keep_task_id=task.task_id,
                    reason=(
                        "Paused sibling live-event tasks after Kalshi returned 404 for a "
                        "source-derived event; the retained task is the periodic availability probe."
                    ),
                )
            backoff = min(3600, 60 * (2 ** min(task.task_id, 6)))
            db.finish_capture_task(
                conn, task_id=task.task_id, worker_id=worker_id, success=False,
                next_attempt_at=datetime.now(timezone.utc) + timedelta(seconds=backoff), error=str(exc),
            )
            logger.exception("kalshi queued task failed: %s", task.endpoint_key)
        else:
            db.finish_capture_task(
                conn, task_id=task.task_id, worker_id=worker_id, success=True,
                next_attempt_at=datetime.now(timezone.utc) + (cadence if execution.complete else timedelta()),
                checkpoint=execution.checkpoint, terminal=execution.complete,
            )
            completed += 1
    return completed


def _capture_singleton(conn, path: str, capture_run_id: int | None) -> int:
    run_id = db.log_run_start(conn, source="kalshi", resource=f"catalog:{path}", capture_run_id=capture_run_id)
    try:
        with KalshiClient(response_observer=db.response_observer(conn, run_id)) as client:
            client.get_public(path)
        db.log_run_finish(conn, run_id, rows_written=1)
        return 1
    except Exception as exc:  # noqa: BLE001
        db.log_run_finish(conn, run_id, error=str(exc))
        raise


def _capture_pages(conn, path: str, params: dict[str, Any], capture_run_id: int | None) -> int:
    run_id = db.log_run_start(conn, source="kalshi", resource=f"catalog:{path}", capture_run_id=capture_run_id)
    pages = 0
    try:
        with KalshiClient(response_observer=db.response_observer(conn, run_id)) as client:
            for _page in client.iter_public_pages(path, params=params):
                pages += 1
        db.log_run_finish(conn, run_id, rows_written=pages)
        return pages
    except Exception as exc:  # noqa: BLE001
        db.log_run_finish(conn, run_id, rows_written=pages, error=str(exc))
        raise


def capture_top_level_public_operations(conn, capture_run_id: int | None = None) -> int:
    """Compatibility entrypoint for a bounded, checkpointed catalog batch.

    Kept for callers of the original function name, but intentionally no
    longer walks all cursors in one process. ``capture_run_id`` is accepted
    for API compatibility; queue task runs are independently auditable.
    """
    return run_top_level_worker(conn, worker_id="run_capture", max_tasks=10)
