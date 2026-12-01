import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("bank", "0013_lab_sandbox")]

    operations = [
        migrations.AddField(model_name="labsandboxrun", name="resource_usage", field=models.JSONField(default=dict)),
        migrations.AddField(model_name="labsandboxrun", name="execution_token", field=models.UUIDField(null=True)),
        migrations.AddField(
            model_name="labsandboxrun",
            name="retry_of",
            field=models.ForeignKey(
                null=True, on_delete=django.db.models.deletion.PROTECT, related_name="retries", to="bank.labsandboxrun"
            ),
        ),
    ]
