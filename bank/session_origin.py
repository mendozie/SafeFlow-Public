"""Bind authenticated sessions to a second, origin-scoped browser credential."""

import hashlib
import re
from hmac import compare_digest

from django.conf import settings
from django.contrib.auth import SESSION_KEY
from django.contrib.sessions.middleware import SessionMiddleware
from django.http import JsonResponse

BINDING = "_safeflow_origin"


def origin_digest(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{64}", value):
        return None
    return hashlib.sha256(value.encode("ascii")).hexdigest()


class OriginSessionMiddleware(SessionMiddleware):
    def process_request(self, request):
        super().process_request(request)
        digest = origin_digest(request.headers.get("X-SafeFlow-Origin-Key"))
        request.safeflow_origin_digest = digest
        if settings.SESSION_COOKIE_NAME in request.COOKIES and SESSION_KEY in request.session:
            bound = request.session.get(BINDING)
            if not digest or not isinstance(bound, str) or not compare_digest(bound, digest):
                # Ignore the other origin's cookie without deleting its server-side session.
                request.session = self.SessionStore()
                request.COOKIES.pop(settings.SESSION_COOKIE_NAME, None)
        if request.method == "POST" and request.path_info in ("/api/login/", "/api/register/") and not digest:
            return JsonResponse({"error": "origin_key_required"}, status=400)
        return None

    def process_response(self, request, response):
        if hasattr(request, "session") and request.session.modified and SESSION_KEY in request.session:
            digest = getattr(request, "safeflow_origin_digest", None)
            if not digest:
                request.session.flush()
                response = JsonResponse({"error": "origin_key_required"}, status=400)
            elif request.session.get(BINDING) != digest:
                request.session[BINDING] = digest
        return super().process_response(request, response)
