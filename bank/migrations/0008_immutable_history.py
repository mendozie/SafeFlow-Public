from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("bank", "0007_replayrun_generation")]
    operations = [
        migrations.RunSQL(
            """
CREATE FUNCTION bank_history_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'bank history is append-only'; END; $$;
CREATE TRIGGER immutable_ledger BEFORE UPDATE OR DELETE ON bank_ledger FOR EACH ROW EXECUTE FUNCTION bank_history_immutable();
CREATE TRIGGER immutable_journal BEFORE UPDATE OR DELETE ON bank_journal FOR EACH ROW EXECUTE FUNCTION bank_history_immutable();
CREATE TRIGGER immutable_audit BEFORE UPDATE OR DELETE ON bank_auditentry FOR EACH ROW EXECUTE FUNCTION bank_history_immutable();
CREATE FUNCTION bank_payment_snapshot_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'payment history is permanent'; END IF;
 IF ROW(NEW.world_id, NEW.actor_id, NEW.source_id, NEW.target_id, NEW.amount, NEW.idempotency_key,
        NEW.body, NEW.event, NEW.assessment, NEW.policy, NEW.created_at, NEW.refund_of_id)
 IS DISTINCT FROM
    ROW(OLD.world_id, OLD.actor_id, OLD.source_id, OLD.target_id, OLD.amount, OLD.idempotency_key,
        OLD.body, OLD.event, OLD.assessment, OLD.policy, OLD.created_at, OLD.refund_of_id)
 THEN RAISE EXCEPTION 'payment observation and assessment are immutable'; END IF;
 RETURN NEW;
END; $$;
CREATE TRIGGER immutable_payment_snapshot BEFORE UPDATE OR DELETE ON bank_payment FOR EACH ROW EXECUTE FUNCTION bank_payment_snapshot_immutable();
""",
            reverse_sql="""
DROP TRIGGER immutable_payment_snapshot ON bank_payment;
DROP FUNCTION bank_payment_snapshot_immutable();
DROP TRIGGER immutable_ledger ON bank_ledger;
DROP TRIGGER immutable_journal ON bank_journal;
DROP TRIGGER immutable_audit ON bank_auditentry;
DROP FUNCTION bank_history_immutable();
""",
        )
    ]
