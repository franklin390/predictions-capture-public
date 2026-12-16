from capture.polymarket.restricted_capture import _search_terms, _values


def test_social_fanout_extracts_comment_ids_and_wallets_recursively() -> None:
    payload = [{"id": "c1", "userAddress": "0xabc", "reactions": [{"userAddress": "0xdef"}]}]

    assert _values(payload, ("id",)) == {"c1"}
    assert _values(payload, ("userAddress",)) == {"0xabc", "0xdef"}


def test_public_search_terms_are_derived_only_from_public_taxonomy() -> None:
    payload = {"profiles": [{"name": "must-not-be-used"}], "tags": [{"label": "Brazil", "slug": "brazil"}]}

    assert _search_terms(payload) == {"Brazil", "brazil"}
