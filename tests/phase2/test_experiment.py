import hashlib
import json
import subprocess
import sys
import threading
import time

import psutil
import pytest

from safeflow.experiment import read_status, run, verify_run, write_json


def test_failed_configuration_is_preserved_and_retry_cannot_overwrite(tmp_path):
    output = tmp_path / "failed-run"
    config = {"generator": {"fraud_ratio": "NaN"}}
    with pytest.raises(ValueError):
        run(output, config)
    status_bytes = (output / "status.json").read_bytes()
    status = json.loads(status_bytes)
    assert status["status"] == "failed"
    assert status["stage"] == "configuration"
    assert json.loads((output / "requested-config.json").read_text()) == config
    assert json.loads((output / "environment.json").read_text())["versions"]["python"]
    with pytest.raises(FileExistsError):
        run(output, {})
    assert (output / "status.json").read_bytes() == status_bytes


def test_complete_run_saves_aligned_inputs_decisions_split_and_repeatable_hashes(tmp_path):
    config = {
        "generator": {
            "n": 600,
            "fraud_ratio": "0.2",
            "seed": 42,
            "signal_missing_ratio": "0.1",
            "label_noise_ratio": "0.1",
        }
    }
    first = tmp_path / "first"
    second = tmp_path / "second"
    result = run(first, config)
    repeated = run(second, config)
    assert result["status"] == "succeeded"
    assert result["rows"] == 600 and result["fraud_rows"] == 120
    assert result["test_metrics"] == repeated["test_metrics"]
    assert result["content_hashes"] == repeated["content_hashes"]
    manifest = json.loads((first / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["threshold_selection"] == "fixed_before_generation; no test tuning"
    assert manifest["code_sha256"] and manifest["versions"]["python"]
    assert manifest["config"]["generator"]["seed"] == 42
    assert json.loads((first / "status.json").read_text())["status"] == "succeeded"
    for name in ("events", "truth", "clean-events", "features", "decisions", "mechanism-traces"):
        rows = (first / f"{name}.jsonl").read_text(encoding="utf-8").splitlines()
        assert len(rows) == 600
    assert (first / "errors.jsonl").is_file()
    assert "Синтетические" in (first / "report.html").read_text(encoding="utf-8")


def test_saved_run_reloads_events_reproduces_detector_and_rejects_tampering(tmp_path):
    folder = tmp_path / "run"
    run(folder, {"generator": {"n": 600, "fraud_ratio": "0.2"}})
    verified = verify_run(folder)
    assert verified["verified"] is True
    assert verified["recomputed_event_count"] == 600
    target = folder / "decisions.jsonl"
    target.write_text(target.read_text(encoding="utf-8").replace('"score": 0', '"score": 99', 1), encoding="utf-8")
    with pytest.raises(ValueError, match="checksum"):
        verify_run(folder)


def test_lost_process_is_reported_interrupted_without_overwriting_evidence(tmp_path):
    status = {"status": "running", "stage": "generation", "pid": psutil.Process().pid, "process_started_at": 1.0}
    path = tmp_path / "status.json"
    path.write_text(json.dumps(status))
    effective = read_status(tmp_path)
    assert effective["status"] == "interrupted"
    assert effective["saved_status"] == "running"
    assert json.loads(path.read_text()) == status
    with pytest.raises(ValueError, match="incomplete"):
        verify_run(tmp_path)


def test_cli_creates_report_and_verifies_in_a_new_process(tmp_path):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"generator": {"n": 600, "fraud_ratio": "0.2"}}))
    folder = tmp_path / "cli-run"
    result = subprocess.run(
        [sys.executable, "-m", "safeflow", "run", "--config", str(config), "--output", str(folder)],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert result.returncode == 0, result.stderr
    verified = subprocess.run(
        [sys.executable, "-m", "safeflow", "verify", "--run-dir", str(folder)],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert verified.returncode == 0, verified.stderr
    assert json.loads(verified.stdout)["verified"] is True


def test_cli_preserves_unparseable_configuration(tmp_path):
    config = tmp_path / "broken.json"
    config.write_text('{"generator": broken}')
    output = tmp_path / "failed-parse"
    result = subprocess.run(
        [sys.executable, "-m", "safeflow", "run", "--config", str(config), "--output", str(output)],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert result.returncode == 1
    assert read_status(output)["status"] == "failed"
    assert (output / "requested-config.txt").read_text() == config.read_text()


def test_unusable_split_preserves_data_and_attempted_partition(tmp_path):
    folder = tmp_path / "one-class"
    with pytest.raises(ValueError, match="both classes"):
        run(folder, {"generator": {"n": 20, "fraud_ratio": "0"}})
    assert read_status(folder)["stage"] == "split"
    assert len((folder / "events.jsonl").read_text().splitlines()) == 20
    split = json.loads((folder / "split.json").read_text())
    assert split["parts"]["test"]
    assert split["validation_errors"]


def test_verification_rejects_incompatible_runtime(tmp_path):
    folder = tmp_path / "run"
    run(folder, {"generator": {"n": 600, "fraud_ratio": "0.2"}})
    path = folder / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["versions"]["python"] = "0.0.0"
    path.write_text(json.dumps(manifest))
    status = read_status(folder)
    status["manifest_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    (folder / "status.json").write_text(json.dumps(status))
    with pytest.raises(ValueError, match="runtime"):
        verify_run(folder)


def test_terminated_experiment_process_remains_inspectable(tmp_path):
    config = tmp_path / "long-run.json"
    config.write_text(json.dumps({"generator": {"n": 1000000}}))
    folder = tmp_path / "terminated-run"
    process = subprocess.Popen(
        [sys.executable, "-m", "safeflow", "run", "--config", str(config), "--output", str(folder)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    launcher = psutil.Process(process.pid)
    worker = None
    try:
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if (folder / "status.json").exists() and read_status(folder).get("stage") == "generation":
                break
            if process.poll() is not None:
                pytest.fail("child exited before interruption checkpoint")
            time.sleep(0.05)
        else:
            pytest.fail("child did not reach generation checkpoint")
        saved_status = read_status(folder)
        assert saved_status["status"] == "running", saved_status
        candidate = psutil.Process(saved_status["pid"])
        assert candidate.create_time() == saved_status["process_started_at"]
        assert candidate.pid == process.pid or process.pid in [parent.pid for parent in candidate.parents()]
        worker = candidate
        # Windows .venv python.exe may be a launcher for a separate interpreter.
        worker.terminate()
        worker.wait(timeout=5)
        process.wait(timeout=5)
        assert read_status(folder)["status"] == "interrupted"
        assert (folder / "config.json").is_file()
        assert (folder / "environment.json").is_file()
    finally:
        descendants = launcher.children(recursive=True) if launcher.is_running() else []
        owned = {child.pid: child for child in descendants}
        if worker is not None:
            owned[worker.pid] = worker
        for child in reversed(list(owned.values())):
            try:
                if child.is_running():
                    child.terminate()
                    child.wait(timeout=5)
            except psutil.NoSuchProcess:
                pass
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=5)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows denies replacement while a reader holds the file")
def test_atomic_status_update_survives_brief_windows_reader_lock(tmp_path):
    path = tmp_path / "status.json"
    path.write_text('{"status":"running"}')
    started = threading.Event()
    failures = []

    def writer():
        started.set()
        try:
            write_json(path, {"status": "succeeded"})
        except Exception as exc:
            failures.append(exc)

    with path.open("rb") as reader:
        thread = threading.Thread(target=writer)
        thread.start()
        assert started.wait(timeout=2)
        time.sleep(0.05)
        assert json.loads(reader.read()) == {"status": "running"}
    thread.join(timeout=3)
    assert not thread.is_alive()
    assert not failures
    assert json.loads(path.read_text()) == {"status": "succeeded"}


@pytest.mark.skipif(sys.platform != "win32", reason="Windows reader lock")
def test_persistent_reader_lock_surfaces_error_and_preserves_old_file(tmp_path):
    path = tmp_path / "status.json"
    path.write_text('{"status":"running"}')
    with path.open("rb") as reader:
        with pytest.raises(PermissionError):
            write_json(path, {"status": "succeeded"})
        assert json.loads(reader.read()) == {"status": "running"}
    assert json.loads(path.read_text()) == {"status": "running"}
    assert json.loads(path.with_suffix(".json.writing").read_text()) == {"status": "succeeded"}
