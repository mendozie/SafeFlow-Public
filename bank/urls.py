import json

from django.conf import settings
from django.contrib.auth import authenticate, get_user_model, update_session_auth_hash
from django.contrib.auth import logout as auth_logout
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.urls import path
from django.utils.translation import override as language_override
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from django.views.decorators.http import require_http_methods
from rest_framework import serializers
from rest_framework.decorators import api_view
from rest_framework.response import Response

from bank.analyst import urlpatterns as analyst_urls
from bank.auth_limits import limit_auth_attempts
from bank.b179_explanation import explanation_view
from bank.credit_analyst import urlpatterns as credit_analyst_urls
from bank.credit_api import urlpatterns as credit_urls
from bank.financial_sandbox import urlpatterns as financial_sandbox_urls
from bank.lab import urlpatterns as lab_urls
from bank.lab_detector_series import urlpatterns as detector_series_urls
from bank.lab_generation import urlpatterns as generation_urls
from bank.login_context import capture_request_context, record_password_login
from bank.models import Account, Payment
from bank.registration import RegistrationError, register_client, registration_available
from bank.release_policy import world_write_status
from bank.services import advance_world, create_transfer, payment_data, record_warning, transition
from bank.teaching_examples import teaching_examples


class TransferInput(serializers.Serializer):
    source = serializers.UUIDField()
    target = serializers.UUIDField()
    amount_minor = serializers.RegexField(r"^[1-9][0-9]{0,12}$")
    idempotency_key = serializers.CharField(min_length=1, max_length=80)
    note = serializers.CharField(max_length=280, allow_blank=True, default="")
    retry_of = serializers.UUIDField(required=False)

    def to_internal_value(self, data):
        if not isinstance(data, dict) or set(data) - set(self.fields) or type(data.get("amount_minor")) is not str:
            raise serializers.ValidationError({"request": "unexpected_fields_or_amount_type"})
        return super().to_internal_value(data)


@api_view(["GET", "POST"])
def transfers(request):
    if request.method == "GET":
        payments = Payment.objects.filter(
            Q(source__owner=request.user) | Q(target__owner=request.user, state="settled")
        )
        if source := request.query_params.get("source"):
            source = serializers.UUIDField().run_validation(source)
            account = get_object_or_404(Account, pk=source, owner=request.user)
            payments = payments.filter(Q(source=account) | Q(target=account))
        try:
            offset = int(request.query_params.get("offset", "0"))
            through_seq = int(request.query_params.get("through_seq", account.world.sequence if source else 2**63 - 1))
            if not 0 <= offset <= 1000000 or through_seq < 0:
                raise ValueError()
        except ValueError:
            raise serializers.ValidationError("invalid_pagination")
        payments = payments.filter(event__event_seq__lte=through_seq)
        return Response(
            [
                payment_data(p, request.user)
                for p in payments.order_by("-created_at", "-event__event_seq", "id")[offset : offset + 500]
            ],
            headers={"X-Total-Count": str(payments.count()), "X-Through-Seq": str(through_seq)},
        )
    serializer = TransferInput(data=request.data)
    serializer.is_valid(raise_exception=True)
    body = {key: str(value) for key, value in serializer.validated_data.items()}
    payment, created = create_transfer(request.user, body, request_context=capture_request_context(request))
    return Response(payment_data(payment), status=201 if created else 200)


@api_view(["GET"])
def accounts(request):
    return Response(
        [
            {
                "id": str(a.pk),
                "name": a.name,
                "kind": a.kind,
                "world": str(a.world_id),
                "world_name": a.world.name,
                "world_clock": a.world.clock,
                "balance_minor": str(a.balance),
                "reserved_minor": str(a.reserved),
                "available_minor": str(a.balance - a.reserved),
                **world_write_status(a.world),
            }
            for a in Account.objects.filter(owner=request.user).select_related("world").order_by("id")
        ]
    )


@api_view(["POST"])
def warning(request, payment_id):
    return Response(payment_data(record_warning(request.user, payment_id, request.data)))


@api_view(["POST"])
def confirm(request, payment_id):
    return Response(payment_data(transition(request.user, payment_id, "confirm")))


@api_view(["POST"])
def cancel(request, payment_id):
    return Response(payment_data(transition(request.user, payment_id, "cancel")))


@api_view(["GET"])
def detail(request, payment_id):
    payment = get_object_or_404(
        Payment.objects.filter(Q(source__owner=request.user) | Q(target__owner=request.user, state="settled")),
        pk=payment_id,
    )
    return Response(payment_data(payment, request.user))


@api_view(["GET"])
def recipients(request):
    source_id = serializers.UUIDField().run_validation(request.query_params.get("source"))
    source = get_object_or_404(Account, pk=source_id, owner=request.user)
    return Response(
        [
            {
                "id": str(a.pk),
                "name": a.name,
                "kind": a.kind,
                "owner_name": a.owner.get_full_name() or a.owner.username,
                "owner_username": a.owner.username,
                "own": a.owner_id == request.user.pk,
            }
            for a in Account.objects.filter(Q(owner=request.user) | Q(kind="primary"), world=source.world)
            .exclude(pk=source.pk)
            .select_related("owner")
            .order_by("name")
        ]
    )


@ensure_csrf_cookie
@require_http_methods(["GET"])
def session(request):
    return session_data(request)


