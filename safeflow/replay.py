"""Independent exact-integer validation of the sequential all-allow world."""

from safeflow.contracts import ObservedEvent


def validate_replay(events, world):
    """Raise ValueError for an invalid world or stream, without mutating either."""
    if world.get("world_version") != "world.v2" or not world.get("accounts"):
        raise ValueError("unsupported or empty world")
    client_ids = [client["client_id"] for client in world["clients"]]
    if len(set(client_ids)) != len(client_ids):
        raise ValueError("duplicate client")
    accounts = {account["account_id"]: account for account in world["accounts"]}
    if len(accounts) != len(world["accounts"]):
        raise ValueError("duplicate account")
    for account in accounts.values():
        if account["client_id"] not in client_ids or account["currency"] != "RUB":
            raise ValueError("unknown owner or unsupported currency")
        balance = account["initial_balance_minor"]
        if type(balance) is not int or balance < 0:
            raise ValueError("initial balance must be a nonnegative integer")
    balances = {key: account["initial_balance_minor"] for key, account in accounts.items()}
    initial_total = sum(balances.values())
    count = 0
    seen, last = set(), None
    for event in events:
        # Revalidate model_copy inputs as well as persisted/imported events.
        event = ObservedEvent.model_validate(event.model_dump() if isinstance(event, ObservedEvent) else event)
        key = (event.occurred_at, event.event_seq)
        if str(event.stream_id) != world["stream_id"]:
            raise ValueError("stream differs from world")
        if event.event_id in seen:
            raise ValueError("duplicate event")
        if last is not None and (key <= last or event.event_seq <= last[1]):
            raise ValueError("unordered stream")
        source, target = str(event.source_account_id), str(event.target_account_id)
        if source not in accounts or target not in accounts:
            raise ValueError("unknown account")
        same_owner = accounts[source]["client_id"] == accounts[target]["client_id"]
        if event.transfer_kind != ("own" if same_owner else "peer"):
            raise ValueError("transfer kind contradicts account ownership")
        if balances[source] < event.money.minor:
            raise ValueError(f"insufficient balance at event {event.event_id}")
        pair_before = balances[source] + balances[target]
        balances[source] -= event.money.minor
        balances[target] += event.money.minor
        if balances[source] + balances[target] != pair_before:
            raise ValueError("unbalanced ledger pair")
        count += 1
        seen.add(event.event_id)
        last = key
    return {
        "valid": True,
        "semantics": "sequential_all_allow",
        "events_checked": count,
        "initial_total_minor": initial_total,
        "final_total_minor": sum(balances.values()),
        "final_balances": balances,
        "ledger_pairs_checked": count,
    }
