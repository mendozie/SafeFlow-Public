from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("bank", "0010_run_timestamps")]
    operations = [
        migrations.AddField("case", "revision", models.PositiveIntegerField(default=1)),
        migrations.AddField("case", "last_change_id", models.UUIDField(null=True, blank=True)),
    ]
