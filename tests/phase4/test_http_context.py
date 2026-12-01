import pytest

from safeflow.http_context import http_context_features


def test_context_projection_rejects_private_labels_in_public_input():
    facts = {"codec_scope": "a" * 64, "ua_token": "b" * 64, "peer_token": None, "peer_kind": "loopback"}
    history = {"login_count": 1, "ua_seen": 1, "peer_seen": 0, "pair_seen": 0, "through_id": 1}
    with pytest.raises(ValueError, match="extra"):
        http_context_features({**facts, "is_fraud": True}, history, facts)


@pytest.mark.parametrize("history", [None, {}, {"login_count": 0}])
def test_linked_origin_requires_explicit_reference_history(history):
    facts = {"codec_scope": "a" * 64, "ua_token": "b" * 64, "peer_token": None, "peer_kind": "loopback"}
    with pytest.raises(ValueError):
        http_context_features(facts, history, facts)


def test_history_intersection_cannot_be_below_its_mathematical_lower_bound():
    facts = {"codec_scope": "a" * 64, "ua_token": "b" * 64, "peer_token": "c" * 64, "peer_kind": "public"}
    with pytest.raises(ValueError):
        http_context_features(facts, {"login_count": 3, "ua_seen": 3, "peer_seen": 3,
                                     "pair_seen": 0, "through_id": 7}, facts)


def test_literal_known_context_and_unknown_source_are_distinct():
    facts = {"codec_scope": "a" * 64, "ua_token": "b" * 64, "peer_token": "c" * 64, "peer_kind": "public"}
    history = {"login_count": 3, "ua_seen": 2, "peer_seen": 1, "pair_seen": 1, "through_id": 7}
    assert http_context_features(facts, history, facts) == {
        "history_login_count": 3, "cold_history": 0, "origin_ua_seen_count": 2, "origin_peer_seen_count": 1,
        "origin_pair_seen_count": 1, "origin_ua_unknown": 0, "origin_peer_unknown": 0,
        "request_ua_matches_origin": 1, "request_peer_matches_origin": 1,
        "request_ua_unknown": 0, "request_peer_unknown": 0, "origin_unknown": 0,
    }
    unknown = http_context_features(None, None, facts)
    assert (unknown["cold_history"], unknown["origin_unknown"], unknown["request_ua_unknown"]) == (1, 1, 0)
    missing = http_context_features(None, None, None)
    assert (missing["request_ua_unknown"], missing["request_peer_unknown"]) == (1, 1)


@pytest.mark.parametrize("change", [
    {"login_count": True}, {"ua_seen": 4}, {"pair_seen": 2}, {"through_id": None}, {"label": 1},
])
def test_inconsistent_or_private_history_is_not_a_valid_public_input(change):
    facts = {"codec_scope": "a" * 64, "ua_token": "b" * 64, "peer_token": "c" * 64, "peer_kind": "public"}
    history = {"login_count": 3, "ua_seen": 2, "peer_seen": 1, "pair_seen": 1, "through_id": 7}
    with pytest.raises(ValueError):
        http_context_features(facts, {**history, **change}, facts)


def test_tokens_from_different_namespaces_and_invalid_peer_coverage_are_rejected():
    facts = {"codec_scope": "a" * 64, "ua_token": "b" * 64, "peer_token": None, "peer_kind": "loopback"}
    empty_history = {"login_count": 0, "ua_seen": 0, "peer_seen": 0, "pair_seen": 0, "through_id": None}
    with pytest.raises(ValueError, match="scopes differ"):
        http_context_features(facts, empty_history, {**facts, "codec_scope": "d" * 64})
    with pytest.raises(ValueError, match="coverage"):
        http_context_features({**facts, "peer_token": "c" * 64}, None, facts)
    with pytest.raises(ValueError, match="unknown origin"):
        http_context_features(None, {**empty_history, "login_count": 1, "through_id": 1}, facts)
