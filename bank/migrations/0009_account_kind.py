from django.db import migrations, models


def mark_demo_savings(apps, schema_editor):
    account = apps.get_model("bank", "Account")
    for username, name in (("alice", "Алиса · Накопительный"), ("bob", "Борис · Накопительный")):
        account.objects.filter(world__name="Демонстрационный банк", owner__username=username, name=name).update(
            kind="savings"
        )


class Migration(migrations.Migration):
    dependencies = [("bank", "0008_immutable_history")]
    operations = [
        migrations.AddField(
            model_name="account",
            name="kind",
            field=models.CharField(
                choices=[("primary", "Primary"), ("savings", "Savings")], default="primary", max_length=8
            ),
        ),
        migrations.AddConstraint(
            model_name="account",
            constraint=models.CheckConstraint(
                condition=models.Q(kind__in=["primary", "savings"]), name="account_valid_kind"
            ),
        ),
        migrations.RunPython(mark_demo_savings, migrations.RunPython.noop),
    ]
