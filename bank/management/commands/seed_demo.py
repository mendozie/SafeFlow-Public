"""Create a separate synthetic demo, without resetting existing accounts or history."""

import os

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.auth.password_validation import validate_password
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from bank.models import Account, World


class Command(BaseCommand):
    help = "Create local synthetic users/world once; preserve existing state"

    @transaction.atomic
    def handle(self, *args, **options):
        users = ["alice", "bob", "analyst", "researcher", "demo"]
        existing = set(get_user_model().objects.filter(username__in=users).values_list("username", flat=True))
        missing_secrets = [
            username
            for username in users
            if username not in existing
            and not (
                os.environ.get(f"SAFEFLOW_SEED_PASSWORD_{username.upper()}") or os.environ.get("SAFEFLOW_SEED_PASSWORD")
            )
        ]
        if missing_secrets:
            raise CommandError(
                "Set SAFEFLOW_SEED_PASSWORD or per-user SAFEFLOW_SEED_PASSWORD_<USERNAME> before creating local users"
            )
        for username, expected_name in (("analyst", "Аналитик"), ("researcher", "Исследователь")):
            prior_staff = get_user_model().objects.filter(username=username).first()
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
            prior_client = get_user_model().objects.filter(username=username).first()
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
        prior_demo = get_user_model().objects.filter(username="demo").first()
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
        for username, first, last in [
            ("alice", "Алиса", "Соколова"),
            ("bob", "Борис", "Иванов"),
            ("analyst", "Аналитик", ""),
            ("researcher", "Исследователь", ""),
            ("demo", "Демо", ""),
        ]:
            user, new = get_user_model().objects.get_or_create(username=username)
            if new:
                password = (
                    os.environ.get(f"SAFEFLOW_SEED_PASSWORD_{username.upper()}") or os.environ["SAFEFLOW_SEED_PASSWORD"]
                )
                validate_password(password, user)
                user.set_password(password)
                user.first_name, user.last_name = first, last
                user.save()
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
            f"{'Created' if created else 'Updated'} synthetic world {world.pk}; existing money and passwords preserved"
        )
