"""Serve only the bundled frontend and Django API on the same loopback origin."""

import re
import threading
from contextlib import contextmanager

from waitress import create_server
from whitenoise import WhiteNoise

from desktop.storage import DesktopError


def application(api, root):
    if not (root / "index.html").is_file():
        raise DesktopError("В установке отсутствует веб-интерфейс SafeFlow.")
    files = WhiteNoise(api, root=root, index_file=True, mimetypes={".js": "text/javascript", ".css": "text/css"})

    def serve(environ, start_response):
        if not re.fullmatch(r"127\.0\.0\.1(?::[0-9]{1,5})?", environ.get("HTTP_HOST", "")):
            start_response("400 Bad Request", [("Content-Type", "text/plain")])
            return [b"Invalid host"]
        return files(environ, start_response)

    return serve


@contextmanager
def running(api, root):
    server = create_server(
        application(api, root), host="127.0.0.1", port=0, asyncore_loop_timeout=0.1, channel_timeout=15,
        expose_tracebacks=False, max_request_body_size=4 * 1024 * 1024,
    )
    thread = threading.Thread(target=server.run, name="desktop-http", daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.effective_port}/", thread
    finally:
        server.close()
        server.task_dispatcher.shutdown(timeout=15)
        for channel in list(server.active_channels.values()):
            channel.close()
        thread.join(timeout=3)
