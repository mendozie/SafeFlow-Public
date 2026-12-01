from datetime import UTC, datetime

import pytest

from scripts.phase4.rr_core import LEGAL_PROFILE, Instruction, confirmation_deadline
from scripts.phase4.rr_money import FastBank, MoneyError
from scripts.phase4.rr_receiver import ReceiverInformationPlugin
from scripts.phase4.rr_run import run_episode
from scripts.phase4.rr_world import make_episode


def test_common_real_receiver_receipts_and_transformed_source_timeline():
    plugin = ReceiverInformationPlugin()
    for cell, stress in (("app_repeat_mature", "clean"), ("lawful_retracted_incident", "clean"),
                         ("app_repeat_mature", "incident_delayed_24h"), ("app_repeat_mature", "retracted_before_decision")):
        trace = run_episode(make_episode(1, cell, 0), "sender_receiver_incident", (0, 6), receiver_plugin=plugin, stress=stress)
        source = trace["public_source"]
        for arrival in source["incidents"]:
            case = arrival["case_revision"]
            event = next(r for r in source["source_events"] if r.get("audit_reference") == case["audit_reference"])
            assert event["at"] == case["source_recorded_at"] == case["first_observed_at"]
            assert arrival["first_observed_at"] == case["first_observed_at"]
            assert arrival["evidence_ref"] == arrival["owner_report"]["evidence_reference"]
        assert trace["state"] == ("declined" if cell == "app_repeat_mature" and stress == "clean" else "settled")


def test_l1_money_window_uses_suspension_and_real_proof_needs_information():
    bank = FastBank("w", {"s": ("owner", 100000), "r": ("payee", 20000)})
    accepted = int(datetime(2026, 10, 13, 22, tzinfo=UTC).timestamp())
    item = Instruction("w", "p", "s", "r", 12345, accepted, 1)
    payment = bank.create(item, "independent_challenge", "owner", policy={"action_profile": LEGAL_PROFILE})
    assert payment.deadline == confirmation_deadline(accepted)
    options = bank.options("p", "owner", wall_at=0)
    proof = bank.actor_assertion(options, possesses_key=True)
    with pytest.raises(MoneyError, match="response_information"):
        bank.complete("p", "owner", proof, wall_at=1, now=accepted + 1)
    bank.complete("p", "owner", proof, wall_at=1, now=accepted + 1, response_information={"voluntary": True})
    assert bank.receipt("p")["state"] == "settled"
    assert payment.terminal_at == accepted + 1


def test_l1_refresh_rejects_old_nonce_and_releases_at_calendar_boundary():
    bank = FastBank("w", {"s": ("owner", 100000), "r": ("payee", 20000)})
    item = Instruction("w", "p", "s", "r", 12345, 1791928800, 1)
    bank.create(item, "independent_challenge", "owner", policy={"action_profile": LEGAL_PROFILE})
    old = bank.actor_assertion(bank.options("p", "owner", wall_at=0), possesses_key=True)
    new = bank.options("p", "owner", wall_at=125)
    with pytest.raises(MoneyError):
        bank.complete("p", "owner", old, wall_at=126, now=item.decision_at + 126, response_information={"voluntary": True})
    bank.complete("p", "owner", bank.actor_assertion(new, possesses_key=True), wall_at=126,
                  now=item.decision_at + 126, response_information={"voluntary": True})
    assert bank.receipt("p")["state"] == "settled"
    other = FastBank("w", {"s": ("owner", 100000), "r": ("payee", 20000)})
    pending = other.create(item, "independent_challenge", "owner", policy={"action_profile": LEGAL_PROFILE})
    other.advance(item.decision_at + 48 * 3600)
    assert pending.terminal_at == confirmation_deadline(item.decision_at)
    assert other.receipt("p")["reserved"] == 0


def test_l1_mandatory_lookup_shared_by_all_context_views_and_app_executes():
    episode = make_episode(1, "app_repeat_mature", 0)
    plugin = ReceiverInformationPlugin()
    traces = [run_episode(episode, arm, (3, 6), receiver_plugin=plugin, action_profile=LEGAL_PROFILE)
              for arm in ("legacy", "challenge_all", "sender", "sender_receiver", "sender_receiver_incident")]
    assert all(row["decision"]["mandatory_incident"] is True for row in traces)
    assert all(row["decision"]["action"] == "independent_challenge" for row in traces)
    assert all(row["state"] == "settled" and row["response"]["information_provided"] for row in traces)
    assert traces[-1]["decision"]["proposed_action"] == "final_decline"
    assert traces[-1]["decision"]["permanent_decline_not_admitted"] is True
    assert all(row["reserve_seconds"] == episode.private.response_delay_seconds for row in traces)
    revoked = run_episode(episode, "sender", (3, 6), receiver_plugin=plugin, action_profile=LEGAL_PROFILE,
                          stress="retracted_before_decision")
    assert revoked["decision"]["mandatory_incident"] is False
    assert revoked["decision"]["action"] == "allow"


