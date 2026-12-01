"""Prepare checked receipts from the selected saved payments for read-only serving."""

from uuid import UUID

from django.core.management.base import BaseCommand, CommandError

from bank.b179_explanation import explain_payment
from bank.models import Payment
from bank.release_policy import require_private_compute


class Command(BaseCommand):
    help = "Prepare exact TreeSHAP explanations for selected saved B179 payments in private_research."

    def add_arguments(self, parser):
        parser.add_argument("payment_ids", nargs="+", type=UUID)

    def handle(self, *args, payment_ids, **options):
        require_private_compute()
        payments = Payment.objects.only("id", "assessment").in_bulk(payment_ids)
        failures = []
        for pk in dict.fromkeys(payment_ids):
            if pk not in payments:
                failures.append(f"{pk}: payment_not_found")
                continue
            result = explain_payment(pk, payments[pk].assessment)
            if result["status"] != "available":
                failures.append(f"{pk}: {result['reason']}")
            else:
                self.stdout.write(f"{pk} {result['snapshot_sha256']} {result['score']:.9f}")
        if failures:
            raise CommandError("\n".join(failures))
