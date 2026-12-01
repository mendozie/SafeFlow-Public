from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("bank", "0022_credit_case")]
    operations = [
        migrations.RunSQL(
            "CREATE TRIGGER immutable_credit_case BEFORE UPDATE OR DELETE ON bank_creditcasenote "
            "FOR EACH ROW EXECUTE FUNCTION bank_history_immutable();",
            reverse_sql="DROP TRIGGER immutable_credit_case ON bank_creditcasenote;",
        )
    ]
