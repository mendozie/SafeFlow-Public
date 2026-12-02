"""Opt-in desktop integration. Point SAFEFLOW_TEST_PG_BIN at a PostgreSQL 18 bin directory."""

import http.cookiejar
import json
import os
import queue
import secrets
import subprocess
import sys
import threading
import time
import urllib.request
from contextlib import contextmanager
from pathlib import Path

import psycopg
import pytest

from desktop.postgres import Cluster
from desktop.storage import DesktopError, Profile

PG_BIN = os.environ.get("SAFEFLOW_TEST_PG_BIN")
ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(not PG_BIN, reason="set SAFEFLOW_TEST_PG_BIN to PostgreSQL 18 binaries")


@contextmanager
def launch(profile, web, version, *, model=False):
    env = os.environ.copy()
    # A user may already have libpq settings for a separate installation.
    env["PGSERVICE"] = "unused_service_for_another_application"
    if model:
        env["SAFEFLOW_FINANCIAL_DEPLOYMENT"] = str(ROOT / "artifacts/financial-policy/b179/deployment.json")
    else:
        env.pop("SAFEFLOW_FINANCIAL_DEPLOYMENT", None)
    script = (
        "import sys;from pathlib import Path;from desktop.runtime import main;"
        "sys.exit(main(*(Path(p) for p in sys.argv[1:5]),version=sys.argv[5]))"
    )
    proc = subprocess.Popen(
        [sys.executable, "-u", "-c", script, str(ROOT), PG_BIN, str(profile), str(web), version],
        cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        text=True, encoding="utf-8", env=env,
    )
    lines = queue.Queue()

    def consume():
        for line in proc.stdout:
            lines.put(line.rstrip("\r\n"))
        lines.put("")

    threading.Thread(target=consume, daemon=True).start()

    def wait_for(prefix):
        while True:
            line = lines.get(timeout=100)
            if line.startswith(prefix):
                return line.removeprefix(prefix)
            if not line or line.startswith("ERROR ") or line.startswith("PASSWORD"):
                logfile = profile / "logs/desktop.log"
                pytest.fail(f"{line!r} while waiting for {prefix}: " + (logfile.read_text(encoding="utf-8") if logfile.is_file() else ""))

    def write(line):
        proc.stdin.write(line + "\n")
        proc.stdin.flush()

    try:
        yield proc, wait_for, write
    finally:
        if proc.poll() is None and not proc.stdin.closed:
            proc.stdin.close()
        proc.wait(timeout=90)
        proc.stdout.close()


def bank(url, password, *, advance=False):
    cookies = http.cookiejar.CookieJar()
    client = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cookies))
    with client.open(url, timeout=10) as response:
        assert b"SafeFlow" in response.read()
    with client.open(url + "api/session/", timeout=10) as response:
        assert not json.load(response)["authenticated"]
    token = next(c.value for c in cookies if c.name == "csrftoken")
    client.addheaders.append(("X-SafeFlow-Origin-Key", secrets.token_hex(32)))
    login = urllib.request.Request(
        url + "api/login/", json.dumps({"username": "demo", "password": password}).encode(),
        {"Content-Type": "application/json", "X-CSRFToken": token, "Origin": url[:-1]},
    )
    with client.open(login, timeout=10) as response:
        assert set(json.load(response)["user"]["roles"]) == {"client", "analyst", "researcher"}
    for path in ("api/analyst/payments/", "api/lab/"):
        with client.open(url + path, timeout=20) as response:
            assert response.status == 200
    with client.open(url + "api/accounts/", timeout=10) as response:
        accounts = json.load(response)
    if advance:
        token = next(c.value for c in cookies if c.name == "csrftoken")
        request = urllib.request.Request(
            url + f"api/worlds/{accounts[0]['world']}/advance/", b'{"seconds": 0}',
            {"Content-Type": "application/json", "X-CSRFToken": token, "Origin": url[:-1]},
        )
        with client.open(request, timeout=10) as response:
            assert response.status == 200
    return accounts


