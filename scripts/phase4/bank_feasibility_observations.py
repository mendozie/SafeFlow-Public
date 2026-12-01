"""Pure public-plan observation adapter for the bounded feasibility study."""

from copy import deepcopy

PLAN_FIELDS = frozenset(
    {
        "owner_id",
        "cash_account_id",
        "credit_account_id",
        "start_at",
        "initial_cash_minor",
        "credit_limit_minor",
        "initial_known_recipients",
        "events",
    }
)
EVENT_FIELDS = frozenset(
    {
        "kind",
        "instruction_id",
        "at",
        "amount_minor",
        "account_id",
        "operation_kind",
        "recipient_id",
        "device_changed",
        "response",
        "response_delay",
        "completion_delay_seconds",
        "terminal",
        "assessed",
        "inflow_type",
        "source_missing",
        "limit_minor",
        "draw",
    }
)


def manual_observation_plan(plan):
    """Remove unrecorded familiarity/device signals, retaining the public timeline.

    This is an observation intervention, not proof of native API parity. Private
    scenario/phase/label metadata must remain outside this input entirely.
    """
    if not isinstance(plan, dict) or set(plan) - PLAN_FIELDS:
        raise ValueError("nonpublic_plan_field")
    for event in plan["events"]:
        if not isinstance(event, dict) or set(event) - EVENT_FIELDS:
            raise ValueError("nonpublic_event_field")
    observed = deepcopy(plan)
    observed["initial_known_recipients"] = []
    for event in observed["events"]:
        if event["kind"] == "attempt":
            event["device_changed"] = None
    return observed
