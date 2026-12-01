from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("bank", "0018_financial_event")]
    operations = [
        migrations.RunSQL(
            "CREATE TRIGGER immutable_financial_event BEFORE UPDATE OR DELETE ON bank_financialevent "
            "FOR EACH ROW EXECUTE FUNCTION bank_history_immutable();",
            reverse_sql="DROP TRIGGER immutable_financial_event ON bank_financialevent;",
        )
    ]
