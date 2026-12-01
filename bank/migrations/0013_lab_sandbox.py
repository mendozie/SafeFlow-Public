import uuid

import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("bank", "0012_lab_preset")]

    operations = [
        migrations.CreateModel(
            name="LabSandboxRun",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("idempotency_key", models.CharField(max_length=80)),
                ("input_version", models.CharField(default="lab.sandbox.v1", max_length=32)),
                ("source_sha256", models.CharField(max_length=64)),
                ("config", models.JSONField()),
                ("state", models.CharField(default="queued", max_length=24)),
                ("result", models.JSONField(default=dict)),
                ("error", models.CharField(blank=True, max_length=200)),
                ("created_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("started_at", models.DateTimeField(null=True)),
                ("finished_at", models.DateTimeField(null=True)),
                (
                    "source",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT, related_name="sandbox_runs", to="bank.replayrun"
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(fields=("source", "idempotency_key"), name="lab_sandbox_source_key")
                ]
            },
        ),
    ]
