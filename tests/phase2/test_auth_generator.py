from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from safeflow.auth_generator import AuthExecutor, AuthGeneratorConfig, generate_auth

AT = datetime(2026, 1, 1, tzinfo=UTC)
ACCOUNT, DEVICE = UUID(int=1), UUID(int=2)


def test_common_credential_verifier_logs_real_failures_and_binds_expiring_sessions():
    executor = AuthExecutor(seed=7, session_ttl_seconds=60)
    executor.add_account(ACCOUNT, "current-secret")
    assert executor.login(ACCOUNT, DEVICE, "wrong-secret", AT) is None
    token = executor.login(ACCOUNT, DEVICE, "current-secret", AT)
    assert token is not None
    assert [row.success for row in executor.logs if row.kind == "login"] == [False, True]
    executor.use_session(ACCOUNT, DEVICE, token, AT + timedelta(seconds=59))
    with pytest.raises(ValueError, match="expired|live"):
        executor.use_session(ACCOUNT, DEVICE, token, AT + timedelta(seconds=60))
    with pytest.raises(ValueError, match="bound"):
        executor.use_session(UUID(int=3), DEVICE, token, AT)
    with pytest.raises(ValueError, match="bound"):
        executor.use_session(ACCOUNT, UUID(int=3), token, AT)


def test_otp_is_account_challenge_bound_one_use_and_recovery_keeps_existing_sessions():
    executor = AuthExecutor(seed=7, session_ttl_seconds=60)
    executor.add_account(ACCOUNT, "old")
    executor.add_account(UUID(int=3), "other")
    old_session = executor.login(ACCOUNT, DEVICE, "old", AT)
    challenge = UUID(int=4)
    proof = executor.issue_otp(ACCOUNT, challenge)
    assert executor.recover(UUID(int=3), DEVICE, challenge, proof, "new", AT) is None
    new_session = executor.recover(ACCOUNT, DEVICE, challenge, proof, "new", AT)
    assert new_session is not None
    assert executor.recover(ACCOUNT, DEVICE, challenge, proof, "again", AT) is None
    assert executor.login(ACCOUNT, DEVICE, "old", AT) is None
    assert executor.login(ACCOUNT, DEVICE, "new", AT) is not None
    executor.use_session(ACCOUNT, DEVICE, old_session, AT + timedelta(seconds=1))


def test_auth_world_has_exact_attempt_quota_and_every_payment_bound_to_real_session():
    config = AuthGeneratorConfig(n=600, clients=6, duration_days=2, fraud_ratio="0.20")
    dataset = generate_auth(config)
    assert len(dataset.events) == len(dataset.payment_access_links) == 600
    assert sum(t.is_fraud for t in dataset.truth) == 120
    sessions = {row.session_id: row for row in dataset.auth_logs if row.kind == "session_created"}
    for event, link in zip(dataset.events, dataset.payment_access_links, strict=True):
        session = sessions[link.session_id]
        assert event.event_id == link.event_id
        assert event.source_account_id == link.source_account_id == session.source_account_id
        assert link.device_id == session.device_id
        assert session.occurred_at <= event.occurred_at < session.session_expires_at
        assert link.authenticated_at < event.occurred_at
    assert dataset.world["generator_version"] == "generator.v5"
    assert dataset == generate_auth(config)


def test_held_stale_credential_falls_back_to_already_held_otp_without_new_resources():
    executor = AuthExecutor(seed=7, session_ttl_seconds=60)
    executor.add_account(ACCOUNT, "original")
    stolen_challenge = UUID(int=4)
    stolen_proof = executor.issue_otp(ACCOUNT, stolen_challenge)
    executor.recover(ACCOUNT, DEVICE, stolen_challenge, stolen_proof, "attacker-reset", AT)
    own_challenge = UUID(int=5)
    own_proof = executor.issue_otp(ACCOUNT, own_challenge)
    capabilities = {
        "credential": "original",
        "otp": {"challenge_id": str(own_challenge), "proof": own_proof, "new_credential": "owner-reset"},
    }
    token, device, method = executor.execute_bundle(ACCOUNT, DEVICE, capabilities, AT, AT + timedelta(seconds=10))
    assert method == "recovery"
    assert [r.success for r in executor.logs if r.kind == "login"] == [True, False, True]
    executor.use_session(ACCOUNT, device, token, AT + timedelta(seconds=10))


