"""Prototype-only URLs, deliberately absent from the default product URLconf."""

from pathlib import Path

from django.http import HttpResponse
from django.urls import path
from rest_framework.decorators import api_view
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from bank.authorization import complete, enroll, enrollment_options, options
from bank.services import payment_data
from bank.urls import accounts, cancel, confirm, detail, login, logout, recipients, session, transfers


@api_view(["POST"])
def authorization_options(request, payment_id):
    return Response(options(request.user, payment_id))


@api_view(["POST"])
def authorize(request, payment_id):
    return Response(payment_data(complete(request.user, payment_id, request.data)))


@api_view(["POST"])
def enrollment_begin(request):
    if not isinstance(request.data, dict) or set(request.data) != {"token"}:
        raise ValidationError("enrollment_token_object_required")
    return Response(enrollment_options(request.user, request.data.get("token")))


@api_view(["POST"])
def enrollment_complete(request):
    if not isinstance(request.data, dict) or set(request.data) != {"token", "credential"}:
        raise ValidationError("enrollment_credential_object_required")
    return Response(enroll(request.user, request.data.get("token"), request.data.get("credential")), status=201)


def demo_page(request):
    response = HttpResponse(Path(__file__).with_name("authorization_demo.html").read_text(encoding="utf-8"))
    response["Cache-Control"] = "no-store"
    response["X-Frame-Options"] = "DENY"
    return response


urlpatterns = [
    path("", demo_page),
    path("api/transfers/", transfers),
    path("api/accounts/", accounts),
    path("api/transfers/<uuid:payment_id>/confirm/", confirm),
    path("api/transfers/<uuid:payment_id>/cancel/", cancel),
    path("api/transfers/<uuid:payment_id>/", detail),
    path("api/recipients/", recipients),
    path("api/session/", session),
    path("api/login/", login),
    path("api/logout/", logout),
    path("api/transfers/<uuid:payment_id>/authorization/options/", authorization_options),
    path("api/transfers/<uuid:payment_id>/authorization/", authorize),
    path("api/authorization/enrollment/options/", enrollment_begin),
    path("api/authorization/enrollment/", enrollment_complete),
]
