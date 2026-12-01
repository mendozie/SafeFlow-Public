from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("bank", "0016_credit_journal")]
    operations = [
        migrations.RunSQL(
            """
CREATE TRIGGER immutable_credit_journal BEFORE UPDATE OR DELETE ON bank_creditjournal
FOR EACH ROW EXECUTE FUNCTION bank_history_immutable();
CREATE TRIGGER immutable_credit_command BEFORE UPDATE OR DELETE ON bank_creditcommand
FOR EACH ROW EXECUTE FUNCTION bank_history_immutable();
CREATE FUNCTION bank_credit_snapshot_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'credit instruction history is permanent'; END IF;
 IF ROW(NEW.facility_id, NEW.target_id, NEW.body, NEW.event, NEW.assessment, NEW.policy,
        NEW.created_at, NEW.deadline, NEW.not_before)
 IS DISTINCT FROM
    ROW(OLD.facility_id, OLD.target_id, OLD.body, OLD.event, OLD.assessment, OLD.policy,
        OLD.created_at, OLD.deadline, OLD.not_before)
 THEN RAISE EXCEPTION 'credit observation and assessment are immutable'; END IF;
 RETURN NEW;
END; $$;
CREATE TRIGGER immutable_credit_instruction BEFORE UPDATE OR DELETE ON bank_creditinstruction
FOR EACH ROW EXECUTE FUNCTION bank_credit_snapshot_immutable();
""",
            reverse_sql="""
DROP TRIGGER immutable_credit_instruction ON bank_creditinstruction;
DROP FUNCTION bank_credit_snapshot_immutable();
DROP TRIGGER immutable_credit_command ON bank_creditcommand;
DROP TRIGGER immutable_credit_journal ON bank_creditjournal;
""",
        )
    ]
