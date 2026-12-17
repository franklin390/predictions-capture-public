"""Versioned endpoint inventory and contract-diff primitives."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Iterable
from urllib.parse import urlparse


READ_METHODS = {"get", "head"}


@dataclass(frozen=True)
class EndpointContract:
    endpoint_key: str
    host: str
    method: str
    path_template: str
    authentication: str
    mutability: str
    parameter_contract: dict[str, Any]
    response_media_types: list[str]
    documentation_url: str
    document: dict[str, Any]
    source_kind: str = "openapi"


@dataclass(frozen=True)
class EndpointExecutionStrategy:
    """The local, auditable preconditions for one documented operation.

    A contract says what a provider documents.  A strategy says whether this
    application can make a *complete and safe* request now, and never
    conflates the two.  The record intentionally names missing inputs instead
    of synthesising placeholder identifiers or silently skipping a route.
    """

    strategy_kind: str
    readiness: str
    storage_schema: str
    required_inputs: list[str]
    parent_endpoint_keys: list[str]
    rationale: str


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def _resolve_local_ref(value: Any, root: dict[str, Any]) -> Any:
    """Resolve local OpenAPI references while retaining sibling overrides."""
    if not isinstance(value, dict) or "$ref" not in value:
        return value
    reference = value["$ref"]
    if not isinstance(reference, str) or not reference.startswith("#/"):
        return value
    target: Any = root
    for segment in reference.removeprefix("#/").split("/"):
        if not isinstance(target, dict):
            return value
        target = target.get(segment.replace("~1", "/").replace("~0", "~"))
    if not isinstance(target, dict):
        return value
    resolved = dict(target)
    resolved.update({key: item for key, item in value.items() if key != "$ref"})
    return resolved


def _resolved_parameters(parameters: Iterable[Any], root: dict[str, Any]) -> list[dict[str, Any]]:
    """Keep an inspectable parameter declaration for contract diffs."""
    resolved: list[dict[str, Any]] = []
    for parameter in parameters:
        item = _resolve_local_ref(parameter, root)
        if isinstance(item, dict):
            resolved.append(item)
    return resolved


def kalshi_openapi_contracts(
    spec: dict[str, Any], spec_url: str, *, endpoint_namespace: str = "kalshi"
) -> list[EndpointContract]:
    """Extract all operations from a Kalshi OpenAPI document without executing them."""
    host = "docs.kalshi.com"
    server_urls = [server.get("url", "") for server in spec.get("servers", [])]
    if server_urls:
        host = server_urls[0].split("//")[-1].split("/")[0] or host
    contracts: list[EndpointContract] = []
    for path, path_item in sorted((spec.get("paths") or {}).items()):
        if not isinstance(path_item, dict):
            continue
        inherited_parameters = path_item.get("parameters", [])
        for method, operation in sorted(path_item.items()):
            if method.lower() not in {"get", "head", "post", "put", "patch", "delete"} or not isinstance(operation, dict):
                continue
            security = operation.get("security", spec.get("security", []))
            authentication = "none" if security == [] else "required" if security else "unknown"
            mutability = "read_only" if method.lower() in READ_METHODS else "mutating"
            parameters = _resolved_parameters(
                [*inherited_parameters, *(operation.get("parameters") or [])], spec
            )
            response_media_types = sorted({
                media_type
                for response in (operation.get("responses") or {}).values()
                for response in [_resolve_local_ref(response, spec)]
                if isinstance(response, dict)
                for media_type in ((response.get("content") or {}).keys())
            })
            normalized = {
                "operation_id": operation.get("operationId"), "summary": operation.get("summary"),
                "parameters": parameters, "responses": operation.get("responses", {}),
                "security": security, "tags": operation.get("tags", []),
            }
            contracts.append(EndpointContract(
                endpoint_key=f"{endpoint_namespace}:{method.upper()}:{path}", host=host, method=method.upper(),
                path_template=path, authentication=authentication, mutability=mutability,
                parameter_contract={"parameters": parameters}, response_media_types=response_media_types,
                documentation_url=spec_url, document=normalized,
            ))
    return contracts


def classify_change(previous: dict[str, Any] | None, current: dict[str, Any]) -> tuple[str, str, str]:
    """Conservative semantic classification for normalized endpoint documents."""
    if previous is None:
        return "added", "info", "Endpoint first observed in this contract baseline."
    if previous == current:
        return "compatible", "info", "No normalized contract change."
    if "documents" in previous and "documents" in current:
        removed = set(previous["documents"]) - set(current["documents"])
        added = set(current["documents"]) - set(previous["documents"])
        if removed:
            return "removed", "critical", f"Documentation index removed {len(removed)} endpoint reference(s)."
        if added:
            return "additive", "info", f"Documentation index added {len(added)} endpoint reference(s)."
    old_parameters = {(p.get("name"), p.get("in"), p.get("required", False)) for p in previous.get("parameters", [])}
    new_parameters = {(p.get("name"), p.get("in"), p.get("required", False)) for p in current.get("parameters", [])}
    if any(required and (name, location, required) not in new_parameters for name, location, required in old_parameters):
        return "breaking", "critical", "A previously required request parameter was removed or changed."
    if any(required and (name, location, required) not in old_parameters for name, location, required in new_parameters):
        return "breaking", "critical", "A new required request parameter was added."
    return "suspected", "warning", "Normalized endpoint contract changed and requires review."


def polymarket_documentation_index_contract(index_text: str, index_url: str) -> EndpointContract:
    """Normalize the official docs index into one versioned discovery contract."""
    import re

    documents = sorted({
        url for url in re.findall(r"\[[^\]]+\]\((https://docs\.polymarket\.com/[^)]+)\)", index_text)
        if urlparse(url).path.startswith("/api-reference/") and urlparse(url).path.endswith(".md")
    })
    return EndpointContract(
        endpoint_key="polymarket:documentation:index", host="docs.polymarket.com", method="GET",
        path_template="/llms.txt", authentication="none", mutability="read_only",
        parameter_contract={}, response_media_types=["text/plain"], documentation_url=index_url,
        document={"documents": documents}, source_kind="documentation",
    )


_POLYMARKET_PUBLIC_PREFIXES = {
    "gamma-api.polymarket.com": ("/markets", "/events", "/tags", "/series", "/sports", "/teams"),
    "clob.polymarket.com": (
        "/ok", "/book", "/books", "/price", "/prices", "/midpoint", "/midpoints", "/spread", "/spreads",
        "/last-trade-price", "/last-trades-prices", "/prices-history", "/fee-rate", "/tick-size", "/market", "/markets",
    ),
}

_POLYMARKET_IDENTITY_PREFIXES = ("/comments", "/public-profile", "/public-search")


def _polymarket_contract_safety(host: str, method: str, path: str) -> tuple[str, str]:
    """Classify every documented GET conservatively before a probe is available."""
    allowed = _POLYMARKET_PUBLIC_PREFIXES.get(host, ())
    known_public_read = method == "GET" and any(path == prefix or path.startswith(prefix + "/") for prefix in allowed)
    if known_public_read:
        return "none", "read_only"
    # The approved policy inventories every documented GET. An unknown host or
    # authentication contract is intentionally restricted, not discarded.
    return ("unknown", "read_only") if method == "GET" else ("unknown", "unknown")


def endpoint_data_classification(contract: EndpointContract) -> tuple[str, str]:
    """Return (classification, execution_scope) for a registry operation.

    Only the public market-data subset can share the ordinary raw schema. All
    authenticated or incompletely documented reads default to restricted
    storage. This default prevents a newly documented profile/account route
    from being exposed to dashboard or standard BI roles by accident.
    """
    path = contract.path_template
    if contract.host == "gamma-api.polymarket.com" and any(
        path == prefix or path.startswith(prefix + "/") for prefix in _POLYMARKET_IDENTITY_PREFIXES
    ):
        return "restricted_identity", "restricted"
    if contract.authentication != "none":
        if contract.endpoint_key.startswith("kalshi"):
            return "restricted_financial", "restricted"
        return "restricted_unknown", "restricted"
    if contract.host not in _POLYMARKET_PUBLIC_PREFIXES and not contract.endpoint_key.startswith("kalshi"):
        return "restricted_unknown", "restricted"
    return "public", "public"


def _required_parameters(contract: EndpointContract, location: str) -> list[str]:
    parameters = contract.parameter_contract.get("parameters", [])
    if not isinstance(parameters, list):
        return []
    return sorted({
        str(parameter["name"])
        for parameter in parameters
        if isinstance(parameter, dict)
        and parameter.get("in") == location
        and parameter.get("required") is True
        and parameter.get("name")
    })


_POLYMARKET_SOCIAL_FANOUTS = {
    "/comments/{id}": ["polymarket.gamma:GET:/comments"],
    "/comments/user_address/{user_address}": ["polymarket.gamma:GET:/comments"],
    "/public-profile": ["polymarket.gamma:GET:/comments"],
}


# Public paths with required inputs are ready only when a collector has an
# explicit, source-derived strategy for them.  Keeping this allowlist beside
# the contract classifier prevents a future documented input route from being
# silently called merely because it is public.  The concrete policy is
# versioned in ADR-008 and implemented by the Kalshi/Polymarket catalog
# workers; values are never supplied by user input or guessed constants.
_PUBLIC_INPUT_POLICY_VERSION = "public-v1"
_PUBLIC_PARAMETERIZED_ENDPOINTS = {
    "kalshi:GET:/live_data/batch",
    "kalshi:GET:/markets/candlesticks",
    "kalshi:GET:/milestones",
    "kalshi.perps:GET:/margin/funding_rates/estimate",
    "kalshi.perps:GET:/margin/trades",
    "polymarket.clob:GET:/book",
    "polymarket.clob:GET:/last-trade-price",
    "polymarket.clob:GET:/last-trades-prices",
    "polymarket.clob:GET:/midpoint",
    "polymarket.clob:GET:/midpoints",
    "polymarket.clob:GET:/price",
    "polymarket.clob:GET:/prices",
    "polymarket.clob:GET:/prices-history",
    "polymarket.clob:GET:/spread",
}
_PUBLIC_FANOUT_PARENTS = {
    "kalshi:GET:/events/{event_ticker}": ["kalshi:GET:/events"],
    "kalshi:GET:/events/{event_ticker}/metadata": ["kalshi:GET:/events"],
    "kalshi:GET:/historical/markets/{ticker}": ["kalshi:GET:/historical/markets"],
    "kalshi:GET:/historical/markets/{ticker}/candlesticks": ["kalshi:GET:/historical/markets"],
    "kalshi:GET:/live_data/batch": ["kalshi:GET:/milestones"],
    "kalshi:GET:/live_data/events/{event_ticker}": ["kalshi:GET:/events"],
    "kalshi:GET:/live_data/milestone/{milestone_id}": ["kalshi:GET:/milestones"],
    "kalshi:GET:/live_data/milestone/{milestone_id}/game_stats": ["kalshi:GET:/milestones"],
    "kalshi:GET:/live_data/{type}/milestone/{milestone_id}": ["kalshi:GET:/milestones"],
    "kalshi:GET:/live_data/weather/{city}": ["kalshi:GET:/events"],
    "kalshi:GET:/markets/candlesticks": ["kalshi:GET:/markets"],
    "kalshi:GET:/markets/{ticker}": ["kalshi:GET:/markets"],
    "kalshi:GET:/milestones": [],
    "kalshi:GET:/milestones/{milestone_id}": ["kalshi:GET:/milestones"],
    "kalshi:GET:/multivariate_event_collections/{collection_ticker}": ["kalshi:GET:/multivariate_event_collections"],
    "kalshi:GET:/series/{series_ticker}": ["kalshi:GET:/series"],
    "kalshi:GET:/series/{series_ticker}/events/{ticker}/candlesticks": ["kalshi:GET:/events"],
    "kalshi:GET:/series/{series_ticker}/markets/{ticker}/candlesticks": ["kalshi:GET:/events"],
    "kalshi:GET:/structured_targets/{structured_target_id}": ["kalshi:GET:/structured_targets"],
    "kalshi.perps:GET:/margin/funding_rates/estimate": ["kalshi.perps:GET:/margin/markets"],
    "kalshi.perps:GET:/margin/markets/{ticker}": ["kalshi.perps:GET:/margin/markets"],
    "kalshi.perps:GET:/margin/markets/{ticker}/candlesticks": ["kalshi.perps:GET:/margin/markets"],
    "kalshi.perps:GET:/margin/markets/{ticker}/orderbook": ["kalshi.perps:GET:/margin/markets"],
    "kalshi.perps:GET:/margin/trades": ["kalshi.perps:GET:/margin/markets"],
    "polymarket.clob:GET:/book": ["polymarket.gamma:GET:/markets"],
    "polymarket.clob:GET:/fee-rate/{token_id}": ["polymarket.gamma:GET:/markets"],
    "polymarket.clob:GET:/last-trade-price": ["polymarket.gamma:GET:/markets"],
    "polymarket.clob:GET:/last-trades-prices": ["polymarket.gamma:GET:/markets"],
    "polymarket.clob:GET:/midpoint": ["polymarket.gamma:GET:/markets"],
    "polymarket.clob:GET:/midpoints": ["polymarket.gamma:GET:/markets"],
    "polymarket.clob:GET:/price": ["polymarket.gamma:GET:/markets"],
    "polymarket.clob:GET:/prices": ["polymarket.gamma:GET:/markets"],
    "polymarket.clob:GET:/prices-history": ["polymarket.gamma:GET:/markets"],
    "polymarket.clob:GET:/spread": ["polymarket.gamma:GET:/markets"],
    "polymarket.clob:GET:/tick-size/{token_id}": ["polymarket.gamma:GET:/markets"],
    "polymarket.gamma:GET:/events/{id}": ["polymarket.gamma:GET:/events"],
    "polymarket.gamma:GET:/events/{id}/tags": ["polymarket.gamma:GET:/events"],
    "polymarket.gamma:GET:/events/slug/{slug}": ["polymarket.gamma:GET:/events"],
    "polymarket.gamma:GET:/markets/{id}": ["polymarket.gamma:GET:/markets"],
    "polymarket.gamma:GET:/markets/{id}/tags": ["polymarket.gamma:GET:/markets"],
    "polymarket.gamma:GET:/markets/slug/{slug}": ["polymarket.gamma:GET:/markets"],
    "polymarket.gamma:GET:/series/{id}": ["polymarket.gamma:GET:/series"],
    "polymarket.gamma:GET:/tags/{id}": ["polymarket.gamma:GET:/tags"],
    "polymarket.gamma:GET:/tags/{id}/related-tags": ["polymarket.gamma:GET:/tags"],
    "polymarket.gamma:GET:/tags/{id}/related-tags/tags": ["polymarket.gamma:GET:/tags"],
    "polymarket.gamma:GET:/tags/slug/{slug}": ["polymarket.gamma:GET:/tags"],
    "polymarket.gamma:GET:/tags/slug/{slug}/related-tags": ["polymarket.gamma:GET:/tags"],
    "polymarket.gamma:GET:/tags/slug/{slug}/related-tags/tags": ["polymarket.gamma:GET:/tags"],
}


def endpoint_execution_strategy(contract: EndpointContract) -> EndpointExecutionStrategy:
    """Return the execution truth for a contract without issuing a request.

    ``blocked_*`` states are expected operational states, not capture errors.
    They make a missing credential, resource identifier, query seed or adapter
    visible in the database and dashboard before a scheduler touches the API.
    """
    data_classification, execution_scope = endpoint_data_classification(contract)
    storage_schema = "raw" if execution_scope == "public" else "restricted_raw"
    if contract.method != "GET" or contract.mutability != "read_only":
        return EndpointExecutionStrategy(
            "inventory_only", "inventory_only", storage_schema, [], [],
            "Only documented read-only GET operations may be invoked.",
        )

    required_path = _required_parameters(contract, "path")
    required_query = _required_parameters(contract, "query")
    inputs = [f"path:{name}" for name in required_path] + [f"query:{name}" for name in required_query]
    parents: list[str] = []

    if contract.endpoint_key.startswith("kalshi:") and contract.authentication != "none":
        inputs.insert(0, "configuration:kalshi_signing_credentials")
        inputs.insert(0, "configuration:restricted_capture_enabled")
        return EndpointExecutionStrategy(
            "signed_get", "blocked_configuration", "restricted_raw", inputs, parents,
            "Requires the local restricted-capture switch and Kalshi RSA signing credentials; credentials are never stored in PostgreSQL.",
        )

    if contract.host == "gamma-api.polymarket.com" and any(
        contract.path_template == prefix or contract.path_template.startswith(prefix + "/")
        for prefix in _POLYMARKET_IDENTITY_PREFIXES
    ):
        inputs.insert(0, "configuration:restricted_capture_enabled")
        parents = _POLYMARKET_SOCIAL_FANOUTS.get(contract.path_template, [])
        if contract.path_template == "/public-search":
            inputs.append("query_seed:public_taxonomy")
        if parents:
            inputs.extend("discovery:" + parent for parent in parents)
        readiness = "blocked_configuration"
        return EndpointExecutionStrategy(
            "restricted_social", readiness, "restricted_raw", inputs, parents,
            "Restricted social/identity read. It is enabled only by explicit local configuration and uses identifiers or search terms derived from preserved responses.",
        )

    if data_classification == "public" and contract.endpoint_key in _PUBLIC_FANOUT_PARENTS:
        strategy_kind = (
            "parameterized_get"
            if contract.endpoint_key in _PUBLIC_PARAMETERIZED_ENDPOINTS
            else "fanout"
        )
        return EndpointExecutionStrategy(
            strategy_kind, "ready", "raw", inputs,
            _PUBLIC_FANOUT_PARENTS[contract.endpoint_key],
            f"Documented public inputs are supplied by preserved parent responses and the {_PUBLIC_INPUT_POLICY_VERSION} bounded collection policy.",
        )

    if required_path:
        return EndpointExecutionStrategy(
            "fanout", "blocked_discovery", storage_schema, inputs, parents,
            "A concrete path identifier must be discovered from a documented parent response before this route can be called.",
        )
    if required_query:
        return EndpointExecutionStrategy(
            "parameterized_get", "blocked_query_seed", storage_schema, inputs, parents,
            "Required query values need an explicit, versioned collection policy; the scheduler will not invent them.",
        )
    if data_classification != "public":
        return EndpointExecutionStrategy(
            "restricted_get", "blocked_configuration", "restricted_raw", ["configuration:restricted_capture_enabled"], parents,
            "A generic GET adapter can preserve this no-input restricted response once the explicit local restricted-capture switch is enabled.",
        )
    return EndpointExecutionStrategy(
        "poll", "ready", "raw", [], parents,
        "Documented public GET has no required request input and can be polled by a compatible source adapter.",
    )


def _polymarket_surface(host: str) -> str:
    if host == "gamma-api.polymarket.com":
        return "gamma"
    if host == "clob.polymarket.com":
        return "clob"
    return "other"


def _polymarket_host_for_spec_path(spec_path: str) -> str:
    lowered = spec_path.lower()
    if "gamma" in lowered:
        return "gamma-api.polymarket.com"
    if "clob" in lowered:
        return "clob.polymarket.com"
    if "data" in lowered:
        return "data-api.polymarket.com"
    return "unknown.polymarket.com"


def _polymarket_contract(
    *, method: str, raw_url: str, path: str, documentation_url: str, title: str,
    page_sha256: str, parameters: list[dict[str, Any]] | None = None,
    responses: dict[str, Any] | None = None,
) -> EndpointContract:
    parsed = urlparse(raw_url)
    authentication, mutability = _polymarket_contract_safety(parsed.netloc, method, path)
    surface = _polymarket_surface(parsed.netloc)
    return EndpointContract(
        endpoint_key=f"polymarket.{surface}:{method}:{path}", host=parsed.netloc, method=method,
        path_template=path, authentication=authentication, mutability=mutability,
        parameter_contract={"parameters": parameters or []},
        response_media_types=sorted({
            media_type
            for response in (responses or {}).values()
            if isinstance(response, dict)
            for media_type in ((response.get("content") or {}).keys())
        }) or ["application/json"],
        documentation_url=documentation_url,
        document={
            "title": title, "method": method, "url": raw_url,
            "parameters": parameters or [], "responses": responses or {},
            "page_sha256": page_sha256,
        },
        source_kind="documentation",
    )


def _polymarket_openapi_fence_contracts(page: str) -> list[tuple[str, str, str, list[dict[str, Any]], dict[str, Any]]]:
    """Extract contracts from Polymarket's four-backtick OpenAPI fragments."""
    import re
    import yaml

    extracted: list[tuple[str, str, str, list[dict[str, Any]], dict[str, Any]]] = []
    fence_pattern = re.compile(r"````yaml\s+([^\n]+)\n(.*?)(?:\n````|\Z)", re.DOTALL | re.IGNORECASE)
    header_pattern = re.compile(r"([^\s]+)\s+(get|post|put|patch|delete)\s+([^\s]+)", re.IGNORECASE)
    for header, content in fence_pattern.findall(page):
        header_match = header_pattern.fullmatch(header.strip())
        if header_match is None:
            continue
        spec_path, method, declared_path = header_match.groups()
        try:
            document = yaml.safe_load(content)
        except yaml.YAMLError:
            document = None
        if not isinstance(document, dict):
            continue
        paths = document.get("paths")
        path_item = paths.get(declared_path) if isinstance(paths, dict) else None
        operation = path_item.get(method.lower()) if isinstance(path_item, dict) else None
        if not isinstance(operation, dict):
            continue
        host = _polymarket_host_for_spec_path(spec_path)
        servers = document.get("servers")
        if isinstance(servers, list) and servers and isinstance(servers[0], dict):
            server_url = servers[0].get("url")
            if isinstance(server_url, str) and urlparse(server_url).netloc:
                host = urlparse(server_url).netloc
        inherited = path_item.get("parameters", []) if isinstance(path_item, dict) else []
        parameters = _resolved_parameters([*(inherited or []), *(operation.get("parameters") or [])], document)
        responses = operation.get("responses") if isinstance(operation.get("responses"), dict) else {}
        extracted.append((method.upper(), f"https://{host}{declared_path}", declared_path, parameters, responses))
    return extracted


