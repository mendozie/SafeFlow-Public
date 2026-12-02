"""Install two releases on an ephemeral Windows runner and verify the saved bank."""

import argparse
import ctypes
import http.cookiejar
import json
import os
import queue
import re
import secrets
import subprocess
import threading
import time
import urllib.request
from pathlib import Path
from uuid import uuid4


def install(installer, target):
    log = target.parent / f"{installer.stem}-install.log"
    result = subprocess.run(
        [installer, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/NOICONS", "/SP-", f"/DIR={target}", f"/LOG={log}"],
        timeout=360,
    )
    if result.returncode:
        lines = log.read_text(encoding="utf-8-sig", errors="replace").splitlines() if log.exists() else []
        errors = [line for line in lines if re.search(r"error|exception|denied|failed", line, re.I)]
        raise RuntimeError(f"{installer.name} exited with status {result.returncode}: " + "\n".join(errors[-10:] or lines[-5:]))
    if not (target / "SafeFlow.exe").is_file():
        raise RuntimeError("The installer did not create the desktop launcher")


def create_upgrade_records(request, accounts):
    source = next(a for a in accounts if a["kind"] == "primary")
    target = next(a for a in accounts if a["kind"] == "savings" and a["world"] == source["world"])
    reference = "upgrade-" + uuid4().hex
    amount = 137
    payment = request(
        "transfers",
        {
            "source": source["id"],
            "target": target["id"],
            "amount_minor": str(amount),
            "idempotency_key": reference,
            "note": reference,
        },
    )
    if payment["state"] != "settled" or payment["note"] != reference:
        raise RuntimeError("The reference transfer did not settle")
    balances = {a["id"]: int(a["balance_minor"]) for a in request("accounts")}
    if (balances[source["id"]], balances[target["id"]]) != (
        int(source["balance_minor"]) - amount,
        int(target["balance_minor"]) + amount,
    ):
        raise RuntimeError("The reference transfer did not update both account balances")
    change_id = str(uuid4())
    case = request(
        f"analyst/payments/{payment['id']}/case",
        {
            "conclusion": "legitimate",
            "note": reference,
            "expected_revision": None,
            "change_id": change_id,
        },
    )
    if (case["conclusion"], case["note"], case["last_change_id"]) != ("legitimate", reference, change_id):
        raise RuntimeError("The analyst conclusion was not saved")
    saved = request(f"analyst/payments/{payment['id']}")
    if saved["case"] != case or any(saved[key] != payment[key] for key in ("id", "amount_minor", "note", "state")):
        raise RuntimeError("The stored transfer or analyst case differs from the accepted write")
    run = request(
        "lab/runs",
        {
            "idempotency_key": reference,
            "n": 10,
            "seed": 42,
            "fraud_ratio": "0.1",
            "duration_days": 3,
            "clients": 3,
            "mode": "analytical",
            "pace_per_second": 10,
            "artifact_id": None,
        },
    )
    deadline = time.monotonic() + 120
    while run["state"] in ("queued", "running") and time.monotonic() < deadline:
        time.sleep(0.5)
        run = request(f"lab/runs/{run['id']}")
    if run["state"] != "succeeded" or run["position"] != 10 or run["metrics"]["rules"]["rows"] != 10:
        raise RuntimeError(f"The background run did not finish ten events (state={run['state']})")
    return payment["id"], run["id"]


def read_bank(url, password, check_binding, *, create=False, previous=None):
    jar = http.cookiejar.CookieJar()
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(jar))
    proof = secrets.token_hex(32)

    def request(endpoint, data=None, *, bound=True):
        headers = {"X-SafeFlow-Origin-Key": proof} if bound else {}
        if data is not None:
            headers.update(
                {
                    "X-CSRFToken": next(cookie.value for cookie in jar if cookie.name == "csrftoken"),
                    "Content-Type": "application/json",
                }
            )
        body = json.dumps(data).encode() if data is not None else None
        req = urllib.request.Request(url + "api/" + endpoint + "/", data=body, headers=headers)
        with client.open(req, timeout=30) as response:
            return json.load(response)

    request("session")
    login = request("login", {"username": "demo", "password": password})
    if login["user"]["username"] != "demo":
        raise RuntimeError("The seeded user could not log in")
    if check_binding and request("session", bound=False)["authenticated"]:
        raise RuntimeError("An authenticated session was accepted without its origin credential")
    if not request("session")["authenticated"]:
        raise RuntimeError("The bound session could not be read")
    accounts = request("accounts")
    if not accounts:
        raise RuntimeError("The seeded user has no accounts")
    snapshot = {"user": login["user"]["id"]}
    if create or previous is not None:
        if create:
            payment_id, run_id = create_upgrade_records(request, accounts)
            accounts = request("accounts")
        else:
            payment_id, run_id = previous["transfer"]["id"], previous["run"]["id"]
        payment = request(f"analyst/payments/{payment_id}")
        run = request(f"lab/runs/{run_id}")
        events = request(f"lab/runs/{run_id}/events")
        if not payment["case"] or events["selected"] != 10 or len(events["rows"]) != 10:
            raise RuntimeError("The saved analyst case or ten replay events could not be read")
        snapshot["transfer"] = {k: payment[k] for k in ("id", "source", "target", "amount_minor", "note", "state")}
        snapshot["case"] = payment["case"]
        snapshot["run"] = {k: run[k] for k in ("id", "state", "position", "total", "config", "metrics", "finished_at")}
        snapshot["events"] = events["rows"]
    snapshot["accounts"] = sorted((a["id"], a["balance_minor"], a["reserved_minor"]) for a in accounts)
    return snapshot