def test_owner_does_not_reuse_session_issued_to_attacker():
    from safeflow.auth_generator import auth_from_recipients
    from safeflow.recipient_generator import RecipientGeneratorConfig, generate_recipients

    config = AuthGeneratorConfig(
        n=30,
        clients=3,
        duration_days=2,
        fraud_ratio="0",
        owner_password_available_ratio="0",
        attacker_resource_budget=2,
    )
    base = generate_recipients(
        RecipientGeneratorConfig(n=30, clients=3, duration_days=2, fraud_ratio="0", seed=config.seed)
    )
    source, target = base.world["accounts"][0]["account_id"], base.world["accounts"][2]["account_id"]
    base.case_plans = [
        p.model_copy(
            update={
                "public": p.public.model_copy(
                    update={"source_account_id": UUID(source), "target_account_id": UUID(target), "actions": ()}
                ),
                "actor_control": "attacker" if i == 0 else "owner",
            }
        )
        for i, p in enumerate(base.case_plans)
    ]
    result = auth_from_recipients(config, base)
    assert result.auth_traces[0]["access_method"] == "credential"
    assert result.auth_traces[1]["access_method"] == "recovery"
    assert result.auth_traces[0]["session_id"] != result.auth_traces[1]["session_id"]


def test_owner_keeps_old_remembered_password_after_attacker_reset_and_then_recovers():
    from safeflow.auth_generator import auth_from_recipients
    from safeflow.recipient_generator import RecipientGeneratorConfig, generate_recipients

    config = AuthGeneratorConfig(n=30, clients=3, duration_days=2, fraud_ratio="0", owner_password_available_ratio="1")
    base = generate_recipients(
        RecipientGeneratorConfig(n=30, clients=3, duration_days=2, fraud_ratio="0", seed=config.seed)
    )
    source, target = base.world["accounts"][0]["account_id"], base.world["accounts"][2]["account_id"]
    base.case_plans = [
        p.model_copy(
            update={
                "public": p.public.model_copy(
                    update={"source_account_id": UUID(source), "target_account_id": UUID(target), "actions": ()}
                ),
                "actor_control": "attacker" if i == 0 else "owner",
            }
        )
        for i, p in enumerate(base.case_plans)
    ]
    result = auth_from_recipients(config, base)
    assert [r["access_method"] for r in result.auth_traces[:3]] == ["recovery", "recovery", "session"]
    first, second, third = result.private_capabilities[:3]
    assert second["resources"]["credential"] != first["resources"]["otp"]["new_credential"]
    assert third["resources"]["credential"] == second["resources"]["otp"]["new_credential"]
    own_time = datetime.fromisoformat(second["acquired_at"])
    assert any(row.kind == "login" and not row.success and row.occurred_at == own_time for row in result.auth_logs)


def test_overlap_public_auth_is_invariant_to_private_actor_changes_on_fixed_recipients():
    from copy import deepcopy

    from safeflow.auth_generator import auth_from_recipients
    from safeflow.recipient_generator import RecipientGeneratorConfig, generate_recipients

    config = AuthGeneratorConfig(n=120, clients=6, duration_days=2, condition="access_overlap")
    base = generate_recipients(RecipientGeneratorConfig(n=120, clients=6, duration_days=2, seed=config.seed))
    changed = deepcopy(base)
    changed.case_plans = [
        p.model_copy(update={"actor_control": "owner" if p.actor_control == "attacker" else "attacker"})
        for p in changed.case_plans
    ]
    a, b = auth_from_recipients(config, base), auth_from_recipients(config, changed)
    assert a.auth_logs == b.auth_logs
    assert a.payment_access_links == b.payment_access_links
    assert a.events == b.events
    assert a.observations == b.observations
    assert a.private_capabilities == b.private_capabilities
    assert a.truth != b.truth