def test_real_stand_first_login_upgrade_and_downgrade(tmp_path):
    web, profile = tmp_path / "web", tmp_path / "профиль SafeFlow"
    web.mkdir()
    (web / "index.html").write_text("<title>SafeFlow</title>", encoding="utf-8")
    password = secrets.token_urlsafe(27)
    with launch(profile, web, "0.1.0-beta.1") as (proc, wait, write):
        wait("PASSWORD")
        write("\ufeffPASSWORD 123")
        wait("PASSWORD")
        write("PASSWORD " + password)
        url = wait("READY ")
        accounts = bank(url, password, advance=True)
        owned = Profile.open(profile)
        port = int((profile / "pgdata/postmaster.pid").read_bytes().splitlines()[3])
        with psycopg.connect(host="127.0.0.1", port=port, dbname="safeflow_desktop", user="safeflow_app",
                             password=owned.values["user"], autocommit=True) as db:
            assert db.execute("SELECT rolsuper, rolcreatedb, rolcreaterole FROM pg_roles WHERE rolname=current_user").fetchone() == (False, False, False)
            for attempt in range(100):
                if db.execute("SELECT count(*) FROM procrastinate_jobs WHERE task_name='bank.process_due' AND status='succeeded'").fetchone()[0]:
                    break
                time.sleep(0.1)
            else:
                pytest.fail("the desktop worker did not complete the bank job")
        write("STOP")
        assert proc.wait(timeout=90) == 0
    assert not (profile / "pgdata/postmaster.pid").exists()
    assert not (profile / "initdb.pw").exists()
    assert not (profile / "backups").exists()
    with launch(profile, web, "0.1.0", model=True) as (proc, wait, write):
        url = wait("READY ")
        assert bank(url, password) == accounts
        proc.stdin.close()
        assert proc.wait(timeout=90) == 0
    assert len(list((profile / "backups").glob("*.dump"))) == 1
    assert not (profile / "pgdata/postmaster.pid").exists()
    assert Profile.open(profile).values["version"] == "0.1.0"
    with launch(profile, web, "0.1.0-beta.1") as (proc, wait, write):
        assert "более новой" in wait("ERROR ")
        assert proc.wait(timeout=15) == 1
    assert password not in (profile / "logs/desktop.log").read_text(encoding="utf-8")
    # Damage a credential in this disposable profile. The standby process must
    # still be identified and stopped even though administrative login now fails.
    damaged = Profile.open(profile)
    damaged.values["admin"] = secrets.token_urlsafe(42)
    damaged.save()
    with launch(profile, web, "0.1.0") as (proc, wait, write):
        wait("ERROR ")
        assert proc.wait(timeout=15) == 1
    assert not (profile / "pgdata/postmaster.pid").exists()
    assert (profile / "pgdata/PG_VERSION").is_file()


def test_stale_pidfile_cannot_stop_a_different_live_cluster(tmp_path):
    root = tmp_path / "other-install"
    root.mkdir()
    (root / "logs").mkdir()
    other = Cluster(Profile.open(root), Path(PG_BIN))
    with other.running():
        stale = tmp_path / "stale-install"
        stale.mkdir()
        cluster = Cluster(Profile.open(stale), Path(PG_BIN))
        cluster.data.mkdir()
        cluster.port = other.port
        # A stale PID that now identifies a real PostgreSQL server running the
        # same binary still must not allow stopping that unrelated instance.
        lines = (other.data / "postmaster.pid").read_bytes().splitlines()
        lines[1] = os.fsencode(cluster.data)
        (cluster.data / "postmaster.pid").write_bytes(b"\n".join(lines))
        with pytest.raises(DesktopError, match="подтвердить процесс"):
            cluster.stop_started_server()
        with other.connect() as conn:
            assert conn.execute("SELECT 1").fetchone() == (1,)
