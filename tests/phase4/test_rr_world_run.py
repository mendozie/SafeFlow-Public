from dataclasses import replace

from scripts.phase4.rr_run import run_episode
from scripts.phase4.rr_world import episode_from_dict, episode_to_dict, make_episode


def test_saved_inputs_roundtrip_and_actor_private_flip_cannot_change_decision():
    episode = make_episode(1, "lawful_familiar", 0)
    assert episode_from_dict(episode_to_dict(episode)) == episode
    owner = run_episode(episode, "sender", (0, None))
    intruder = run_episode(replace(episode, private=replace(episode.private, unauthorized=True, possesses_key=False)),
                           "sender", (0, None))
    assert owner["decision"] == intruder["decision"]
    assert owner["state"] == "settled"
    assert intruder["state"] == "expired"
    assert intruder["response"]["rejected"] == "independent_credential_proof_rejected"
    assert intruder["money"]["reserved"] == 0


def test_app_owner_signature_does_not_prevent_first_incident():
    episode = make_episode(1, "app_first", 0)
    result = run_episode(episode, "challenge_all")
    assert result["state"] == "settled"
    assert result["response"]["valid_authorization"] is True
    assert result["historical_incident_loss_minor"] == 0


def test_mimic_and_app_lawful_twins_match_features_without_private_truth():
    for lawful, fraud in (("lawful_familiar", "ato_observation_mimic_no_key"), ("lawful_donation", "app_first")):
        a = run_episode(make_episode(1, lawful, 0), "sender", (1, None))
        b = run_episode(make_episode(1, fraud, 0), "sender", (1, None))
        assert a["decision"] == b["decision"]
    assert b["state"] == "settled"


def test_corruption_schedule_is_separate_from_clean_incident_inputs():
    episode = make_episode(1, "lawful_familiar", 0, false_qualified=True)
    assert not episode.incidents
    assert len(episode.corruption_incidents) == 1
    clean = make_episode(1, "lawful_familiar", 0)
    assert episode.background == clean.background
    assert episode.accounts == clean.accounts
    assert episode.instruction == clean.instruction
    assert run_episode(episode, "sender", (1, None))["decision"] == run_episode(clean, "sender", (1, None))["decision"]


def test_public_identifiers_have_no_scenario_or_evaluator_words():
    for cell in ("ato_observation_mimic_no_key", "lawful_familiar", "app_repeat_mature"):
        episode = make_episode(1, cell, 0)
        public_ids = [episode.instruction.world_id, episode.instruction.payment_id, *episode.accounts,
                      *(r.evidence_ref for r in episode.incidents)]
        assert all(not any(word in value for word in ("lawful", "ato_", "app_", cell)) for value in public_ids)


def test_attempt_ingestion_sequence_follows_its_receipt_order():
    episode = make_episode(1, "ato_new_session_no_key", 0)
    clocks = [(r["available_at"], r["ingestion_sequence"]) for r in episode.prior_attempts]
    assert clocks == sorted(clocks)
    assert [r["ingestion_sequence"] for r in episode.prior_attempts] == [120, 121, 122]


def test_incidents_carry_independent_report_and_case_receipts():
    episode = make_episode(1, "lawful_retracted_incident", 0)
    positive, corrected = episode.incidents
    assert positive.owner_report.reported_at < positive.owner_report.first_observed_at < positive.case_revision.decision_available_at
    assert positive.case_revision.before_conclusion is None
    assert corrected.case_revision.before_conclusion == "fraud"
    assert corrected.case_revision.conclusion == "legitimate"
    assert corrected.conclusion == "retracted"
    assert corrected.available_at == corrected.maturity_at
    assert positive.owner_report == corrected.owner_report
    trace = run_episode(episode, "challenge_all")
    for record in trace["public_source"]["settlements"]:
        proof = record["money_proof"]
        ledger = trace["public_source"]["money_records"]["ledger"]
        journal = trace["public_source"]["money_records"]["journal"]
        assert ledger[proof["ledger_debit_ref"]][2] == -record["amount_minor"]
        assert ledger[proof["ledger_credit_ref"]][2] == record["amount_minor"]
        assert journal[proof["journal_ref"]][0] == "settled"


def test_source_qualification_horizon_and_stolen_key_boundary():
    episode = make_episode(1, "ato_observation_mimic_no_key", 0)
    clean = run_episode(episode, "challenge_all")
    stolen = run_episode(episode, "challenge_all", stress="stolen_key_ato")
    assert clean["state"] == "expired"
    assert clean["reserve_seconds"] == 48 * 3600
    assert stolen["state"] == "settled"
    assert stolen["response"]["valid_authorization"] is True


