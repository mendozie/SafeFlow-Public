"""Stable owner-scoped history across concurrent new laboratory runs."""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from bank.models import ReplayRun


class LabRunHistoryTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("history-owner")
        self.user.groups.add(Group.objects.create(name="researcher"))
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_history_cursor_keeps_ties_and_new_insertions_stable(self):
        stamp = timezone.now()
        runs = [
            ReplayRun(owner=self.user, idempotency_key=f"history-{index}", config={}, created_at=stamp)
            for index in range(105)
        ]
        ReplayRun.objects.bulk_create(runs)
        foreign = get_user_model().objects.create_user("history-foreign")
        ReplayRun.objects.create(owner=foreign, idempotency_key="foreign", config={}, created_at=stamp)

        first = self.client.get("/api/lab/runs/")
        self.assertEqual(first.status_code, 200, first.content)
        self.assertIsInstance(first.data, list)
        self.assertEqual(len(first.data), 100)
        self.assertEqual(first["X-Lab-Total"], "105")
        self.assertEqual(
            [entry["id"] for entry in first.data],
            sorted((str(run.pk) for run in runs), reverse=True)[:100],
        )
        cursor = first["X-Lab-Next-Cursor"]
        self.assertTrue(cursor)

        newest = ReplayRun.objects.create(owner=self.user, idempotency_key="newest", config={})
        second = self.client.get(f"/api/lab/runs/?cursor={cursor}")
        self.assertEqual(second.status_code, 200, second.content)
        self.assertEqual(len(second.data), 5)
        self.assertEqual(second["X-Lab-Total"], "106")
        self.assertNotIn("X-Lab-Next-Cursor", second)
        ids = [entry["id"] for entry in first.data + second.data]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(set(ids), {str(run.pk) for run in runs})
        self.assertNotIn(str(newest.pk), ids)

    def test_invalid_cursor_and_limit_are_rejected(self):
        self.assertEqual(self.client.get("/api/lab/runs/?cursor=bad").status_code, 400)
        self.assertEqual(self.client.get("/api/lab/runs/?limit=101").status_code, 400)

    def test_legacy_null_creation_time_is_reachable_after_dated_runs(self):
        dated = ReplayRun.objects.create(owner=self.user, idempotency_key="dated", config={})
        legacy = ReplayRun.objects.create(owner=self.user, idempotency_key="undated", config={}, created_at=None)
        first = self.client.get("/api/lab/runs/?limit=1")
        self.assertEqual([run["id"] for run in first.data], [str(dated.pk)])
        second = self.client.get(f"/api/lab/runs/?cursor={first['X-Lab-Next-Cursor']}&limit=1")
        self.assertEqual([run["id"] for run in second.data], [str(legacy.pk)])
        self.assertNotIn("X-Lab-Next-Cursor", second)
