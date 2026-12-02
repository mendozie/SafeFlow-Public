"""Create a separate synthetic demo, without resetting existing accounts or history."""

import os
import secrets

from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import check_password
from django.contrib.auth.models import Group
from django.contrib.auth.password_validation import validate_password
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from bank.models import Account, World


class Command(BaseCommand):
    help = "Create local synthetic users/world once; preserve existing state"

    @transaction.atomic
    def handle(self, *args, **options):
        passwords = {
            name: os.environ.get(f"SAFEFLOW_SEED_PASSWORD_{name.upper()}")
            for name in ("alice", "bob", "analyst", "researcher", "demo")
        }
        passwords["demo"] = passwords["demo"] or os.environ.get("SAFEFLOW_SEED_PASSWORD")
        legacy = os.environ.get("SAFEFLOW_LEGACY_SEED_PASSWORD") or os.environ.get("SAFEFLOW_SEED_PASSWORD")
        supplied = [value for value in passwords.values() if value]
        if len(set(supplied)) != len(supplied) or any(
            legacy and value == legacy for name, value in passwords.items() if name != "demo"
        ):
            raise CommandError("Use a different password for each seeded user and retire the old shared role password.")
        users = get_user_model().objects
        existing = {
            user.username: user
            for user in users.select_for_update().filter(username__in=passwords).order_by("username")
        }
        if not passwords["demo"] and "demo" not in existing:
            raise CommandError("Set SAFEFLOW_SEED_PASSWORD_DEMO or SAFEFLOW_SEED_PASSWORD for the new demo user.")
        for username, expected_name in (("analyst", "Аналитик"), ("researcher", "Исследователь")):
            prior_staff = existing.get(username)
            if prior_staff and (
                prior_staff.first_name != expected_name
                or prior_staff.last_name
                or prior_staff.is_superuser
                or set(prior_staff.groups.values_list("name", flat=True)) != {username}
            ):
                raise CommandError(
                    f"Existing {username} user does not match the seeded role; inspect it before assigning access"
                )
        prior_world = World.objects.filter(name="Демонстрационный банк").first()
        for username, first, last in (("alice", "Алиса", "Соколова"), ("bob", "Борис", "Иванов")):
            prior_client = existing.get(username)
            if not prior_client:
                continue
            expected_accounts = {f"{first} · Основной", f"{first} · Накопительный"}
            prior_accounts = (
                Account.objects.filter(world=prior_world, owner=prior_client) if prior_world else Account.objects.none()
            )
            actual_accounts = set(prior_accounts.values_list("name", flat=True))
            if (
                prior_client.first_name not in ("", first)
                or prior_client.last_name not in ("", last)
                or prior_client.is_staff
                or prior_client.is_superuser
                or prior_client.groups.exists()
                or actual_accounts != expected_accounts
                or prior_accounts.count() != 2
            ):
                raise CommandError(
                    f"Existing {username} user does not match the seeded account; inspect it before assigning money"
                )
        prior_demo = existing.get("demo")
        if prior_demo:
            expected_accounts = {("Демо · Основной", "primary"), ("Демо · Накопительный", "savings")}
            actual_accounts = (
                set(Account.objects.filter(world=prior_world, owner=prior_demo).values_list("name", "kind"))
                if prior_world
                else set()
            )
            if (
                prior_demo.first_name != "Демо"
                or prior_demo.last_name
                or prior_demo.is_superuser
                or set(prior_demo.groups.values_list("name", flat=True)) != {"analyst", "researcher"}
                or actual_accounts != expected_accounts
            ):
                raise CommandError(
                    "Existing demo user does not match the seeded account; inspect it before assigning roles"
                )
        world, created = World.objects.get_or_create(name="Демонстрационный банк")
        world = World.objects.select_for_update().get(pk=world.pk)
        rotated = 0
        for username, first, last in [
            ("alice", "Алиса", "Соколова"),
            ("bob", "Борис", "Иванов"),
            ("analyst", "Аналитик", ""),
            ("researcher", "Исследователь", ""),
            ("demo", "Демо", ""),
        ]:
            user = existing.get(username)
            new = user is None
            if new:
                user, created_user = users.get_or_create(username=username)
                if not created_user:
                    raise CommandError("A seeded username was claimed during initialization. Run the command again.")
                user.first_name, user.last_name = first, last
            if new or (username != "demo" and legacy and check_password(legacy, user.password)):
                password = passwords[username] or secrets.token_urlsafe(36)
                if passwords[username] and any(
                    check_password(password, other.password) for name, other in existing.items() if name != username
                ):
                    raise CommandError("The supplied password already belongs to another seeded user.")
                validate_password(password, user)
                user.set_password(password)
                user.save()
                if not new:
                    rotated += 1
            if username in ("analyst", "researcher"):
                user.groups.add(Group.objects.get_or_create(name=username)[0])
            if username == "demo":
                user.groups.add(*(Group.objects.get_or_create(name=role)[0] for role in ("analyst", "researcher")))
            if username in ("alice", "bob", "demo"):
                for kind, label, initial_balance in (
                    ("primary", "Основной", 15000000),
                    ("savings", "Накопительный", 5000000),
                ):
                    account, _ = Account.objects.get_or_create(
                        world=world,
                        owner=user,
                        name=f"{first} · {label}",
                        defaults={"kind": kind, "balance": initial_balance},
                    )
                    if account.kind != kind:
                        account.kind = kind
                        account.save(update_fields=["kind"])
        self.stdout.write(
            f"{'Created' if created else 'Updated'} synthetic world {world.pk}; rotated {rotated} legacy role passwords"
        )
