"""Idempotent background work, queued in the same PostgreSQL transaction as intent."""

from procrastinate.contrib.django import app


@app.task(name="bank.process_due", queue="bank", retry=3)
def process_due_task(world_id):
    from bank.services import process_due

    process_due(world_id)


@app.task(name="bank.replay", queue="bank", retry=3)
def replay_task(run_id, generation=0, position=0):
    from bank.models import ReplayRun
    from bank.release_policy import require_private_compute, require_run_write

    require_private_compute()
    require_run_write(ReplayRun.objects.get(pk=run_id))
    from bank.replay_service import replay_step

    try:
        replay_step(run_id, generation=generation, position=position)
    except Exception as exc:
        from django.utils import timezone

        now = timezone.now()
        ReplayRun.objects.filter(pk=run_id, generation=generation, position=position).exclude(
            state__in=["cancelled", "succeeded", "paused", "failed"]
        ).update(state="failed", error=f"{type(exc).__name__}: replay_step_failed", finished_at=now, updated_at=now)
        raise


@app.task(name="bank.sandbox", queue="bank", retry=3)
def sandbox_task(sandbox_id):
    from bank.lab_sandbox_service import execute_sandbox

    execute_sandbox(sandbox_id)
