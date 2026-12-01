from scripts.phase4.rr_metrics import a_gate, aggregate, select_sender, verify_support
from scripts.phase4.rr_run import run_episode
from scripts.phase4.rr_world import REGISTRATION, STRESSES, generate_seed, make_episode


def test_selector_preserves_safe_all_policy_even_when_burden_gate_fails():
    episodes = [make_episode(1, "lawful_familiar", 0), make_episode(1, "ato_observation_mimic_no_key", 0)]
    all_rows = aggregate([run_episode(e, "challenge_all") for e in episodes])
    selective = aggregate([run_episode(e, "sender", (1, None)) for e in episodes])
    baseline = dict.fromkeys(STRESSES, all_rows)
    candidates = [((0, None), dict.fromkeys(STRESSES, all_rows)), ((1, None), dict.fromkeys(STRESSES, selective))]
    selected = select_sender(candidates, baseline)
    assert selected["selected_thresholds"] == [0, None]
    assert selected["candidate_logs"][0]["eligible"] is True
    assert selected["candidate_logs"][1]["eligible"] is False
    assert a_gate(candidates[0][1], baseline)["status"] == "FAIL"
    assert select_sender(candidates[1:], baseline)["status"] == "INSUFFICIENT_BASELINE_B_NOT_EXECUTED"


def test_declared_allocation_and_noise_support_before_scores():
    episodes = [e for seed in REGISTRATION["splits"]["development_seeds"] for e in generate_seed(seed)]
    assert verify_support(episodes) == {"status": "SUPPORTED", "split": "development", "seeds": 6, "episodes": 1440}
    for seed in REGISTRATION["splits"]["development_seeds"]:
        assert sum(bool(e.corruption_incidents) for e in episodes if e.seed == seed) == 3
