"""Exercise the browser session boundary with an in-memory synthetic identity."""

from django.contrib.auth import SESSION_KEY
from django.http import JsonResponse
from django.test import Client, SimpleTestCase, override_settings
from django.urls import path


def sign_in(request):
    request.session[SESSION_KEY] = "test-user"
    return JsonResponse({"ok": True})


def identity(request):
    return JsonResponse({"user": request.session.get(SESSION_KEY)})


urlpatterns = [path("api/login/", sign_in), path("api/session/", identity)]


@override_settings(ROOT_URLCONF=__name__, SESSION_ENGINE="django.contrib.sessions.backends.signed_cookies")
class OriginSessionTests(SimpleTestCase):
    def test_only_the_origin_that_opened_the_session_can_resume_it(self):
        browser = Client(headers={"X-SafeFlow-Origin-Key": "a" * 64})
        self.assertEqual(browser.post("/api/login/").status_code, 200)
        self.assertEqual(browser.get("/api/session/").json()["user"], "test-user")
        for headers in ({}, {"X-SafeFlow-Origin-Key": "b" * 64}):
            with self.subTest(headers=bool(headers)):
                other = Client(headers=headers)
                other.cookies = browser.cookies.copy()
                self.assertIsNone(other.get("/api/session/").json()["user"])
        self.assertEqual(browser.get("/api/session/").json()["user"], "test-user")

    def test_login_needs_a_well_formed_origin_key(self):
        for value in ("", "short", "x" * 64):
            with self.subTest(length=len(value)):
                self.assertEqual(Client(headers={"X-SafeFlow-Origin-Key": value}).post("/api/login/").status_code, 400)

    def test_a_legacy_authenticated_session_cannot_be_claimed_by_a_new_origin(self):
        from django.contrib.sessions.backends.signed_cookies import SessionStore

        legacy = SessionStore()
        legacy[SESSION_KEY] = "test-user"
        legacy.save()
        self.client.cookies["sessionid"] = legacy.session_key
        self.assertIsNone(self.client.get("/api/session/", HTTP_X_SAFEFLOW_ORIGIN_KEY="a" * 64).json()["user"])
