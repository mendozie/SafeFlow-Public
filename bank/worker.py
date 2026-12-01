"""Windows-compatible worker for the local product queues."""

import asyncio
import os
import sys

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "bank.settings")
import django

django.setup()


async def main():
    from procrastinate.contrib.django import app

    worker_app = app.with_connector(app.connector.get_worker_connector())
    async with worker_app.open_async():
        if "--recover" in sys.argv:
            jobs = await worker_app.job_manager.get_stalled_jobs(seconds_since_heartbeat=10)
            for job in jobs:
                if not job.task_name.startswith("bank."):
                    continue
                if job.task_name == "bank.sandbox" and job.attempts >= 3:
                    from django.utils import timezone

                    from bank.models import LabSandboxRun

                    await LabSandboxRun.objects.filter(
                        pk=job.args["sandbox_id"], state__in=["queued", "running"]
                    ).aupdate(
                        state="failed",
                        error="recovery_exhausted",
                        finished_at=timezone.now(),
                        execution_token=None,
                    )
                    print(f"Sandbox recovery exhausted for job {job.id}")
                elif job.attempts < 3:
                    await worker_app.job_manager.retry_job(job)
                    print(f"Recovered job {job.id}")
        else:
            await worker_app.run_worker_async(
                queues=["bank"],
                concurrency=1,
                wait="--once" not in sys.argv,
                fetch_job_polling_interval=0.2,
                update_heartbeat_interval=1,
                install_signal_handlers=False,
            )


if __name__ == "__main__":
    asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None)
