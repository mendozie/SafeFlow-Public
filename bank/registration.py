"""Provision an ordinary client and an empty, isolated rules-only account."""

import os

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import override as language_override

from bank.models import Account, World
from bank.release_policy import get_release_policy


class RegistrationError(ValueError):
    def __init__(self, code, detail, status=400):
        self.code, self.detail, self.status = code, detail, status
        super().__init__(code)


def registration_available():
    return os.environ.get("SAFEFLOW_REGISTRATION_ENABLED", "1") == "1" and get_release_policy().mode != "saved_read"


def register_client(data):
    if not registration_available():
        raise RegistrationError("registration_unavailable", "Самостоятельная регистрация на этом стенде закрыта.", 403)
    if (
        type(data) is not dict
        or set(data) != {"username", "password", "password_confirm"}
        or any(type(value) is not str for value in data.values())
        or len(data["password"]) > 128
        or len(data["password_confirm"]) > 128
    ):
        raise RegistrationError("invalid_registration_request", "Заполните имя пользователя и два поля пароля.")
    if data["password"] != data["password_confirm"]:
        raise RegistrationError("password_mismatch", "Пароли не совпадают.")
    User = get_user_model()
    user = User(username=User.normalize_username(data["username"].strip()))
    try:
        with language_override("ru"):
            User._meta.get_field("username").clean(user.username, user)
            validate_password(data["password"], user)
    except ValidationError as error:
        raise RegistrationError("invalid_registration_request", " ".join(error.messages)) from error
    if User.objects.filter(username=user.username).exists():
        raise RegistrationError("username_taken", "Это имя пользователя уже занято.", 409)
    user.set_password(data["password"])
    try:
        with transaction.atomic():
            user.save()
            world = World.objects.create(
                name="Личный учебный банк", clock=timezone.now(), detector_mode="rules", artifact_id=None,
                financial_policy={"mode": "rules"},
            )
            Account.objects.create(world=world, owner=user, name="Основной счёт", kind="primary", balance=0, reserved=0)
    except IntegrityError as error:
        if User.objects.filter(username=user.username).exists():
            raise RegistrationError("username_taken", "Это имя пользователя уже занято.", 409) from error
        raise
    return user
