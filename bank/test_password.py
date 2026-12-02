from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase

from bank.origin_test_client import OriginAPIClient as APIClient


class PasswordTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("password-user", password="Prior-secret-27491")

    def browser(self):
        client = APIClient(enforce_csrf_checks=True)
        client.get("/api/session/")
        response = client.post(
            "/api/login/",
            {"username": self.user.username, "password": "Prior-secret-27491"},
            format="json",
            HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value,
        )
        self.assertEqual(response.status_code, 200)
        return client

    def test_password_change_rotates_current_session_and_revokes_other(self):
        current, other = self.browser(), self.browser()
        prior_key = current.cookies["sessionid"].value
        response = current.post(
            "/api/password/",
            {
                "current_password": "Prior-secret-27491",
                "new_password": "Next-secret-58362",
                "confirm_password": "Next-secret-58362",
            },
            format="json",
            HTTP_X_CSRFTOKEN=current.cookies["csrftoken"].value,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, {"detail": "password_changed"})
        self.assertNotEqual(current.cookies["sessionid"].value, prior_key)
        self.assertTrue(current.get("/api/session/").json()["authenticated"])
        self.assertFalse(other.get("/api/session/").json()["authenticated"])
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("Next-secret-58362"))
        self.assertFalse(self.user.check_password("Prior-secret-27491"))

    def test_invalid_password_changes_leave_sessions_and_credentials_unchanged(self):
        current = self.browser()
        body = {
            "current_password": "Prior-secret-27491",
            "new_password": "Next-secret-58362",
            "confirm_password": "Next-secret-58362",
        }
        self.assertEqual(APIClient().post("/api/password/", body, format="json").status_code, 403)
        self.assertEqual(current.post("/api/password/", body, format="json").status_code, 403)
        invalid = [
            [],
            {**body, "current_password": "wrong"},
            {**body, "confirm_password": "different"},
            {**body, "new_password": 123},
            {**body, "extra": "field"},
        ]
        for weak in ("short", "Abc!9287x", "123456789", "password", "password-user"):
            invalid.append({**body, "new_password": weak, "confirm_password": weak})
        for payload in invalid:
            response = current.post(
                "/api/password/", payload, format="json", HTTP_X_CSRFTOKEN=current.cookies["csrftoken"].value
            )
            self.assertEqual(response.status_code, 400, payload)
            self.assertIsInstance(response.data["detail"], str)
            if isinstance(payload, dict) and payload.get("new_password") == "short":
                self.assertIn("пароль", response.data["detail"].lower())
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("Prior-secret-27491"))
        self.assertTrue(current.get("/api/session/").json()["authenticated"])

    def test_old_tab_actor_header_rejects_new_session_identity(self):
        client = self.browser()
        old_actor = str(self.user.pk)
        next_user = get_user_model().objects.create_user("next-user", password="Next-user-secret-59273")
        self.assertTrue(client.login(username=next_user.username, password="Next-user-secret-59273"))
        self.assertEqual(client.get("/api/session/").json()["user"]["id"], next_user.pk)
        stale = client.get("/api/accounts/", HTTP_X_SAFEFLOW_ACTOR=old_actor)
        self.assertEqual(stale.status_code, 409, stale.data)
        self.assertEqual(stale.data["detail"], "session_actor_changed")
        self.assertEqual(client.get("/api/accounts/", HTTP_X_SAFEFLOW_ACTOR=str(next_user.pk)).status_code, 200)

    def test_session_exposes_only_server_assigned_or_owned_spaces(self):
        self.user.groups.add(Group.objects.get_or_create(name="analyst")[0])
        client = self.browser()
        self.assertEqual(client.get("/api/session/").json()["user"]["roles"], ["analyst"])
