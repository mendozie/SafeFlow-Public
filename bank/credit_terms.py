"""Predetermined educational offers; pure engine fixtures may use other limits."""

OFFER_LIMIT_MINOR = 10_000_000
INCREASE_OFFERS_MINOR = (15_000_000, 20_000_000, 25_000_000)


def increase_offers(state):
    if state["status"] not in ("active", "frozen") or state["pending_limit"]:
        return []
    return [amount for amount in INCREASE_OFFERS_MINOR if amount > state["limit_minor"]]
