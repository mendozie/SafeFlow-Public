"""Supplemental diagnostics computed only after detector outputs are frozen."""

from safeflow.contracts import ObservedEvent, Truth


def supplemental_metrics(events: list[ObservedEvent], truth: list[Truth], decisions: list[dict]) -> dict:
    """Summarize attempts; flagged amounts are not prevented financial losses."""
    events = [ObservedEvent.model_validate(event) for event in events]
    truth = [Truth.model_validate(target) for target in truth]
    seen = set()
    for event, target, decision in zip(events, truth, decisions, strict=True):
        if (
            event.event_id in seen
            or event.event_id != target.event_id
            or str(event.event_id) != str(decision.get("event_id"))
        ):
            raise ValueError("unique aligned event, truth and decision IDs required")
        if type(decision.get("flagged")) is not bool:
            raise ValueError("decision flagged must be a strict boolean")
        seen.add(event.event_id)
    fraud_amount = sum(e.money.minor for e, t in zip(events, truth, strict=True) if t.is_fraud)
    flagged_amount = sum(
        e.money.minor for e, t, d in zip(events, truth, decisions, strict=True) if t.is_fraud and d["flagged"]
    )
    legitimate = sum(not t.is_fraud for t in truth)
    false_alerts = sum(not t.is_fraud and d["flagged"] for t, d in zip(truth, decisions, strict=True))
    episodes = {t.episode_id for t in truth if t.is_fraud}
    flagged_episodes = {t.episode_id for t, d in zip(truth, decisions, strict=True) if t.is_fraud and d["flagged"]}
    scenarios = {}
    for scenario in ("ato", "social_engineering"):
        flags = [d["flagged"] for t, d in zip(truth, decisions, strict=True) if t.is_fraud and t.scenario == scenario]
        scenarios[scenario] = {
            "fraud_rows": len(flags),
            "flagged_fraud_rows": sum(flags),
            "recall": sum(flags) / len(flags) if flags else None,
        }
    kinds = {}
    for kind in sorted({t.legitimate_kind or "unspecified" for t in truth if not t.is_fraud}):
        flags = [
            d["flagged"]
            for t, d in zip(truth, decisions, strict=True)
            if not t.is_fraud and (t.legitimate_kind or "unspecified") == kind
        ]
        kinds[kind] = {
            "legitimate_rows": len(flags),
            "false_alerts": sum(flags),
            "false_positive_rate": sum(flags) / len(flags),
        }
    slices = {}
    for signal in ("recipient_new", "device_changed", "any_unknown"):
        counts = [[0, 0], [0, 0]]
        for event, target, decision in zip(events, truth, decisions, strict=True):
            unknown = (
                (event.recipient_new is None or event.device_changed is None)
                if signal == "any_unknown"
                else getattr(event, signal) is None
            )
            if unknown:
                counts[int(target.is_fraud)][int(decision["flagged"])] += 1
        tn, fp = counts[0]
        fn, tp = counts[1]
        slices[signal] = {
            "rows": tn + fp + fn + tp,
            "fraud_rows": tp + fn,
            "legitimate_rows": tn + fp,
            "confusion_matrix": counts,
            "recall": tp / (tp + fn) if tp + fn else None,
            "false_positive_rate": fp / (tn + fp) if tn + fp else None,
        }
    return {
        "fraud_amount_recall": flagged_amount / fraud_amount if fraud_amount else None,
        "flagged_fraud_amount_minor": str(flagged_amount),
        "fraud_amount_minor": str(fraud_amount),
        "false_alerts": false_alerts,
        "legitimate_rows": legitimate,
        "false_alerts_per_1000_legitimate": 1000 * false_alerts / legitimate if legitimate else None,
        "fraud_episodes": len(episodes),
        "flagged_fraud_episodes": len(flagged_episodes),
        "fraud_episode_recall": len(flagged_episodes) / len(episodes) if episodes else None,
        "by_fraud_scenario": scenarios,
        "by_legitimate_kind": kinds,
        "unknown_signal_slices": slices,
    }