def test_historical_loss_is_independent_of_current_target_truth():
    episode = make_episode(1, "app_repeat_mature", 0)
    original = run_episode(episode, "sender")
    current_lawful = run_episode(replace(episode, private=replace(episode.private, unauthorized=False)), "sender")
    assert original["historical_incident_loss_minor"] > 0
    assert original["historical_incident_loss_minor"] == current_lawful["historical_incident_loss_minor"]


def test_protected_check_rejected_before_any_input_decode(tmp_path):
    import json

    import pytest

    from scripts.phase4.rr_run import run_split
    inputs = tmp_path / "check.inputs.jsonl"
    inputs.write_text("never decode protected labels", encoding="utf-8")
    (tmp_path / "DATA_MANIFEST.json").write_text(json.dumps({"split": "check"}), encoding="utf-8")
    with pytest.raises(ValueError, match="joint-ready"):
        run_split(inputs, tmp_path / "unused.raw.jsonl", arms={"sender": (0, None)})


def test_saved_public_source_payload_hash_is_verified(tmp_path):
    import hashlib
    import json

    import pytest

    from scripts.phase4.rr_money import MoneyError
    from scripts.phase4.rr_run import canonical_json, validate_public_sources
    source = {"amount": 1000}
    row = {"episode_id": "opaque", "stress": "clean", "sha256": hashlib.sha256(canonical_json(source).encode()).hexdigest(),
           "public_source": source}
    path = tmp_path / "public.jsonl"
    path.write_text(json.dumps(row), encoding="utf-8")
    assert validate_public_sources(path)[("opaque", "clean")] == row["sha256"]
    row["public_source"]["amount"] = 99999
    path.write_text(json.dumps(row), encoding="utf-8")
    with pytest.raises(MoneyError, match="payload_mismatch"):
        validate_public_sources(path)


def test_cached_summary_requires_raw_pins_and_exact_reconstruction(tmp_path):
    import hashlib
    import json

    import pytest

    from scripts.phase4.rr_admission import registration_identity
    from scripts.phase4.rr_metrics import aggregate
    from scripts.phase4.rr_run import canonical_json, sha256, verify_saved_run
    trace = run_episode(make_episode(1, "lawful_familiar", 0), "sender")
    public = trace.pop("public_source")
    anchor = {"source_hashes": {"fixture": "fixed"}, "qualification_sha256": "fixed"}
    trace["producer_anchor_sha256"] = hashlib.sha256(canonical_json(anchor).encode()).hexdigest()
    inputs, raw, sources = (tmp_path / name for name in ("inputs", "raw", "sources"))
    inputs.write_text("saved fixture instructions", encoding="utf-8")
    (tmp_path / "DATA_MANIFEST.json").write_text(json.dumps({"split": "control",
        "effective_registration": registration_identity(), "unit_namespace": "opaque_control_seed1"}), encoding="utf-8")
    raw.write_text(canonical_json(trace) + "\n", encoding="utf-8")
    sources.write_text(canonical_json({"episode_id": trace["episode_id"], "stress": "clean",
        "sha256": hashlib.sha256(canonical_json(public).encode()).hexdigest(), "public_source": public}) + "\n", encoding="utf-8")
    summary = {"support": {"status": "SUPPORTED", "split": "control", "seeds": 1, "episodes": 1},
               "input_sha256": sha256(inputs), "raw_sha256": sha256(raw), "public_sources_sha256": sha256(sources),
               "rows": 1, "groups": {"sender/clean": aggregate([trace])}, "producer_anchor": anchor,
               "execution_spec": {"arms": {"sender": [0, None]}, "stresses": ["clean"],
                                  "action_profile": trace["action_profile"]}}
    assert verify_saved_run(summary, inputs, raw, sources) == summary
    with pytest.raises(ValueError, match="producer_or_execution_spec"):
        verify_saved_run(summary, inputs, raw, sources, producer_anchor={"qualification_sha256": "changed"})
    with pytest.raises(ValueError, match="producer_or_execution_spec"):
        verify_saved_run(summary, inputs, raw, sources, arms={"sender": (1, None)})
    summary["groups"]["sender/clean"]["all"]["settled_count"] = 100
    with pytest.raises(ValueError, match="summary_differs_from_raw"):
        verify_saved_run(summary, inputs, raw, sources)
    summary["input_sha256"] = "wrong"
    with pytest.raises(ValueError, match="pin_mismatch"):
        verify_saved_run(summary, inputs, raw, sources)
