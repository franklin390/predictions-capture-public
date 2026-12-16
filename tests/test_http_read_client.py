from capture.http_read_client import GenericReadClient
import respx


@respx.mock
def test_generic_get_preserves_the_registry_endpoint_key_without_auth_headers() -> None:
    route = respx.get("https://aux.example.test/status").mock(
        return_value=__import__("httpx").Response(200, json={"ok": True})
    )
    observed = []

    with GenericReadClient(
        host="aux.example.test", endpoint_key="polymarket.other:GET:/status",
        response_observer=observed.append, min_interval_seconds=0,
    ) as client:
        assert client.get("/status") == {"ok": True}

    assert route.called
    assert observed[0].endpoint_key == "polymarket.other:GET:/status"
    assert "authorization" not in {key.lower() for key in route.calls[0].request.headers}