def test_l1_no_key_rejection_and_persistent_response_do_not_use_target_truth():
    from dataclasses import replace
    plugin = ReceiverInformationPlugin()
    episode = make_episode(1, "ato_observation_mimic_no_key", 0)
    trace = run_episode(episode, "sender", (0, None), receiver_plugin=plugin, action_profile=LEGAL_PROFILE)
    assert trace["state"] == "expired"
    assert trace["response"]["rejected"] == "independent_credential_proof_rejected"
    law = make_episode(1, "lawful_donation", 0)
    owner = run_episode(law, "sender", (0, None), receiver_plugin=plugin, action_profile=LEGAL_PROFILE)
    app = run_episode(replace(law, private=replace(law.private, unauthorized=True)), "sender", (0, None),
                      receiver_plugin=plugin, action_profile=LEGAL_PROFILE)
    assert owner["decision"] == app["decision"]
    assert owner["response"] == app["response"]
    assert owner["state"] == app["state"] == "settled"


@pytest.mark.parametrize("offset", [-1, 0, 1])
def test_l1_persistent_late_response_is_recorded_and_money_drained(offset):
    from dataclasses import replace

    episode = make_episode(1, "lawful_familiar", 0)
    window = confirmation_deadline(episode.instruction.decision_at) - episode.instruction.decision_at
    episode = replace(episode, private=replace(episode.private, response_delay_seconds=window + offset))
    trace = run_episode(episode, "sender", (0, None), receiver_plugin=ReceiverInformationPlugin(),
                        action_profile=LEGAL_PROFILE)
    assert trace["state"] == ("settled" if offset < 0 else "expired")
    assert trace["response"]["late_response"] is (offset >= 0)
    assert trace["response"]["valid_authorization"] is (offset < 0)
    assert trace["money"]["reserved"] == trace["money"]["ledger_sum"] == 0
    assert trace["reserve_seconds"] == (window + offset if offset < 0 else window)


def test_runner_does_not_absorb_unexpected_money_failure(monkeypatch):
    def broken_money(*args, **kwargs):
        raise MoneyError("money_boundary_invariant")

    monkeypatch.setattr(FastBank, "complete", broken_money)
    with pytest.raises(MoneyError, match="money_boundary_invariant"):
        run_episode(make_episode(1, "lawful_familiar", 0), "sender", (0, None),
                    receiver_plugin=ReceiverInformationPlugin(), action_profile=LEGAL_PROFILE)


def test_l1_legacy_context_keeps_same_session_mode_and_shared_notice_information():
    episode = make_episode(1, "lawful_unknown_recipient", 0)
    trace = run_episode(episode, "legacy", receiver_plugin=ReceiverInformationPlugin(), action_profile=LEGAL_PROFILE)
    assert trace["decision"]["proposed_action"] == trace["decision"]["action"] == "legacy_confirm"
    assert trace["same_session_confirmation"] is True
    assert trace["independent_challenged"] is False
    assert trace["response"]["notice_received"] is trace["response"]["information_provided"] is True
    assert trace["response"]["valid_authorization"] is False
    assert trace["state"] == "settled"
    assert {entry[0] for entry in trace["journal"]} >= {"rr01_notice", "rr01_response_information", "confirmed", "settled"}
    assert trace["reserve_seconds"] == episode.private.password_response_delay_seconds
    assert trace["money"]["response_information"] == {"voluntary": True}


def test_l1_legacy_confirmation_requires_information_and_expires_on_calendar_boundary():
    bank = FastBank("w", {"s": ("owner", 100000), "r": ("payee", 20000)})
    item = Instruction("w", "p", "s", "r", 12345, 1791928800, 1)
    payment = bank.create(item, "legacy_confirm", "owner", policy={"action_profile": LEGAL_PROFILE})
    with pytest.raises(MoneyError, match="response_information"):
        bank.confirm("p", "owner", item.decision_at + 1)
    bank.confirm("p", "owner", payment.deadline + 1, response_information={"voluntary": True})
    assert bank.receipt("p")["state"] == "expired"
    assert payment.terminal_at == payment.deadline
    assert bank.receipt("p")["reserved"] == 0


@pytest.mark.parametrize("offset", [-1, 0, 1])
def test_l1_legacy_password_response_uses_shared_window_and_drain(offset):
    from dataclasses import replace

    episode = make_episode(1, "lawful_unknown_recipient", 0)
    window = confirmation_deadline(episode.instruction.decision_at) - episode.instruction.decision_at
    episode = replace(episode, private=replace(episode.private, password_response_delay_seconds=window + offset))
    trace = run_episode(episode, "legacy", receiver_plugin=ReceiverInformationPlugin(), action_profile=LEGAL_PROFILE)
    assert trace["state"] == ("settled" if offset < 0 else "expired")
    assert trace["response"]["late_response"] is (offset >= 0)
    assert trace["response"]["notice_received"] is trace["response"]["information_provided"] is True
    assert trace["reserve_seconds"] == (window + offset if offset < 0 else window)
    assert trace["terminal_horizon"] >= episode.instruction.decision_at + window + offset
    assert trace["money"]["reserved"] == trace["money"]["ledger_sum"] == 0