def test_attacker_capture_budget_is_finite_and_stolen_session_adds_no_auth_events():
    config = AuthGeneratorConfig(n=600, clients=6, duration_days=2, fraud_ratio="0.20")
    result = generate_auth(config)
    caps = {row["case_id"]: row for row in result.private_capabilities}
    stolen = []
    for trace in result.auth_traces:
        private = caps[trace["case_id"]]
        if private["holder"] == "attacker":
            assert len(private["resource_types"]) == 1
            if trace["access_method"] == "session":
                stolen.append(trace)
                at = datetime.fromisoformat(trace["planning_at"])
                assert not any(
                    row.source_account_id == UUID(trace["source_account_id"]) and row.occurred_at == at
                    for row in result.auth_logs
                )
    assert stolen
    lawful_cases = {
        str(p.public.case_id) for p in result.case_plans if p.actor_control == "owner" and p.owner_intent == "genuine"
    }
    assert any(t["case_id"] in lawful_cases and t["access_method"] == "recovery" for t in result.auth_traces)


def test_rebuilt_legacy_auth_observations_have_matching_real_success_logs():
    config = AuthGeneratorConfig(n=120, clients=6, duration_days=2)
    result = generate_auth(config)
    from uuid import uuid5

    expected = {
        uuid5(row.log_id, "prepayment") for row in result.auth_logs if row.success and row.kind in ("login", "recovery")
    }
    actual = {row.observation_id for row in result.observations if row.kind in ("login", "account_recovery")}
    assert actual == expected
    assert [row.auth_seq for row in result.auth_logs] == list(range(1, len(result.auth_logs) + 1))
    assert [row.occurred_at for row in result.auth_logs] == sorted(row.occurred_at for row in result.auth_logs)
    for p in result.case_plans:
        assert all(
            action.occurred_at >= config.start_at and action.occurred_at < p.public.payments[0].occurred_at
            for action in p.public.actions
        )


def test_bundle_rejects_unknown_session_and_backdated_exchange():
    executor = AuthExecutor(seed=7, session_ttl_seconds=60)
    executor.add_account(ACCOUNT, "password")
    token = executor.login(ACCOUNT, DEVICE, "password", AT)
    with pytest.raises(ValueError, match="live"):
        executor.execute_bundle(ACCOUNT, DEVICE, {"session": str(UUID(int=99))}, AT, AT)
    executor.login(ACCOUNT, DEVICE, "password", AT + timedelta(seconds=20))
    with pytest.raises(ValueError, match="chronological"):
        executor.execute_bundle(ACCOUNT, DEVICE, {"session": str(token)}, AT, AT + timedelta(seconds=10))
    executor.execute_bundle(
        ACCOUNT, DEVICE, {"session": str(token)}, AT + timedelta(seconds=30), AT + timedelta(seconds=40)
    )
    with pytest.raises(ValueError, match="chronological"):
        executor.execute_bundle(
            ACCOUNT, DEVICE, {"session": str(token)}, AT + timedelta(seconds=25), AT + timedelta(seconds=40)
        )


def test_real_generated_links_make_session_age_and_recovery_observable_before_payment():
    from safeflow.auth_features import auth_feature_rows

    dataset = generate_auth(AuthGeneratorConfig(n=120, clients=6, duration_days=2))
    rows = auth_feature_rows(dataset.events, dataset.observations, dataset.auth_logs, dataset.payment_access_links)
    assert all(row["auth_current_session_unknown"] == 0 for row in rows)
    assert rows[0]["auth_current_session_age_seconds"] == 900
    sessions = {row.session_id: row for row in dataset.auth_logs if row.kind == "session_created"}
    for row, link in zip(rows, dataset.payment_access_links, strict=True):
        assert row["auth_current_session_recovered"] == float(sessions[link.session_id].session_recovered)
