"""Own the bank worker in-process; a closed launcher cannot orphan its queue consumer."""

import asyncio
import sys
import threading
from contextlib import contextmanager

from desktop.storage import DesktopError


@contextmanager
def running():
    from procrastinate.contrib.django import app
    from procrastinate.worker import Worker

    from bank.worker import recover

    ready = threading.Event()
    stop = threading.Event()

    async def consume():
        worker_app = app.with_connector(app.connector.get_worker_connector())
        async with worker_app.open_async():
            # Only this runtime owns the cluster; every previous consumer has exited.
            await recover(worker_app, seconds_since_heartbeat=0, report=lambda message: None)
            worker_app.perform_import_paths()
            worker = Worker(
                app=worker_app, queues=["bank"], concurrency=1, fetch_job_polling_interval=0.2,
                update_heartbeat_interval=1, install_signal_handlers=False,
            )
            task = asyncio.create_task(worker.run())
            try:
                while not task.done():
                    if worker.worker_id is not None:
                        ready.set()
                    if stop.is_set():
                        worker.stop()
                    await asyncio.sleep(0.1)
                await task
            finally:
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)

    def run():
        try:
            asyncio.run(consume(), loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None)
        except Exception:
            # The launcher emits a single controlled error when this thread exits.
            pass
        finally:
            ready.set()

    thread = threading.Thread(target=run, name="desktop-worker", daemon=True)
    thread.start()
    try:
        if not ready.wait(30) or not thread.is_alive():
            raise DesktopError("Не удалось запустить обработчик фоновых задач.")
        yield thread
    finally:
        stop.set()
        thread.join()