def polymarket_documentation_contracts(pages: dict[str, str]) -> list[EndpointContract]:
    """Extract individually versioned REST operations from official docs pages.

    The official pages embed short OpenAPI fragments as well as curl snippets.
    Both are parsed: fragments provide parameter contracts, while curl remains
    a fallback for pages that do not provide a complete fragment.
    """
    import re

    operations: dict[str, EndpointContract] = {}
    curl_pattern = re.compile(r"--request\s+(GET|POST|PUT|PATCH|DELETE)\s+\\?\s*--url\s+(https://[^\s`\\<]+)")
    openapi_pattern = re.compile(
        r"^````yaml\s+([^\s]+)\s+(get|post|put|patch|delete)\s+([^\s]+)", re.MULTILINE | re.IGNORECASE
    )
    for documentation_url, page in pages.items():
        title = next((line.removeprefix("# ").strip() for line in page.splitlines() if line.startswith("# ")), "")
        page_sha256 = hashlib.sha256(page.encode()).hexdigest()
        extracted: list[tuple[str, str, str, list[dict[str, Any]], dict[str, Any]]] = []
        extracted.extend(_polymarket_openapi_fence_contracts(page))
        for spec_path, method, path in openapi_pattern.findall(page):
            host = _polymarket_host_for_spec_path(spec_path)
            # An incomplete fence is still useful for inventory, but must not
            # replace a parsed fragment containing the parameter contract.
            if not any(item[0] == method.upper() and item[2] == path for item in extracted):
                extracted.append((method.upper(), f"https://{host}{path}", path, [], {}))
        for method, raw_url in curl_pattern.findall(page):
            extracted.append((method, raw_url, urlparse(raw_url).path or "/", [], {}))
        for method, raw_url, path, parameters, responses in extracted:
            contract = _polymarket_contract(
                method=method, raw_url=raw_url, path=path, documentation_url=documentation_url,
                title=title, page_sha256=page_sha256, parameters=parameters, responses=responses,
            )
            previous = operations.get(contract.endpoint_key)
            previous_parameters = previous.parameter_contract.get("parameters", []) if previous else []
            if previous is None or parameters or not previous_parameters:
                operations[contract.endpoint_key] = contract
    return [operations[key] for key in sorted(operations)]
