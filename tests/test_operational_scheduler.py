import inspect

from run_operational_scheduler import _positive_env
from capture.polymarket import generic_restricted_capture


def test_positive_env_uses_safe_default_for_missing_invalid_or_nonpositive(monkeypatch) -> None:
    monkeypatch.delenv("TEST_INTERVAL", raising=False)
    assert _positive_env("TEST_INTERVAL", 30) == 30
    monkeypatch.setenv("TEST_INTERVAL", "invalid")
    assert _positive_env("TEST_INTERVAL", 30) == 30
    monkeypatch.setenv("TEST_INTERVAL", "0")
    assert _positive_env("TEST_INTERVAL", 30) == 30
    monkeypatch.setenv("TEST_INTERVAL", "15")
    assert _positive_env("TEST_INTERVAL", 30) == 15


def test_generic_restricted_worker_has_no_mutating_http_surface() -> None:
    source = inspect.getsource(generic_restricted_capture)
    # The worker deliberately delegates only to GenericReadClient.get; the
    # module has no mutating HTTP request API.
    assert "client.get(" in source
    assert not any(f"client.{method}(" in source for method in ("post", "put", "patch", "delete"))
