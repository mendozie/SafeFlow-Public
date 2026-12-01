"""Tiny real-producer source controls; no study split or policy-quality claims."""

from dataclasses import replace

import pytest

from scripts.phase4.rr_receiver import ReceiverInformationPlugin
from scripts.phase4.rr_run import run_episode
from scripts.phase4.rr_world import REGISTRATION, make_episode

CONTROL_SEED = 990013


@pytest.fixture(scope="module")
def control_seed():
    registered = {
        seed
        for name, seeds in REGISTRATION["splits"].items()
        if name.endswith("_seeds")
        for seed in seeds
    }
    assert CONTROL_SEED not in registered
    return CONTROL_SEED


@pytest.mark.parametrize(
    ("cell", "stress", "false_qualified", "active"),
    [
        ("app_repeat_mature", "clean", False, True),
        ("lawful_retracted_incident", "clean", False, False),
        ("lawful_familiar", "qualified_lawful_corruption_2pct", True, True),
    ],
    ids=["mature-source", "received-correction", "mistaken-upstream-qualification"],
)
def test_real_builder_runner_plugin_preserve_received_incident_state(
    control_seed, cell, stress, false_qualified, active
):
    episode = make_episode(control_seed, cell, 0, false_qualified=false_qualified)
    trace = run_episode(
        episode,
        "sender_receiver_incident",
        (3, None),
        receiver_plugin=ReceiverInformationPlugin(),
        stress=stress,
    )
    # Expected state describes the received evidence, including a mistaken
    # upstream finding. No expected action, score or evaluator truth is used.
    assert trace["decision"]["receiver"]["active_incident"] is active


def test_delayed_receipts_resolve_to_the_saved_upstream_receipt_clocks(control_seed):
    episode = make_episode(control_seed, "app_repeat_mature", 0)
    source = run_episode(episode, "sender", (3, None), stress="incident_delayed_24h")["public_source"]
    audits = {event["audit_reference"]: event for event in source["source_events"] if "audit_reference" in event}
    for reference, case in source["feedback_records"]["case_revisions"].items():
        event = audits[reference]
        assert event["related_payment_id"] == case["payment_id"]
        assert event.get("first_observed_at", event["at"]) == case["first_observed_at"]
        assert event.get("decision_available_at", event["at"]) == case["decision_available_at"]
    for report in source["feedback_records"]["reports"].values():
        receipt = next(
            event
            for event in source["source_events"]
            if event["kind"] == "receipt" and event["related_payment_id"] == report["payment_id"]
        )
        assert receipt.get("first_observed_at", receipt["at"]) == report["first_observed_at"]


def test_stress_correction_has_its_own_saved_upstream_event(control_seed):
    episode = make_episode(control_seed, "app_repeat_mature", 0)
    source = run_episode(episode, "sender", (3, None), stress="retracted_before_decision")["public_source"]
    correction = next(case for case in source["feedback_records"]["case_revisions"].values() if case["revision"] == 2)
    event = next(
        (event for event in source["source_events"] if event.get("audit_reference") == correction["audit_reference"]),
        None,
    )
    assert event is not None, "a derived correction receipt must resolve to its independent source event"
    assert event["related_payment_id"] == correction["payment_id"]
    assert event["conclusion"] == correction["conclusion"]
    assert event.get("first_observed_at", event["at"]) == correction["first_observed_at"]


def test_real_plugin_money_references_resolve_exact_payment_account_and_delta(control_seed):
    episode = make_episode(control_seed, "lawful_donation", 0)
    source = run_episode(
        episode, "sender_receiver_incident", (3, None), receiver_plugin=ReceiverInformationPlugin()
    )["public_source"]
    assert source["settlements"]
    for settlement in source["settlements"]:
        proof = settlement["money_proof"]
        records = source["money_records"]
        assert records["ledger"][proof["ledger_debit_ref"]] == [
            settlement["payment_id"], settlement["source"], -settlement["amount_minor"]
        ]
        assert records["ledger"][proof["ledger_credit_ref"]] == [
            settlement["payment_id"], settlement["recipient"], settlement["amount_minor"]
        ]
        assert records["journal"][proof["journal_ref"]] == ["settled", settlement["occurred_at"]]


def test_private_evaluator_and_key_fields_do_not_change_real_plugin_observations(control_seed):
    episode = make_episode(control_seed, "lawful_donation", 0)
    flipped = replace(episode, private=replace(episode.private, unauthorized=True, possesses_key=False))
    original, changed = [
        run_episode(item, "sender_receiver_incident", (3, None), receiver_plugin=ReceiverInformationPlugin())
        for item in (episode, flipped)
    ]
    assert original["decision"] == changed["decision"]
    assert original["public_source"] == changed["public_source"]


def test_corruption_keeps_the_clean_money_inputs_and_sender_observations(control_seed):
    clean = make_episode(control_seed, "lawful_familiar", 0)
    corrupt = make_episode(control_seed, "lawful_familiar", 0, false_qualified=True)
    assert (clean.instruction, clean.accounts, clean.background) == (
        corrupt.instruction, corrupt.accounts, corrupt.background
    )
    original = run_episode(clean, "sender", (3, None))
    changed = run_episode(corrupt, "sender", (3, None), stress="qualified_lawful_corruption_2pct")
    assert original["decision"] == changed["decision"]
    assert original["public_source"]["money_records"] == changed["public_source"]["money_records"]
