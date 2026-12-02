"""Django clients representing one browser origin per instance."""

from secrets import token_hex

from django.test import Client
from rest_framework.test import APIClient

from bank.session_origin import BINDING, origin_digest


class _OriginClientMixin:
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("HTTP_X_SAFEFLOW_ORIGIN_KEY", token_hex(32))
        super().__init__(*args, **kwargs)

    def _login(self, user, backend=None):
        # Django's login()/force_login() create sessions outside request/response middleware.
        super()._login(user, backend)
        session = self.session
        session[BINDING] = origin_digest(self.defaults["HTTP_X_SAFEFLOW_ORIGIN_KEY"])
        session.save()


class OriginClient(_OriginClientMixin, Client):
    pass


class OriginAPIClient(_OriginClientMixin, APIClient):
    pass
