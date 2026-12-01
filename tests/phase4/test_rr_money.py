import pytest

from scripts.phase4.rr_core import Instruction
from scripts.phase4.rr_money import FastBank, MoneyError


def test_challenge_reserves_without_credit_then_terminal_horizon_releases():
    bank = FastBank("w", {"s": ("owner", 100000), "r": ("payee", 20000)})
    target = Instruction("w", "p", "s", "r", 12345, 10000000, 50)
    payment = bank.create(target, "independent_challenge", "owner")
    assert payment.state == "awaiting_confirmation"
    assert bank.receipt("p") == {"state": "awaiting_confirmation", "balances": {"s": 100000, "r": 20000},
                                 "reserved": 12345, "ledger_count": 0, "ledger_sum": 0}
    bank.advance(10000000 + 48 * 3600)
    assert bank.receipt("p") == {"state": "expired", "balances": {"s": 100000, "r": 20000},
                                 "reserved": 0, "ledger_count": 0, "ledger_sum": 0}


def test_real_key_proof_settles_once_and_wrong_key_cannot_settle():
    bank = FastBank("w", {"s": ("owner", 100000), "r": ("payee", 20000)})
    target = Instruction("w", "p", "s", "r", 12345, 10000000, 50)
    bank.create(target, "independent_challenge", "owner", policy={"thresholds": [0, None]})
    challenge = bank.options("p", "owner", wall_at=0)
    with pytest.raises(MoneyError, match="proof_rejected"):
        bank.complete("p", "owner", bank.actor_assertion(challenge, possesses_key=False), wall_at=1, now=10000002)
    assert bank.receipt("p")["ledger_count"] == 0
    proof = bank.actor_assertion(challenge, possesses_key=True)
    bank.complete("p", "owner", proof, wall_at=2, now=10000003)
    assert bank.receipt("p") == {"state": "settled", "balances": {"s": 87655, "r": 32345},
                                 "reserved": 0, "ledger_count": 2, "ledger_sum": 0}
    with pytest.raises(MoneyError):
        bank.complete("p", "owner", proof, wall_at=3, now=10000004)


@pytest.mark.parametrize("kwargs", [{"origin": "http://evil.invalid"}, {"rp": "evil.invalid"}, {"flags": 1}, {"flags": 4}])
def test_origin_rp_up_uv_fail_without_money(kwargs):
    bank = FastBank("w", {"s": ("o", 100000), "r": ("p", 20000)})
    bank.create(Instruction("w", "p", "s", "r", 12345, 10000000, 50), "independent_challenge", "o")
    challenge = bank.options("p", "o", wall_at=0)
    with pytest.raises(MoneyError):
        bank.complete("p", "o", bank.actor_assertion(challenge, possesses_key=True, **kwargs), wall_at=1, now=10000001)
    assert bank.receipt("p")["ledger_count"] == 0


def test_bound_policy_expiry_ownership_generic_bypass_and_cancellation():
    bank = FastBank("w", {"s": ("o", 100000), "r": ("p", 20000)})
    payment = bank.create(Instruction("w", "p", "s", "r", 12345, 10000000, 50),
                          "independent_challenge", "o", policy={"thresholds": [0, None]})
    challenge = bank.options("p", "o", wall_at=0)
    payload = bank.actor_assertion(challenge, possesses_key=True)
    with pytest.raises(MoneyError):
        bank.complete("p", "intruder", payload, wall_at=1, now=10000001)
    with pytest.raises(MoneyError):
        bank.confirm("p", "o", 10000001)
    payment.policy["thresholds"] = [1, None]
    with pytest.raises(MoneyError, match="binding_mismatch"):
        bank.complete("p", "o", payload, wall_at=1, now=10000001)
    payment.policy["thresholds"] = [0, None]
    with pytest.raises(MoneyError, match="expired"):
        bank.complete("p", "o", payload, wall_at=120, now=10000001)
    bank.cancel("p", "o", 10000002)
    assert bank.receipt("p")["reserved"] == 0
    assert bank.receipt("p")["ledger_count"] == 0


def test_allow_decline_legacy_and_idempotency():
    for action, expected in (("allow", "settled"), ("final_decline", "declined"), ("legacy_confirm", "settled")):
        bank = FastBank("w", {"s": ("o", 100000), "r": ("p", 20000)})
        item = Instruction("w", "p", "s", "r", 12345, 10000000, 50)
        payment = bank.create(item, action, "o")
        assert bank.create(item, action, "o") is payment
        if action == "legacy_confirm":
            bank.confirm("p", "o", 10000002)
            bank.confirm("p", "o", 10000003)
        receipt = bank.receipt("p")
        assert receipt["state"] == expected
        assert receipt["reserved"] == 0
        assert receipt["ledger_count"] == (2 if expected == "settled" else 0)
        assert receipt["balances"] == ({"s": 87655, "r": 32345} if expected == "settled" else {"s": 100000, "r": 20000})


def test_idempotent_retry_after_funds_spent_returns_the_original():
    bank = FastBank("w", {"s": ("o", 15000), "r": ("p", 20000)})
    item = Instruction("w", "p", "s", "r", 12345, 10000000, 50)
    original = bank.create(item, "allow", "o")
    assert bank.create(item, "allow", "o") is original
    assert bank.receipt("p")["ledger_count"] == 2
