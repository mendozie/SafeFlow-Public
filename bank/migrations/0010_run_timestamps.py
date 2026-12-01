import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("bank", "0009_account_kind")]
    operations = [
        migrations.AddField("replayrun", "created_at", models.DateTimeField(null=True)),
        migrations.AddField("replayrun", "started_at", models.DateTimeField(null=True)),
        migrations.AddField("replayrun", "finished_at", models.DateTimeField(null=True)),
        migrations.AlterField(
            "replayrun", "created_at", models.DateTimeField(null=True, default=django.utils.timezone.now)
        ),
    ]
