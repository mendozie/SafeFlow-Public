import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("bank", "0024_credit_cash_position"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name="NativeLoginContext",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("binding", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                ("observed_at", models.DateTimeField()),
                ("context", models.JSONField()),
                ("history", models.JSONField(default=dict)),
                ("owner", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
            ],
        ),
        migrations.CreateModel(
            name="PaymentLoginContext",
            fields=[
                ("payment", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, primary_key=True,
                                                serialize=False, to="bank.payment")),
                ("origin", models.ForeignKey(null=True, on_delete=django.db.models.deletion.PROTECT,
                                             to="bank.nativelogincontext")),
                ("snapshot", models.JSONField()),
            ],
        ),
        migrations.RunSQL(
            """
CREATE TRIGGER immutable_login_context BEFORE UPDATE OR DELETE ON bank_nativelogincontext
FOR EACH ROW EXECUTE FUNCTION bank_history_immutable();
CREATE TRIGGER immutable_payment_login_context BEFORE UPDATE OR DELETE ON bank_paymentlogincontext
FOR EACH ROW EXECUTE FUNCTION bank_history_immutable();
""",
            reverse_sql="""
DROP TRIGGER immutable_payment_login_context ON bank_paymentlogincontext;
DROP TRIGGER immutable_login_context ON bank_nativelogincontext;
""",
        ),
    ]
