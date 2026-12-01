import unittest

from scripts.phase4.event_policy_projector import policy, project


class ProjectorTests(unittest.TestCase):
    def candidate(self):
        return dict(
            owner_id="o",
            account_id="a",
            instruction_id="i",
            at="2026-01-02T12:00:00+03:00",
            sequence=10,
            amount_minor=50000,
            available_minor=100000,
            operation_kind="transfer",
            recipient_id="r",
            recipient_new=True,
            device_changed=False,
        )

    def test_attempt_not_settlement_and_credit_not_income(self):
        c = self.candidate()
        h = [
            dict(
                event_id=str(n),
                owner_id="o",
                account_id="a",
                instruction_id=None,
                at="2026-01-02T11:00:00+03:00",
                sequence=n,
                kind=k,
                amount_minor=100000,
                payload={},
            )
            for n, k in enumerate(["credit_limit_released", "attempt", "reserve"])
        ]
        f = project(h, c)
        self.assertEqual(f["attempt_count_24h"], 1)
        self.assertEqual(f["settled_amount_24h"], 0)
        self.assertEqual(f["cash_inflow_24h"], 0)
        self.assertEqual(f["credit_released_24h"], 100000)
        self.assertEqual(f["amount_to_available"], 0.5)

    def test_future_private_fields_ids_and_other_owner_do_not_leak(self):
        c = self.candidate()
        h = []
        base = project(h, c)
        c["hidden_truth"] = True
        self.assertEqual(base, project(h, c))
        c["owner_id"] = "renamed"
        c["account_id"] = "random"
        c["instruction_id"] = "random"
        self.assertEqual(base, project(h, c))
        h = [
            dict(
                owner_id="other",
                account_id="a",
                at="2026-01-03T12:00:00+03:00",
                sequence=99,
                kind="settle",
                amount_minor=50000,
            )
        ]
        self.assertEqual(base, project(h, c))

    def test_strict_order_and_same_time_sequence(self):
        c = self.candidate()
        e = dict(owner_id="o", account_id="a", at=c["at"], sequence=9, kind="settle", amount_minor=100, payload={})
        self.assertEqual(project([e], c)["settled_amount_24h"], 100)
        e["sequence"] = 10
        self.assertEqual(project([e], c)["settled_amount_24h"], 0)
        with self.assertRaises(ValueError):
            project([dict(e, sequence=8), dict(e, sequence=7)], c)

    def test_unknown_is_not_zero_and_new_recipient_alone_not_hard(self):
        c = self.candidate()
        c["available_minor"] = None
        self.assertIsNone(project([], c)["amount_to_available"])
        self.assertEqual(
            policy(project([], c), {"mode": "rules", "strength": 1, "reaction": "hold"})["action"], "allow"
        )
        f = project([], self.candidate())
        f.update(device_changed=1, amount_to_settled_median=8)
        self.assertEqual(policy(f, {"mode": "rules", "strength": 1, "reaction": "verify"})["max_wait_seconds"], 600)
        self.assertEqual(policy(f, {"mode": "rules", "strength": 1, "reaction": "hold"})["max_wait_seconds"], 86400)


if __name__ == "__main__":
    unittest.main()


class PrefixContractTests(unittest.TestCase):
    def test_timezone_and_reserve_before_window(self):
        c = ProjectorTests().candidate()
        earlier = dict(
            event_id="r",
            owner_id="o",
            account_id="a",
            instruction_id="old",
            at="2025-12-01T12:00:00+03:00",
            sequence=1,
            kind="reserve",
            amount_minor=500,
            payload={},
        )
        f = project([earlier], c)
        self.assertEqual(f["outstanding_reserved_minor"], 500)
        alternate = dict(c, at="2026-01-02T09:00:00+00:00")
        self.assertEqual(f, project([earlier], alternate))
        settled = dict(earlier, at="2026-01-02T10:00:00+03:00", sequence=2, kind="settle")
        self.assertEqual(project([earlier, settled], c)["outstanding_reserved_minor"], 0)
