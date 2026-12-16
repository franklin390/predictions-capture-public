from capture.polymarket import catalog_capture


def test_token_id_extraction_handles_gamma_json_encoded_tokens() -> None:
    payload = {"data": [{"clobTokenIds": '["yes-token", "no-token"]'}]}

    assert catalog_capture._token_ids(payload) == {"yes-token", "no-token"}


def test_fanout_identifiers_do_not_leak_from_nested_related_entities() -> None:
    payload = [{
        "id": "event-1",
        "slug": "event-slug",
        "markets": [{"id": "market-1", "slug": "market-slug"}],
    }]

    assert catalog_capture._identifiers(payload, ("id", "slug")) == {"event-1", "event-slug"}
    assert catalog_capture._token_ids([{
        "clobTokenIds": '["event-token"]',
        "markets": [{"clobTokenIds": '["nested-token"]'}],
    }]) == {"event-token"}


def test_gamma_fanout_is_derived_only_from_discovery_pages() -> None:
    parent, fields = catalog_capture.GAMMA_FANOUT["/markets/{id}"]

    assert parent == "/markets"
    assert fields == ("id",)


def test_gamma_slug_fanout_uses_preserved_slug_not_synthetic_input() -> None:
    parent, fields = catalog_capture.GAMMA_FANOUT["/markets/slug/{slug}"]

    assert parent == "/markets"
    assert fields == ("slug",)


def test_gamma_keyset_catalogs_are_explicit_cursor_walks() -> None:
    assert catalog_capture.GAMMA_KEYSET_PAGINATED == ("/markets/keyset", "/events/keyset")


def test_clob_token_reads_keep_all_calls_get_only() -> None:
    assert "/book" in catalog_capture.CLOB_TOKEN_READS
    assert {"/book", "/last-trade-price", "/midpoint", "/price", "/prices-history", "/spread"} <= set(catalog_capture.CLOB_TOKEN_READS)
    assert all(not path.startswith("POST ") for path in catalog_capture.CLOB_TOKEN_READS)


def test_clob_root_reads_are_scheduled_without_manufacturing_a_token() -> None:
    assert catalog_capture.CLOB_ROOT_SINGLETON == ("/fee-rate", "/tick-size")


def test_clob_batch_parameters_preserve_both_price_sides() -> None:
    assert catalog_capture._batch_parameters("/midpoints", ["a", "b"]) == {"token_ids": "a,b"}
    assert catalog_capture._batch_parameters("/prices", ["a", "b"]) == {
        "token_ids": "a,b,a,b", "sides": "BUY,BUY,SELL,SELL",
    }


def test_clob_batch_task_key_is_compact_and_stable_for_a_token_group() -> None:
    key = catalog_capture._batch_resource_key("/prices", ["x" * 78] * 500)

    assert key.startswith("batch:")
    assert len(key) == len("batch:") + 64


def test_clob_batch_policy_stays_under_the_uri_safe_token_limit() -> None:
    assert catalog_capture.MAX_CLOB_BATCH_TOKENS == 10


def test_gamma_page_fingerprint_is_stable_across_json_key_order() -> None:
    first = {"data": [{"id": "one", "slug": "alpha"}]}
    reordered = {"data": [{"slug": "alpha", "id": "one"}]}

    assert catalog_capture._page_fingerprint(first) == catalog_capture._page_fingerprint(reordered)
