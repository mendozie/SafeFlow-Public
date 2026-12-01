import hashlib
import json
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from rest_framework.test import APIClient

from bank.models import ReplayResult, ReplayRun, ReplayTruth, World


class LabAnalysisTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("lab-owner")
        self.user.groups.add(Group.objects.create(name="researcher"))
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def make_run(self, key="left", owner=None, *, role="development", second_amount=600000):
        events = []
        truth = []
        flags = [True, False, False, True]
        labels = [True, False, True, False]
        scenarios = ["ato", "legitimate", "social_engineering", "legitimate"]
        amounts = [100000, second_amount, 200000, 700000]
        source_id, target_id, stream_id = str(uuid4()), str(uuid4()), str(uuid4())
        for index in range(4):
            event_id = str(uuid4())
            events.append(
                {
                    "event_id": event_id,
                    "stream_id": stream_id,
                    "event_seq": index + 1,
                    "source_account_id": source_id,
                    "target_account_id": target_id,
                    "occurred_at": f"2026-01-0{1 + index // 2}T10:00:00+00:00",
                    "money": {"amount_minor": str(amounts[index]), "currency": "RUB"},
                    "recipient_new": index in (0, 3),
                    "device_changed": index == 0,
                }
            )
            truth.append(
                {
                    "event_id": event_id,
                    "is_fraud": labels[index],
                    "observed_label": labels[index],
                    "scenario": scenarios[index],
                    "episode_id": str(uuid4()) if labels[index] else None,
                    "legitimate_kind": "large_transfer" if index == 3 else None,
                }
            )
        raw = json.dumps(events, sort_keys=True).encode()
        run = ReplayRun.objects.create(
            owner=owner or self.user,
            idempotency_key=key,
            state="succeeded",
            total=4,
            position=4,
            config={"n": 4, "seed": 42, "fraud_ratio": "0.5", "mode": "analytical", "artifact_id": None},
            events=events,
            manifest={
                "generator": "generator.v2",
                "events_sha256": hashlib.sha256(raw).hexdigest(),
                "quality_status": "diagnostic_only",
                "data_role": role,
                "world": {"timezone_offset_minutes": 180},
            },
        )
        ReplayTruth.objects.create(run=run, rows=truth)
        for index, event in enumerate(events):
            ReplayResult.objects.create(
                run=run,
                position=index,
                event_id=event["event_id"],
                assessment={
                    "rules": {"rules_version": "rules.v2", "flagged": flags[index], "score": int(flags[index])},
                    "features": {
                        "recipient_new": int(bool(event["recipient_new"])),
                        "device_changed": int(bool(event["device_changed"])),
                        "amount_rub": amounts[index] / 100,
                        "count_1h": 1,
                        "night": 0,
                        "recipient_unknown": 0,
                        "device_unknown": 0,
                    },
                    "model_score": None,
                    "model_flagged": False,
                    "threshold": None,
                    "feasible": False,
                    "features_version": "features.v2",
                },
            )
        return run

    def completed_sandbox(self, run, body, *, format="json"):
        from bank.lab_sandbox_service import execute_sandbox

        queued = self.client.post(f"/api/lab/runs/{run.pk}/sandbox/", body, format=format)
        self.assertEqual(queued.status_code, 202, queued.content)
        self.assertEqual(queued.data["state"], "queued")
        execute_sandbox(queued.data["id"])
        return self.client.get(f"/api/lab/sandbox/{queued.data['id']}/")

    def test_passport_and_filtered_events_use_completed_saved_rows(self):
        run = self.make_run()
        run.config["ato_fraction"] = "0.75"
        run.save(update_fields=["config"])
        passport = self.client.get(f"/api/lab/runs/{run.pk}/passport/")
        self.assertEqual(passport.status_code, 200, passport.content)
        self.assertEqual(passport.data["actual"]["attempts"], 4)
        self.assertEqual(passport.data["actual"]["fraud_attempts"], 2)
        self.assertEqual(passport.data["actual"]["by_scenario"]["ato"], 1)
        self.assertEqual(passport.data["configured"]["fraud_attempts"], 2)
        self.assertEqual(passport.data["configured"]["ato_fraction"], "0.75")
        self.assertEqual(passport.data["checks"]["hash_scope"], "events_only")
        self.assertEqual(passport.data["checks"]["hash_status"], "missing")
        self.assertFalse(passport.data["checks"]["hash_valid"])
        self.assertIn("snapshot_hashes_missing", passport.data["warnings"])
        self.assertEqual(passport.data["actual"]["observed_labels"]["changed_from_truth"], 0)
        rows = self.client.get(f"/api/lab/runs/{run.pk}/events/?scenario=ato&limit=1")
        self.assertEqual(rows.status_code, 200, rows.content)
        self.assertEqual(rows.data["selected"], 1)
        self.assertEqual(rows.data["rows"][0]["truth"]["scenario"], "ato")
        self.assertEqual(rows.data["rows"][0]["event"]["event_id"], run.events[0]["event_id"])

    def test_compare_reports_actual_counts_and_no_unproved_pairing(self):
        left = self.make_run()
        right = self.make_run("right", second_amount=100000)
        right.config["fraud_ratio"] = "0.1"
        right.config["clients"] = 25
        right.config["ato_fraction"] = "0.75"
        right.manifest.pop("data_role")
        right.manifest.update(purpose="educational_probe", fraud_scenario="ato", generator="generator.v2-scenario")
        right.save(update_fields=["config", "manifest"])
        response = self.client.get(f"/api/lab/compare/?left={left.pk}&right={right.pk}")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.data["left"]["amount_minor_total"], 1600000)
        self.assertEqual(response.data["right"]["amount_minor_total"], 1100000)
        self.assertFalse(response.data["paired_events"])
        self.assertEqual(response.data["left"]["days"]["2026-01-01"], 2)
        self.assertIn("same_seed_does_not_prove_event_pairing", response.data["warnings"])
        self.assertIn("different_fraud_ratio", response.data["warnings"])
        self.assertIn("different_clients", response.data["warnings"])
        self.assertIn("different_ato_fraction", response.data["warnings"])
        self.assertIn("different_fraud_scenario", response.data["warnings"])
        self.assertEqual(response.data["right"]["data_role"], "educational_probe")

    def test_compare_groups_days_in_utc_for_offset_timestamps(self):
        run = self.make_run()
        run.events[0]["occurred_at"] = "2026-01-01T23:30:00-05:00"
        run.manifest["events_sha256"] = hashlib.sha256(json.dumps(run.events, sort_keys=True).encode()).hexdigest()
        run.save(update_fields=["events", "manifest"])
        response = self.client.get(f"/api/lab/compare/?left={run.pk}&right={run.pk}")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.data["left"]["days"], {"2026-01-01": 1, "2026-01-02": 3})

    def test_passport_period_and_queue_use_instants_with_mixed_offsets(self):
        run = self.make_run()
        stamps = [
            "2026-01-02T01:00:00+00:00",
            "2026-01-01T23:30:00-05:00",
            "2026-01-02T05:00:00+00:00",
            "2026-01-01T23:59:00-06:00",
        ]
        for event, stamp in zip(run.events, stamps, strict=True):
            event["occurred_at"] = stamp
        run.manifest["events_sha256"] = hashlib.sha256(json.dumps(run.events, sort_keys=True).encode()).hexdigest()
        run.config["artifact_id"] = "offset-model"
        run.save(update_fields=["events", "manifest", "config"])
        for result in run.replayresult_set.all():
            result.assessment.update(model_score=0.5, model_status="ready", artifact_id="offset-model")
            result.assessment["rules"]["flagged"] = True
            result.save(update_fields=["assessment"])
        passport = self.client.get(f"/api/lab/runs/{run.pk}/passport/")
        self.assertEqual(passport.status_code, 200, passport.content)
        self.assertTrue(passport.data["checks"]["structure_valid"])
        self.assertEqual(passport.data["actual"]["period"], {"from": stamps[0], "to": stamps[3]})
        for order in ("arrival", "score"):
            with self.subTest(order=order):
                response = self.client.post(
                    f"/api/lab/runs/{run.pk}/queue/", {"capacity": 4, "order": order}, format="json"
                )
                self.assertEqual(response.status_code, 200, response.content)
                self.assertEqual(response.data["arrived"], 4)
                self.assertEqual(response.data["cutoff"], stamps[3])
                self.assertEqual([row["position"] for row in response.data["rows"]], [0, 1, 2, 3])

    def test_day_filter_includes_final_microseconds_but_not_next_midnight(self):
        run = self.make_run()
        stamps = [
            "2026-01-01T23:59:59.999500+00:00",
            "2026-01-01T23:59:59.999999+00:00",
            "2026-01-02T00:00:00+00:00",
            "2026-01-02T00:00:00.000001+00:00",
        ]
        for event, stamp in zip(run.events, stamps, strict=True):
            event["occurred_at"] = stamp
        run.manifest["events_sha256"] = hashlib.sha256(json.dumps(run.events, sort_keys=True).encode()).hexdigest()
        run.save(update_fields=["events", "manifest"])
        filters = {"from": "2026-01-01T00:00:00.000Z", "to": "2026-01-01T23:59:59.999999Z"}
        response = self.client.get(f"/api/lab/runs/{run.pk}/events/", filters)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual([row["position"] for row in response.data["rows"]], [0, 1])
        compared = self.client.get("/api/lab/compare/", {**filters, "left": str(run.pk), "right": str(run.pk)})
        self.assertEqual(compared.status_code, 200, compared.content)
        self.assertEqual(compared.data["left"]["days"], {"2026-01-01": 2})

    def test_invalid_saved_times_have_no_invented_passport_period(self):
        run = self.make_run()
        for event in run.events:
            event["occurred_at"] = "invalid"
        run.manifest["events_sha256"] = hashlib.sha256(json.dumps(run.events, sort_keys=True).encode()).hexdigest()
        run.save(update_fields=["events", "manifest"])
        response = self.client.get(f"/api/lab/runs/{run.pk}/passport/")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertFalse(response.data["checks"]["structure_valid"])
        self.assertEqual(response.data["checks"]["problem_reasons"]["invalid_event_time"], 4)
        self.assertEqual(response.data["actual"]["period"], {"from": None, "to": None})

    def test_unknown_truth_is_not_reported_as_a_detector_error(self):
        run = self.make_run()
        truth = run.replaytruth
        truth.rows[2]["is_fraud"] = None
        truth.save(update_fields=["rows"])
        response = self.client.get(f"/api/lab/runs/{run.pk}/")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.data["unknown_truth_labels"], 1)
        self.assertEqual([entry["event_id"] for entry in response.data["errors"]], [run.events[3]["event_id"]])

    def test_sandbox_rule_variant_has_hand_worked_counts_and_no_bank_write(self):
        run = self.make_run()
        before = World.objects.count()
        response = self.completed_sandbox(
            run,
            {
                "idempotency_key": "rule-variant",
                "basis": "rules",
                "rules": {"enabled": ["new_recipient_amount.v1"], "amount_threshold_rub": 5000, "velocity_count_1h": 3},
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.data["result"]["original"]["counts"], {"tp": 1, "fp": 1, "fn": 1, "tn": 1})
        self.assertEqual(response.data["result"]["variant"]["counts"], {"tp": 0, "fp": 1, "fn": 2, "tn": 1})
        self.assertEqual(response.data["result"]["changed"]["total"], 1)
        self.assertEqual(response.data["state"], "succeeded")
        self.assertEqual(
            self.client.get(f"/api/lab/sandbox/{response.data['id']}/").data["result"], response.data["result"]
        )
        repeated = self.client.post(
            f"/api/lab/runs/{run.pk}/sandbox/",
            {
                "idempotency_key": "rule-variant",
                "basis": "rules",
                "rules": {"enabled": ["new_recipient_amount.v1"], "amount_threshold_rub": 5000, "velocity_count_1h": 3},
            },
            format="json",
        )
        self.assertEqual(repeated.data["id"], response.data["id"])
        self.assertEqual(repeated.data["created_at"], response.data["created_at"])
        conflict = self.client.post(
            f"/api/lab/runs/{run.pk}/sandbox/",
            {"idempotency_key": "rule-variant", "basis": "rules", "rules": {"enabled": []}},
            format="json",
        )
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(World.objects.count(), before)
        run.refresh_from_db()
        self.assertEqual(run.metrics, {})

    def test_sandbox_rejects_final_data_and_other_owner(self):
        final_run = self.make_run(role="final_test")
        blocked = self.client.post(
            f"/api/lab/runs/{final_run.pk}/sandbox/",
            {"idempotency_key": "blocked", "basis": "rules"},
            format="json",
        )
        self.assertEqual(blocked.status_code, 400)
        self.assertEqual(str(blocked.data[0]), "final_test_tuning_forbidden")
        self.assertEqual(self.client.get(f"/api/lab/runs/{final_run.pk}/sandboxes/").data, [])
        other = get_user_model().objects.create_user("other-lab")
        foreign = self.make_run("foreign", owner=other)
        self.assertEqual(self.client.get(f"/api/lab/runs/{foreign.pk}/passport/").status_code, 404)
        self.assertEqual(self.client.get(f"/api/lab/runs/{foreign.pk}/events/").status_code, 404)

    def test_incomplete_run_and_bad_hash_cannot_appear_as_valid(self):
        run = self.make_run()
        run.state = "failed"
        run.save(update_fields=["state"])
        self.assertEqual(self.client.get(f"/api/lab/runs/{run.pk}/passport/").status_code, 409)
        run.state = "succeeded"
        run.manifest["events_sha256"] = "0" * 64
        run.save(update_fields=["state", "manifest"])
        self.assertEqual(self.client.get(f"/api/lab/runs/{run.pk}/passport/").status_code, 409)

    def test_filters_csv_and_detail_keep_the_same_event_basis(self):
        run = self.make_run()
        query = "amount_min_minor=500000&from=2026-01-02T00:00:00%2B00:00&decision=flagged"
        response = self.client.get(f"/api/lab/runs/{run.pk}/events/?{query}")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.data["selected"], 1)
        event_id = run.events[3]["event_id"]
        self.assertEqual(response.data["rows"][0]["event"]["event_id"], event_id)
        exported = self.client.get(f"/api/lab/runs/{run.pk}/events/?{query}&export=csv")
        self.assertEqual(exported.status_code, 200)
        self.assertEqual(exported["X-Total-Count"], "1")
        self.assertIn(event_id, exported.content.decode())
        self.assertNotIn(run.events[0]["event_id"], exported.content.decode())
        detail = self.client.get(f"/api/lab/runs/{run.pk}/events/{event_id}/")
        self.assertEqual(detail.data["truth"]["legitimate_kind"], "large_transfer")
        self.assertEqual(len(detail.data["context"]["previous"]), 3)
        self.assertEqual(
            self.client.get(f"/api/lab/runs/{run.pk}/events/?amount_min_minor=800000&amount_max_minor=1").status_code,
            400,
        )

    def test_unknown_truth_and_zero_denominators_remain_null(self):
        run = self.make_run()
        truth = run.replaytruth
        truth.rows = [row | {"is_fraud": None} for row in truth.rows]
        truth.save(update_fields=["rows"])
        response = self.client.get(f"/api/lab/compare/?left={run.pk}&right={run.pk}")
        self.assertEqual(response.status_code, 200, response.content)
        metrics = response.data["left"]["metrics"]["rules"]
        self.assertEqual(metrics["unknown_labels"], 4)
        self.assertIsNone(metrics["rates"]["precision"])
        self.assertIsNone(metrics["rates"]["recall"])
        self.assertIsNone(metrics["rates"]["false_positive_rate"])

    def test_passport_separates_observed_label_noise_and_links_invalid_scenario(self):
        run = self.make_run()
        truth = run.replaytruth
        truth.rows[0]["observed_label"] = False
        truth.rows[1]["observed_label"] = None
        truth.rows[2]["scenario"] = "legitimate"
        truth.save(update_fields=["rows"])
        passport = self.client.get(f"/api/lab/runs/{run.pk}/passport/")
        self.assertEqual(passport.status_code, 200, passport.content)
        self.assertEqual(passport.data["actual"]["observed_labels"]["changed_from_truth"], 1)
        self.assertEqual(passport.data["actual"]["observed_labels"]["missing"], 1)
        self.assertFalse(passport.data["checks"]["structure_valid"])
        self.assertEqual(passport.data["problem_events"][0]["event_id"], run.events[2]["event_id"])

    def test_queue_uses_only_arrived_alerts_and_counts_episodes_once(self):
        run = self.make_run()
        cutoff = "2026-01-01T23:59:59+00:00"
        response = self.client.post(
            f"/api/lab/runs/{run.pk}/queue/",
            {"capacity": 20, "order": "arrival", "cutoff": cutoff},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.data["arrived"], 2)
        self.assertEqual(response.data["reviewed"], 1)
        self.assertEqual(response.data["fraud_episodes_found"], 1)
        self.assertEqual(response.data["fraud_episodes_arrived"], 1)
        zero = self.client.post(f"/api/lab/runs/{run.pk}/queue/", {"capacity": 0}, format="json")
        self.assertEqual(zero.data["reviewed"], 0)
        self.assertEqual(zero.data["fraud_episodes_found"], 0)
        self.assertEqual(
            self.client.post(
                f"/api/lab/runs/{run.pk}/queue/", {"capacity": 2, "order": "score"}, format="json"
            ).status_code,
            400,
        )

    def test_episode_and_graph_link_back_to_saved_events_without_graph_truth(self):
        run = self.make_run()
        episode_id = run.replaytruth.rows[0]["episode_id"]
        detail = self.client.get(f"/api/lab/runs/{run.pk}/episodes/{episode_id}/")
        self.assertEqual(detail.status_code, 200, detail.content)
        self.assertEqual([row["event"]["event_id"] for row in detail.data["rows"]], [run.events[0]["event_id"]])
        self.assertEqual(detail.data["prior_observations"], [])
        graph = self.client.get(
            f"/api/lab/runs/{run.pk}/graph/?scenario=legitimate&focus_event={run.events[1]['event_id']}"
        )
        self.assertEqual(graph.status_code, 200, graph.content)
        self.assertEqual(graph.data["selected"], 2)
        self.assertEqual(graph.data["edges"][0]["count"], 2)
        self.assertNotIn("is_fraud", graph.data["edges"][0])
        self.assertEqual(graph.data["omitted_edges"], 0)
        self.assertEqual(self.client.get(f"/api/lab/runs/{run.pk}/graph/").status_code, 400)

    def test_queue_ties_and_repeated_episode_are_deterministic(self):
        run = self.make_run()
        run.config["artifact_id"] = "saved-artifact"
        run.save(update_fields=["config"])
        truth = run.replaytruth
        truth.rows[2]["episode_id"] = truth.rows[0]["episode_id"]
        truth.save(update_fields=["rows"])
        results = list(run.replayresult_set.order_by("position"))
        for index, result in enumerate(results):
            result.assessment["rules"]["flagged"] = index in (0, 2, 3)
            result.assessment["model_score"] = (0.9, 0.1, 0.9, 0.8)[index]
            result.assessment["model_status"] = "ready"
            result.assessment["artifact_id"] = "saved-artifact"
            result.save(update_fields=["assessment"])
        response = self.client.post(f"/api/lab/runs/{run.pk}/queue/", {"capacity": 2, "order": "score"}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual([row["position"] for row in response.data["rows"]], [0, 2])
        self.assertEqual(response.data["reviewed"], 2)
        self.assertEqual(response.data["fraud_episodes_found"], 1)
        self.assertEqual(response.data["fraud_episodes_arrived"], 1)
        self.assertEqual(response.data["usefulness_by_capacity"][2]["fraud_episodes_found"], 1)

    def test_queue_unknown_truth_does_not_count_episode_as_confirmed_fraud(self):
        run = self.make_run()
        truth = run.replaytruth
        truth.rows[0]["is_fraud"] = None
        truth.save(update_fields=["rows"])
        response = self.client.post(
            f"/api/lab/runs/{run.pk}/queue/", {"capacity": 1, "order": "arrival"}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.data["fraud_episodes_found"], 0)
        self.assertEqual(response.data["fraud_episodes_arrived"], 1)
        self.assertEqual(response.data["unknown_episodes_arrived"], 1)
        self.assertEqual(response.data["unknown_episodes_reviewed"], 1)
        self.assertEqual(response.data["usefulness_by_capacity"][1]["fraud_episodes_found"], 0)
        self.assertIn("unknown_episode_truth_excluded", response.data["warnings"])

    def test_saved_score_threshold_stays_hypothetical_when_original_unfeasible(self):
        run = self.make_run()
        run.config["artifact_id"] = "saved-artifact"
        run.save(update_fields=["config"])
        for index, result in enumerate(run.replayresult_set.order_by("position")):
            result.assessment["model_score"] = (0.9, 0.8, 0.4, 0.2)[index]
            result.assessment["model_status"] = "ready"
            result.assessment["artifact_id"] = "saved-artifact"
            result.assessment["model_flagged"] = False
            result.save(update_fields=["assessment"])
        response = self.completed_sandbox(
            run,
            {"idempotency_key": "model-point", "basis": "ml", "threshold": 0.5},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        result = response.data["result"]
        self.assertEqual(result["original"]["counts"], {"tp": 0, "fp": 0, "fn": 2, "tn": 2})
        self.assertEqual(result["variant"]["counts"], {"tp": 1, "fp": 1, "fn": 1, "tn": 1})
        self.assertIsNone(result["original"]["rates"]["precision"])
        self.assertIn("hypothetical_not_bank_activation", result["warnings"])
        self.assertIn(0.5, [point["threshold"] for point in result["threshold_curve"]])
        self.assertTrue({0.0, 1.0}.issubset({point["threshold"] for point in result["threshold_curve"]}))

    def test_saved_sandbox_rejects_reusing_key_after_truth_change(self):
        run = self.make_run()
        body = {"idempotency_key": "frozen-input", "basis": "rules"}
        first = self.client.post(f"/api/lab/runs/{run.pk}/sandbox/", body, format="json")
        self.assertEqual(first.status_code, 202, first.content)
        truth = run.replaytruth
        truth.rows[1]["is_fraud"] = None
        truth.save(update_fields=["rows"])
        repeated = self.client.post(f"/api/lab/runs/{run.pk}/sandbox/", body, format="json")
        self.assertEqual(repeated.status_code, 409, repeated.content)

    def test_signal_outage_recomputes_rules_from_same_events_without_model_reuse(self):
        from safeflow.contracts import ObservedEvent
        from safeflow.features import feature_rows

        run = self.make_run()
        original_features = feature_rows([ObservedEvent.model_validate(event) for event in run.events], 180)
        for result, features in zip(run.replayresult_set.order_by("position"), original_features, strict=True):
            result.assessment["features"] = features
            result.save(update_fields=["assessment"])
        response = self.completed_sandbox(
            run,
            {"idempotency_key": "hide-device", "basis": "rules", "hidden_signals": ["device_changed"]},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.data["result"]["original"]["counts"]["tp"], 1)
        self.assertEqual(response.data["result"]["variant"]["counts"]["tp"], 0)
        self.assertEqual(response.data["result"]["observation_projection"]["masked_signals"], ["device_changed"])
        self.assertEqual(response.data["result"]["by_group"]["unknown_observation"]["variant"]["alerts"], 1)
        run.refresh_from_db()
        self.assertTrue(run.events[0]["device_changed"])
        denied = self.client.post(
            f"/api/lab/runs/{run.pk}/sandbox/",
            {
                "idempotency_key": "hide-device-ml",
                "basis": "ml",
                "threshold": 0.5,
                "hidden_signals": ["device_changed"],
            },
            format="json",
        )
        self.assertEqual(denied.status_code, 400)

    def test_hybrid_threshold_curve_includes_rule_only_alerts(self):
        run = self.make_run()
        run.config["artifact_id"] = "saved-artifact"
        run.save(update_fields=["config"])
        for index, result in enumerate(run.replayresult_set.order_by("position")):
            result.assessment["model_score"] = (0.9, 0.8, 0.4, 0.2)[index]
            result.assessment["model_status"] = "ready"
            result.assessment["artifact_id"] = "saved-artifact"
            result.save(update_fields=["assessment"])
        response = self.completed_sandbox(
            run,
            {"idempotency_key": "hybrid-point", "basis": "hybrid", "threshold": 0.5},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        result = response.data["result"]
        chosen = next(point for point in result["threshold_curve"] if point["threshold"] == 0.5)
        self.assertEqual(chosen["counts"], result["variant"]["counts"])
        self.assertEqual(chosen["counts"], {"tp": 1, "fp": 2, "fn": 1, "tn": 0})

    def test_focused_graph_caps_local_neighborhood_and_discloses_omissions(self):
        from bank.lab_analysis import graph_data

        run = self.make_run()
        source = str(uuid4())
        rows = [
            {
                "position": i,
                "event": {
                    "event_id": str(uuid4()),
                    "source_account_id": source,
                    "target_account_id": str(uuid4()),
                    "money": {"amount_minor": "100"},
                },
            }
            for i in range(250)
        ]
        graph = graph_data(run, rows, rows[0]["event"]["event_id"])
        self.assertEqual(graph["total_nodes"], 251)
        self.assertEqual(graph["total_edges"], 250)
        self.assertLessEqual(len(graph["nodes"]), 100)
        self.assertLessEqual(len(graph["edges"]), 200)
        self.assertEqual(graph["selected"], sum(edge["count"] for edge in graph["edges"]))
        self.assertEqual(graph["omitted_edges"], 250 - len(graph["edges"]))
        self.assertTrue(any(rows[0]["event"]["event_id"] in edge["event_ids"] for edge in graph["edges"]))

    def test_completed_analytical_replay_supports_real_passport_and_signal_projection(self):
        from bank.replay_service import replay_step

        created = self.client.post(
            "/api/lab/runs/",
            {
                "idempotency_key": "real-analysis",
                "n": 10,
                "seed": 42,
                "fraud_ratio": "0.1",
                "duration_days": 3,
                "clients": 3,
                "mode": "analytical",
                "pace_per_second": 10,
                "artifact_id": None,
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.content)
        run_id = created.data["id"]
        for _ in range(10):
            replay_step(run_id, schedule=False)
        passport = self.client.get(f"/api/lab/runs/{run_id}/passport/")
        self.assertEqual(passport.status_code, 200, passport.content)
        self.assertEqual(passport.data["actual"]["attempts"], 10)
        projection = self.completed_sandbox(
            ReplayRun.objects.get(pk=run_id),
            {"idempotency_key": "outage", "basis": "rules", "hidden_signals": ["recipient_new"]},
            format="json",
        )
        self.assertEqual(projection.status_code, 200, projection.content)
        self.assertTrue(projection.data["result"]["observation_projection"]["recomputed_features"])