def session_data(request):
    user = request.user
    groups = set(user.groups.values_list("name", flat=True)) if user.is_authenticated else set()
    roles = (
        (
            (["client"] if "client" in groups or Account.objects.filter(owner=user).exists() else [])
            + (["analyst"] if "analyst" in groups else [])
            + (["researcher"] if "researcher" in groups else [])
        )
        if user.is_authenticated
        else []
    )
    return JsonResponse(
        {
            "authenticated": user.is_authenticated,
            "registration_available": registration_available(),
            **(
                {"demo_access_path": "/demo-access.json"}
                if getattr(settings, "SAFEFLOW_DEMO_ACCESS_PATH", None) == "/demo-access.json"
                else {}
            ),
            "user": {
                "id": user.pk,
                "username": user.username,
                "roles": roles,
            }
            if user.is_authenticated
            else None,
        }
    )


@csrf_protect
@require_http_methods(["POST"])
def login(request):
    if response := limit_auth_attempts("login", 10, 60):
        return response
    try:
        data = json.loads(request.body)
        username, password = data["username"], data["password"]
        if not isinstance(username, str) or not isinstance(password, str):
            raise ValueError()
    except ValueError, KeyError, TypeError:
        return JsonResponse({"error": "invalid_credentials"}, status=400)
    user = authenticate(request, username=username, password=password)
    if user is None:
        return JsonResponse({"error": "invalid_credentials"}, status=403)
    if not record_password_login(request, user):
        return JsonResponse({"error": "invalid_credentials"}, status=403)
    return session_data(request)


@csrf_protect
@require_http_methods(["POST"])
def register(request):
    if response := limit_auth_attempts("register", 5, 300):
        return response
    if request.user.is_authenticated:
        return JsonResponse({"error": "already_authenticated", "detail": "Сначала выйдите из текущего аккаунта."}, status=409)
    try:
        data = json.loads(request.body)
    except ValueError:
        return JsonResponse({"error": "invalid_registration_request", "detail": "Некорректные данные регистрации."}, status=400)
    try:
        with transaction.atomic():
            user = register_client(data)
            if not record_password_login(request, user):
                raise RegistrationError("registration_failed", "Не удалось завершить регистрацию.", 409)
    except RegistrationError as error:
        return JsonResponse({"error": error.code, "detail": error.detail}, status=error.status)
    response = session_data(request)
    response.status_code = 201
    return response


@csrf_protect
@require_http_methods(["POST"])
def logout(request):
    expected = request.headers.get("X-SafeFlow-Actor")
    if expected is not None and expected != str(request.user.pk):
        return JsonResponse({"error": "session_actor_changed"}, status=409)
    auth_logout(request)
    return session_data(request)


class PasswordInput(serializers.Serializer):
    current_password = serializers.CharField(trim_whitespace=False, max_length=1024)
    new_password = serializers.CharField(trim_whitespace=False, max_length=1024)
    confirm_password = serializers.CharField(trim_whitespace=False, max_length=1024)

    def to_internal_value(self, data):
        if (
            not isinstance(data, dict)
            or set(data) != set(self.fields)
            or any(type(value) is not str for value in data.values())
        ):
            raise serializers.ValidationError({"request": "password_fields_required"})
        return super().to_internal_value(data)


@api_view(["POST"])
def password_change(request):
    serializer = PasswordInput(data=request.data)
    if not serializer.is_valid():
        return Response({"detail": "invalid_password_request"}, status=400)
    data = serializer.validated_data
    if data["new_password"] != data["confirm_password"]:
        raise serializers.ValidationError({"detail": "password_mismatch"})
    with transaction.atomic():
        user = get_user_model().objects.select_for_update().get(pk=request.user.pk)
        if not user.check_password(data["current_password"]):
            raise serializers.ValidationError({"detail": "incorrect_password"})
        try:
            with language_override("ru"):
                validate_password(data["new_password"], user=user)
        except DjangoValidationError as error:
            with language_override("ru"):
                detail = " ".join(error.messages)
            raise serializers.ValidationError({"detail": detail}) from error
        user.set_password(data["new_password"])
        user.save(update_fields=["password"])
        # Rotates the current key; every other session has the old auth hash and
        # is rejected by Django's authentication middleware on its next request.
        update_session_auth_hash(request, user)
    return Response({"detail": "password_changed"})


@api_view(["POST"])
def advance(request, world_id):
    if not isinstance(request.data, dict):
        raise serializers.ValidationError("object_required")
    return Response(advance_world(request.user, world_id, request.data.get("seconds")))


urlpatterns = [
    path("api/transfers/", transfers),
    path("api/accounts/", accounts),
    path("api/transfers/<uuid:payment_id>/confirm/", confirm),
    path("api/transfers/<uuid:payment_id>/warning/", warning),
    path("api/transfers/<uuid:payment_id>/cancel/", cancel),
    path("api/transfers/<uuid:payment_id>/", detail),
    path("api/recipients/", recipients),
    path("api/session/", session),
    path("api/login/", login),
    path("api/register/", register),
    path("api/logout/", logout),
    path("api/password/", password_change),
    path("api/worlds/<uuid:world_id>/advance/", advance),
]

urlpatterns += lab_urls + analyst_urls
urlpatterns += [path("api/analyst/payments/<uuid:payment_id>/explanation/", explanation_view)]
urlpatterns += [path("api/analyst/teaching-examples/", teaching_examples)]
urlpatterns += generation_urls
urlpatterns += detector_series_urls

urlpatterns += credit_urls
urlpatterns += financial_sandbox_urls
urlpatterns += credit_analyst_urls
