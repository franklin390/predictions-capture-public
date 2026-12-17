import httpx
import pytest

from capture.contracts import polymarket_documentation_index_contract
from tools.sync_polymarket_documentation import discover_index_texts


def test_discovers_nested_english_api_pages_without_following_other_hosts() -> None:
    root = (
        "[API](https://docs.polymarket.com/_llms/en/api-reference.txt)\n"
        "[Other](https://example.com/_llms/en/api-reference.txt)\n"
    )
    mapping = {
        "https://docs.polymarket.com/_llms/en/api-reference.txt": (
            "[Predictions](https://docs.polymarket.com/_llms/en/api-reference/predictions.txt)\n"
            "[Again](https://docs.polymarket.com/_llms/en/api-reference.txt)"
        ),
        "https://docs.polymarket.com/_llms/en/api-reference/predictions.txt": (
            "[Markets](https://docs.polymarket.com/api-reference/markets/list-markets.md)"
        ),
    }
    requested = []

    def handle(request):
        requested.append(str(request.url))
        return httpx.Response(200, text=mapping[str(request.url)])

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        texts = discover_index_texts(client, root)

    contract = polymarket_documentation_index_contract("\n".join(texts), "https://docs.polymarket.com/llms.txt")
    assert contract.document["documents"] == ["https://docs.polymarket.com/api-reference/markets/list-markets.md"]
    assert sorted(requested) == sorted(mapping)


def test_nested_index_failure_aborts_discovery() -> None:
    root = "[API](https://docs.polymarket.com/_llms/en/api-reference.txt)"
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(503))) as client:
        with pytest.raises(httpx.HTTPStatusError):
            discover_index_texts(client, root)
