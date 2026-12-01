from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from rest_framework.test import APIClient


class ReplayTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("researcher-test")
        self.user.groups.add(Group.objects.create(name="researcher"))
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_replay_request_is_durable_and_idempotent(self):
        body = {
            "idempotency_key": "run1",
            "n": 10,
            "seed": 42,
            "fraud_ratio": "0.1",
            "duration_days": 3,
            "clients": 3,
            "mode": "analytical",
            "pace_per_second": 10,
            "artifact_id": None,
        }
        first = self.client.post("/api/lab/runs/", body, format="json")
        self.assertEqual(first.status_code, 201, first.content)
        second = self.client.post("/api/lab/runs/", body, format="json")
        self.assertEqual(second.status_code, 200)
        self.assertEqual(first.data["id"], second.data["id"])
        self.assertEqual(self.client.post("/api/lab/runs/", body | {"seed": 43}, format="json").status_code, 409)

    def test_analytical_replay_preserves_money_and_saves_real_metrics(self):
        from bank.models import Account, ReplayRun
        from bank.replay_service import replay_step

        body = {
            "idempotency_key": "analytical",
            "n": 10,
            "seed": 42,
            "fraud_ratio": "0.1",
            "duration_days": 3,
            "clients": 3,
            "mode": "analytical",
            "pace_per_second": 10,
            "artifact_id": None,
        }
        run_id = self.client.post("/api/lab/runs/", body, format="json").data["id"]
        for _ in range(11):
            replay_step(run_id, schedule=False)
        run = ReplayRun.objects.get(pk=run_id)
        self.assertEqual(run.state, "succeeded")
        self.assertEqual(run.position, 10)
        self.assertEqual(Account.objects.count(), 0)
        self.assertEqual(run.metrics["rules"]["rows"], 10)
        self.assertEqual(run.metrics["rules"]["fraud_rows"], 1)
        replay_step(run_id, schedule=False)
        self.assertEqual(run.replayresult_set.count(), 10)

    def test_banking_replay_creates_isolated_world_and_repeat_does_not_pay_twice(self):
        from bank.models import Account, Payment, ReplayRun
        from bank.replay_service import replay_step

        body = {
            "idempotency_key": "banking",
            "n": 10,
            "seed": 42,
            "fraud_ratio": "0.1",
            "duration_days": 3,
            "clients": 3,
            "mode": "banking",
            "pace_per_second": 10,
            "artifact_id": None,
        }
        run_id = self.client.post("/api/lab/runs/", body, format="json").data["id"]
        for _ in range(10):
            replay_step(run_id, schedule=False)
        run = ReplayRun.objects.get(pk=run_id)
        self.assertIsNotNone(run.world_id)
        self.assertEqual(Payment.objects.filter(world=run.world).count(), 10)
        self.assertEqual(sum(Account.objects.filter(world=run.world).values_list("balance", flat=True)), 60000000000)
        before = list(Account.objects.filter(world=run.world).order_by("pk").values_list("balance", "reserved"))
        replay_step(run_id, schedule=False)
        self.assertEqual(
            before, list(Account.objects.filter(world=run.world).order_by("pk").values_list("balance", "reserved"))
        )

    def test_pause_resume_and_cancel_preserve_progress(self):
        from bank.models import ReplayRun
        from bank.replay_service import replay_step

        body = {
            "idempotency_key": "pause",
            "n": 10,
            "seed": 42,
            "fraud_ratio": "0.1",
            "duration_days": 3,
            "clients": 3,
            "mode": "analytical",
            "pace_per_second": 10,
            "artifact_id": None,
        }
        run_id = self.client.post("/api/lab/runs/", body, format="json").data["id"]
        replay_step(run_id, schedule=False)
        self.assertEqual(self.client.post(f"/api/lab/runs/{run_id}/pause/", {}, format="json").data["state"], "paused")
        replay_step(run_id, schedule=False)
        self.assertEqual(ReplayRun.objects.get(pk=run_id).position, 1)
        self.client.post(f"/api/lab/runs/{run_id}/resume/", {}, format="json")
        replay_step(run_id, schedule=False)
        self.assertEqual(ReplayRun.objects.get(pk=run_id).position, 2)
        self.client.post(f"/api/lab/runs/{run_id}/cancel/", {}, format="json")
        replay_step(run_id, schedule=False)
        self.assertEqual(ReplayRun.objects.get(pk=run_id).position, 2)

    def test_stale_generation_and_duplicate_position_cannot_advance(self):
        from bank.models import ReplayRun
        from bank.replay_service import replay_step

        body = {
            "idempotency_key": "fence",
            "n": 10,
            "seed": 42,
            "fraud_ratio": "0.1",
            "duration_days": 3,
            "clients": 3,
            "mode": "analytical",
            "pace_per_second": 10,
            "artifact_id": None,
        }
        run_id = self.client.post("/api/lab/runs/", body, format="json").data["id"]
        replay_step(run_id, schedule=False, generation=0, position=0)
        replay_step(run_id, schedule=False, generation=0, position=0)
        self.assertEqual(ReplayRun.objects.get(pk=run_id).position, 1)
        self.client.post(f"/api/lab/runs/{run_id}/pause/", {}, format="json")
        self.client.post(f"/api/lab/runs/{run_id}/resume/", {}, format="json")
        replay_step(run_id, schedule=False, generation=0, position=1)
        self.assertEqual(ReplayRun.objects.get(pk=run_id).position, 1)

    def test_active_banking_world_cannot_be_interleaved_or_rewound(self):
        from bank.models import Account, ReplayRun
        from bank.replay_service import replay_step

        body = {
            "idempotency_key": "exclusive",
            "n": 10,
            "seed": 42,
            "fraud_ratio": "0.1",
            "duration_days": 3,
            "clients": 3,
            "mode": "banking",
            "pace_per_second": 10,
            "artifact_id": None,
        }
        run_id = self.client.post("/api/lab/runs/", body, format="json").data["id"]
        replay_step(run_id, schedule=False)
        run = ReplayRun.objects.get(pk=run_id)
        own = list(Account.objects.filter(world=run.world, owner=self.user))
        self.assertEqual(
            self.client.post(f"/api/worlds/{run.world_id}/advance/", {"seconds": 86400}, format="json").status_code, 409
        )
        response = self.client.post(
            "/api/transfers/",
            {"source": str(own[0].pk), "target": str(own[1].pk), "amount_minor": "1", "idempotency_key": "intrusion"},
            format="json",
        )
        self.assertEqual(response.status_code, 409)

    def test_unavailable_selected_model_fails_instead_of_succeeding_without_it(self):
        from bank.models import ReplayRun
        from bank.tasks import replay_task

        run = ReplayRun.objects.create(
            owner=self.user,
            idempotency_key="broken-model",
            total=2,
            config={
                "n": 2,
                "seed": 42,
                "fraud_ratio": "0.1",
                "duration_days": 3,
                "clients": 3,
                "mode": "analytical",
                "pace_per_second": 10,
                "artifact_id": "unavailable",
            },
        )
        with self.assertRaises(ValueError):
            replay_task(str(run.pk))
        run.refresh_from_db()
        self.assertEqual(run.state, "failed")
        self.assertEqual(run.position, 0)
        self.assertEqual(run.metrics, {})

    def test_hidden_labels_do_not_change_detector_outputs_or_other_world_history(self):
        from bank.models import ReplayRun
        from bank.replay_service import replay_step

        base = {
            "n": 6,
            "seed": 42,
            "fraud_ratio": "0.1",
            "duration_days": 3,
            "clients": 3,
            "mode": "analytical",
            "pace_per_second": 10,
            "artifact_id": None,
        }
        ids = []
        for key in ("clean", "flipped"):
            run_id = self.client.post("/api/lab/runs/", base | {"idempotency_key": key}, format="json").data["id"]
            replay_step(run_id, schedule=False)
            ids.append(run_id)
        changed = ReplayRun.objects.get(pk=ids[1]).replaytruth
        changed.rows = [row | {"is_fraud": not row["is_fraud"]} for row in changed.rows]
        changed.save()
        for _ in range(5):
            for run_id in ids:
                replay_step(run_id, schedule=False)
        outputs = [
            list(ReplayRun.objects.get(pk=i).replayresult_set.order_by("position").values_list("assessment", flat=True))
            for i in ids
        ]
        self.assertEqual(outputs[0], outputs[1])

    def test_research_role_and_artifact_registry_are_enforced(self):
        from bank.models import World

        world = World.objects.create(name="activation")
        self.assertEqual(
            self.client.post(
                f"/api/lab/worlds/{world.pk}/activate/",
                {"mode": "ml", "artifact_id": "arbitrary-path.joblib"},
                format="json",
            ).status_code,
            400,
        )
        self.assertEqual(self.client.get("/api/lab/reports/auth/").status_code, 200)
        ordinary = get_user_model().objects.create_user("ordinary")
        self.client.force_authenticate(ordinary)
        for url in ("/api/lab/", "/api/lab/runs/", "/api/lab/reports/auth/"):
            self.assertEqual(self.client.get(url).status_code, 403)
