from capture.contracts import (
    classify_change,
    endpoint_data_classification,
    endpoint_execution_strategy,
    kalshi_openapi_contracts,
    polymarket_documentation_contracts,
    polymarket_documentation_index_contract,
)


def test_kalshi_openapi_extracts_read_and_mutating_operations() -> None:
    spec = {
        "servers": [{"url": "https://api.example.test/v2"}],
        "paths": {
            "/markets": {"get": {"security": [], "parameters": [], "responses": {"200": {"content": {"application/json": {}}}}}},
            "/orders": {"post": {"security": [{"key": []}], "responses": {"201": {"content": {"application/json": {}}}}}},
        },
    }
    contracts = {item.endpoint_key: item for item in kalshi_openapi_contracts(spec, "https://docs.example/openapi.yaml")}
    assert contracts["kalshi:GET:/markets"].mutability == "read_only"
    assert contracts["kalshi:GET:/markets"].authentication == "none"
    assert contracts["kalshi:POST:/orders"].mutability == "mutating"
    assert contracts["kalshi:POST:/orders"].authentication == "required"


def test_kalshi_openapi_resolves_component_parameter_references() -> None:
    contracts = kalshi_openapi_contracts({
        "components": {"parameters": {"ticker": {
            "name": "ticker", "in": "path", "required": True, "schema": {"type": "string"},
        }}},
        "paths": {"/markets/{ticker}": {"parameters": [{"$ref": "#/components/parameters/ticker"}], "get": {
            "security": [], "responses": {"200": {}},
        }}},
    }, "https://docs.example/openapi.yaml")

    assert contracts[0].parameter_contract["parameters"] == [{
        "name": "ticker", "in": "path", "required": True, "schema": {"type": "string"},
    }]


def test_kalshi_openapi_supports_a_separate_perpetuals_namespace() -> None:
    contracts = kalshi_openapi_contracts({
        "paths": {"/margin/markets": {"get": {"security": [], "responses": {"200": {}}}}},
    }, "https://docs.example/perps_openapi.yaml", endpoint_namespace="kalshi.perps")

    assert contracts[0].endpoint_key == "kalshi.perps:GET:/margin/markets"


def test_contract_change_classification_is_conservative() -> None:
    previous = {"parameters": [{"name": "limit", "in": "query", "required": False}]}
    current = {"parameters": [{"name": "cursor", "in": "query", "required": True}]}
    assert classify_change(previous, current)[0] == "breaking"
    assert classify_change(None, current)[0] == "added"


def test_polymarket_documentation_index_extracts_api_reference_links() -> None:
    contract = polymarket_documentation_index_contract(
        "[Markets](https://docs.polymarket.com/api-reference/markets/list-markets.md)\n"
        "[Overview](https://docs.polymarket.com/market-data/overview.md)",
        "https://docs.polymarket.com/llms.txt",
    )
    assert contract.source_kind == "documentation"
    assert contract.document["documents"] == ["https://docs.polymarket.com/api-reference/markets/list-markets.md"]


def test_contract_change_detects_removed_documentation_reference() -> None:
    kind, severity, _ = classify_change({"documents": ["a", "b"]}, {"documents": ["a"]})
    assert (kind, severity) == ("removed", "critical")


def test_polymarket_documentation_contracts_marks_unknown_gets_as_restricted_reads() -> None:
    market_page = "# Market\n" + "curl --request GET " + chr(92) + "\n  --url https://gamma-api.polymarket.com/markets/{id}"
    order_page = "# Order\n" + "curl --request GET " + chr(92) + "\n  --url https://clob.polymarket.com/order/{id}"
    contracts = polymarket_documentation_contracts({"market-doc": market_page, "order-doc": order_page})
    by_key = {item.endpoint_key: item for item in contracts}
    assert by_key["polymarket.gamma:GET:/markets/{id}"].authentication == "none"
    assert by_key["polymarket.gamma:GET:/markets/{id}"].mutability == "read_only"
    assert by_key["polymarket.clob:GET:/order/{id}"].mutability == "read_only"
    assert by_key["polymarket.clob:GET:/order/{id}"].authentication == "unknown"


def test_polymarket_documentation_contracts_extract_openapi_fence() -> None:
    contracts = polymarket_documentation_contracts({
        "market-doc": "# Market\n````yaml /api-spec/gamma-openapi.yaml get /markets/{id}\nopenapi: 3.0.3",
    })
    assert contracts[0].endpoint_key == "polymarket.gamma:GET:/markets/{id}"


def test_polymarket_openapi_fence_preserves_required_parameters() -> None:
    contracts = polymarket_documentation_contracts({
        "comment-doc": """# Comment
````yaml /api-spec/gamma-openapi.yaml get /comments/{id}
openapi: 3.0.3
servers:
  - url: https://gamma-api.polymarket.com
paths:
  /comments/{id}:
    get:
      parameters:
        - name: id
          in: path
          required: true
          schema: {type: string}
      responses:
        '200':
          content:
            application/json: {}
````
""",
    })

    contract = contracts[0]
    assert contract.host == "gamma-api.polymarket.com"
    assert contract.parameter_contract["parameters"][0]["name"] == "id"
    assert contract.response_media_types == ["application/json"]


def test_polymarket_public_search_is_a_restricted_identity_read() -> None:
    contracts = polymarket_documentation_contracts({
        "search-doc": "# Search\n````yaml /api-spec/gamma-openapi.yaml get /public-search\nopenapi: 3.0.3",
    })

    assert contracts[0].authentication == "unknown"
    assert contracts[0].mutability == "read_only"
    assert endpoint_data_classification(contracts[0]) == ("restricted_identity", "restricted")


def test_authenticated_kalshi_get_is_restricted_financial() -> None:
    contracts = kalshi_openapi_contracts({
        "paths": {"/portfolio/balance": {"get": {"security": [{"key": []}], "responses": {"200": {}}}}},
    }, "https://docs.example/openapi.yaml")

    assert endpoint_data_classification(contracts[0]) == ("restricted_financial", "restricted")
    strategy = endpoint_execution_strategy(contracts[0])
    assert strategy.strategy_kind == "signed_get"
    assert strategy.readiness == "blocked_configuration"
    assert "configuration:kalshi_signing_credentials" in strategy.required_inputs


def test_execution_strategy_does_not_claim_an_unmapped_path_parameter_is_ready() -> None:
    contract = kalshi_openapi_contracts({
        "paths": {"/unmapped/{ticker}": {"get": {
            "security": [], "parameters": [{"name": "ticker", "in": "path", "required": True}], "responses": {"200": {}},
        }}},
    }, "https://docs.example/openapi.yaml")[0]

    strategy = endpoint_execution_strategy(contract)
    assert strategy.strategy_kind == "fanout"
    assert strategy.readiness == "blocked_discovery"
    assert strategy.required_inputs == ["path:ticker"]


def test_execution_strategy_marks_documented_public_fanout_ready_only_when_supported() -> None:
    contract = kalshi_openapi_contracts({
        "paths": {"/markets/{ticker}": {"get": {
            "security": [], "parameters": [{"name": "ticker", "in": "path", "required": True}], "responses": {"200": {}},
        }}}}, "https://docs.example/openapi.yaml")[0]

    strategy = endpoint_execution_strategy(contract)
    assert strategy.strategy_kind == "fanout"
    assert strategy.readiness == "ready"
    assert strategy.parent_endpoint_keys == ["kalshi:GET:/markets"]