def run_bank(target, profile_parent, password, *, fresh, check_binding, create=False, previous=None):
    env = dict(os.environ, LOCALAPPDATA=str(profile_parent))
    process = subprocess.Popen(
        [target / "python/python.exe", "-B", "-u", "-m", "desktop.runtime"],
        cwd=target / "app",
        env=env,
        stdout=subprocess.PIPE,
        stdin=subprocess.PIPE,
        encoding="utf-8",
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    events = queue.Queue()

    def reader():
        for line in process.stdout:
            events.put(line.strip())
        events.put(None)

    threading.Thread(target=reader, daemon=True).start()
    deadline = time.monotonic() + 300
    requested = False
    try:
        while True:
            event = events.get(timeout=max(0.1, deadline - time.monotonic()))
            if event is None or event.startswith("ERROR "):
                raise RuntimeError(f"Desktop startup failed: {event}")
            if event == "PASSWORD":
                if requested or not fresh:
                    raise RuntimeError("Unexpected password prompt for this profile")
                requested = True
                process.stdin.write("PASSWORD " + password + "\n")
                process.stdin.flush()
            elif event.startswith("READY "):
                url = event.removeprefix("READY ")
                if not re.fullmatch(r"http://127\.0\.0\.1:[0-9]{1,5}/", url) or requested != fresh:
                    raise RuntimeError("Unexpected desktop URL or profile initialization")
                return read_bank(url, password, check_binding, create=create, previous=previous)
            elif time.monotonic() >= deadline:
                raise TimeoutError("Desktop startup timed out")
    finally:
        if process.poll() is None:
            process.stdin.write("STOP\n")
            process.stdin.flush()
            try:
                process.wait(timeout=90)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                raise
        process.stdout.close()
        process.stdin.close()
        if process.returncode:
            raise RuntimeError(f"Desktop runtime exited with status {process.returncode}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("previous", type=Path)
    parser.add_argument("current", type=Path)
    parser.add_argument("work", type=Path)
    args = parser.parse_args()
    if ctypes.windll.shell32.IsUserAnAdmin():
        raise RuntimeError("The Windows installation smoke test requires a standard user")
    work = args.work.resolve()
    work.mkdir(parents=True, exist_ok=False)
    target, profile = work / "install", work / "profile"
    password = secrets.token_urlsafe(32)
    print("Installing previous release under a standard user", flush=True)
    install(args.previous.resolve(strict=True), target)
    print("Creating transfer, case and worker results", flush=True)
    before = run_bank(target, profile, password, fresh=True, check_binding=False, create=True)
    print("Installing current release over the previous release", flush=True)
    install(args.current.resolve(strict=True), target)
    print("Checking fresh profile and origin binding", flush=True)
    run_bank(target, work / "new-profile", secrets.token_urlsafe(32), fresh=True, check_binding=True)
    for attempt in range(1, 3):
        print(f"Checking upgraded profile on start {attempt}", flush=True)
        after = run_bank(target, profile, password, fresh=False, check_binding=True, previous=before)
        changed = [key for key in before if before[key] != after[key]]
        if changed:
            raise RuntimeError("Updated bank changed saved data: " + ", ".join(changed))
    if not any((profile / "SafeFlow/backups").glob("*.dump")):
        raise RuntimeError("No upgrade database backup was created")
    print(
        "Verified installed upgrade, backup, session binding, balances, transfer, analyst case and worker results on two starts."
    )


if __name__ == "__main__":
    main()
