import pytest

from scripts.phase2.order_development import budget_violation, candidate_configs, case_uncertainty


def test_frozen_sources_detect_removed_and_changed_files(tmp_path):
    import pytest

    from safeflow.experiment import digest
    from scripts.phase2.order_development import verify_hashes

    source = tmp_path / "source.py"
    source.write_text("first")
    frozen = {"source.py": digest(source)}
    verify_hashes(tmp_path, frozen)
    source.write_text("second")
    with pytest.raises(ValueError, match="source.py"):
        verify_hashes(tmp_path, frozen)
    source.unlink()
    with pytest.raises(ValueError, match="source.py"):
        verify_hashes(tmp_path, frozen)


def test_preregistration_matches_the_approved_fixed_candidate_budget():
    import json

    from scripts.phase2.order_development import PROTOCOL

    protocol = json.loads(PROTOCOL.read_text(encoding="utf-8"))
    assert protocol["fit_count"] == 24
    assert protocol["seeds"] == [81001, 81002, 81003]
    assert protocol["prevalences"] == ["0.01", "0.05"]
    assert protocol["resources"] == {"cpu_threads": 4, "rss_bytes": 8589934592, "wall_seconds": 1800}
    assert protocol["permutation"]["namespace"] == "order-ablation-v1"


def test_supervisor_preserves_failed_child_output_and_reports_incomplete(tmp_path):
    import sys

    from scripts.phase2.order_development import supervise

    result = supervise(tmp_path, [sys.executable, "-c", "print('evidence', flush=True); raise SystemExit(3)"])
    assert result["status"] == "incomplete"
    assert result["returncode"] == 3
    assert "evidence" in (tmp_path / "worker.log").read_text(encoding="utf-8")
    assert result["peak_rss_bytes"] > 0


def test_output_reservation_never_overwrites_an_existing_run(tmp_path):
    import pytest

    from scripts.phase2.order_development import reserve_output

    with pytest.raises(FileExistsError):
        reserve_output(tmp_path)
    path = tmp_path / "new-run"
    reserve_output(path)
    assert path.is_dir()


def test_fixed_budget_trains_on_each_prevalence_but_compares_across_both():
    candidates = candidate_configs()
    assert len(candidates) == 24
    assert len({row["candidate_id"] for row in candidates}) == 24
    for condition in ("illustrative", "shuffled", "overlap"):
        selected = [row for row in candidates if row["condition"] == condition]
        assert len(selected) == 8
        assert {row["training_prevalence"] for row in selected} == {"0.01", "0.05"}
        assert {row["validation_prevalences"] for row in selected} == {("0.01", "0.05")}


def test_limits_stop_over_budget_without_reducing_data():
    assert budget_violation(1801, 10) == "wall_time_limit"
    assert budget_violation(2, 8 * 1024**3 + 1) == "rss_limit"
    assert budget_violation(1800, 8 * 1024**3) is None


def test_uncertainty_resamples_cases_and_keeps_undefined_precision_visible():
    result = case_uncertainty(["a", "a", "b", "b"], [1, 1, 0, 0], [False] * 4)
    assert result["clusters"] == 2
    assert result["precision"]["interval"] is None
    assert result["recall"]["interval"] == [0.0, 0.0]
    assert result["sampling_unit"] == "case within one seed and prevalence"


def test_supervisor_owns_descendants_after_worker_exit(tmp_path):
    import _winapi
    import os
    import sys

    import psutil

    from scripts.phase2.order_development import supervise

    for exit_code in (0, 3):
        output = tmp_path / str(exit_code)
        output.mkdir()
        handle_file = output / "descendant.handle"
        # A handle acquired while the sleeper is alive identifies that exact process even after PID reuse.
        descendant = f"""
import _winapi as win
import time
from pathlib import Path

observer = win.OpenProcess(win.PROCESS_DUP_HANDLE, False, {os.getpid()})
process = win.GetCurrentProcess()
try:
    handle = win.DuplicateHandle(process, process, observer, win.SYNCHRONIZE | 0x0001, False)  # PROCESS_TERMINATE
finally:
    win.CloseHandle(observer)
pending = Path({str(handle_file.with_suffix(".tmp"))!r})
pending.write_text(str(handle))
pending.replace({str(handle_file)!r})
time.sleep(20)
"""
        command = (
            "import subprocess,sys,time; from pathlib import Path; "
            f"subprocess.Popen([sys.executable,'-c',{descendant!r}]); "
            f"p=Path({str(handle_file)!r}); "
            "\nwhile not p.exists(): time.sleep(0.01)\n"
            f"time.sleep({0 if exit_code == 0 else 0.5}); raise SystemExit({exit_code})"
        )
        before = psutil.Process().cpu_affinity()
        try:
            result = supervise(output, [sys.executable, "-c", command])
            handle = int(handle_file.read_text())
            assert _winapi.WaitForSingleObject(handle, 0) == _winapi.WAIT_OBJECT_0, "descendant still executing"
            assert result["status"] == "incomplete"
            assert result["descendants_after_worker_exit"]
            assert result["monitor_error"] is None
            assert psutil.Process().cpu_affinity() == before
        finally:
            if handle_file.exists():
                handle = int(handle_file.read_text())
                try:
                    if _winapi.WaitForSingleObject(handle, 0) == _winapi.WAIT_TIMEOUT:
                        try:
                            _winapi.TerminateProcess(handle, 1)
                        except PermissionError:
                            # TerminateProcess can deny a second termination while the first is still pending.
                            pass
                        assert _winapi.WaitForSingleObject(handle, 5000) == _winapi.WAIT_OBJECT_0
                finally:
                    _winapi.CloseHandle(handle)


def test_monitor_failure_terminates_job_and_restores_supervisor_affinity(tmp_path, monkeypatch):
    import json
    import sys

    import psutil

    from scripts.phase2 import order_development as runner

    pid_file = tmp_path / "worker.json"
    before = psutil.Process().cpu_affinity()
    command = (
        "import json,os,time,psutil; from pathlib import Path; "
        f"Path({str(pid_file)!r}).write_text(json.dumps([os.getpid(),psutil.Process().create_time(),psutil.Process().cpu_affinity()])); "
        "time.sleep(20)"
    )

    def monitoring_failure(seconds, rss):
        if pid_file.exists():
            raise OSError("injected monitor failure")
        return None

    monkeypatch.setattr(runner, "budget_violation", monitoring_failure)
    result = runner.supervise(tmp_path, [sys.executable, "-c", command])
    assert result["status"] == "incomplete"
    assert "injected monitor failure" in result["monitor_error"]
    assert json.loads((tmp_path / "resources.json").read_text())["status"] == "incomplete"
    assert psutil.Process().cpu_affinity() == before
    pid, created, affinity = json.loads(pid_file.read_text())
    assert affinity == before[:4]
    try:
        process = psutil.Process(pid)
    except psutil.NoSuchProcess:
        pass
    else:
        assert process.create_time() != created or not process.is_running()


def test_failed_launch_still_saves_incomplete_report(tmp_path):
    from scripts.phase2.order_development import supervise

    result = supervise(tmp_path, [str(tmp_path / "nonexistent.exe")])
    assert result["status"] == "incomplete"
    assert result["returncode"] is None
    assert "FileNotFoundError" in result["monitor_error"]
    assert (tmp_path / "resources.json").is_file()


def test_clean_fast_worker_exit_is_successful(tmp_path):
    import sys

    from scripts.phase2.order_development import supervise

    result = supervise(tmp_path, [sys.executable, "-c", "print('done')"])
    assert result["status"] == "succeeded"
    assert result["returncode"] == 0
    assert result["descendants_after_worker_exit"] is False


@pytest.mark.parametrize("mutated", [None, "dataset", "result"])
@pytest.mark.parametrize("archive_key", ["archive_hash_match", "source_archive_hash_match"])
def test_worker_rejects_archive_mutation_before_reporting_success(tmp_path, monkeypatch, mutated, archive_key):
    import json

    import psutil

    from safeflow.experiment import digest
    from scripts.phase2 import order_datasets, order_training
    from scripts.phase2 import order_development as runner

    archive = tmp_path / "archive"
    dataset = archive / "datasets" / "illustrative-complete-seed81001"
    dataset.mkdir(parents=True)
    original = archive / "result.json"
    original.write_text("original")
    events = dataset / "events.jsonl"
    events.write_text("original events")
    output = tmp_path / "output"
    output.mkdir()
    (output / "datasets" / "current").mkdir(parents=True)
    (output / "preregistration.json").write_text(
        json.dumps({"source_hashes": {}, "prior_archive_result_sha256": digest(original)})
    )
    records = [
        {
            "path": "datasets/current",
            "file_hashes": {},
            archive_key: {"matched": True, "archive_dataset": dataset.name, "files": {"events.jsonl": digest(events)}},
        }
    ]
    monkeypatch.setattr(runner, "ARCHIVE", archive)
    monkeypatch.setattr(runner, "source_hashes", lambda: {})
    monkeypatch.setattr(order_datasets, "prepare_datasets", lambda output: records)

    def train(output, records):
        if mutated == "result":
            original.write_text("changed")
        elif mutated == "dataset":
            events.write_text("changed events")
        return {"status": "succeeded"}

    monkeypatch.setattr(order_training, "run_training", train)
    affinity = psutil.Process().cpu_affinity()
    try:
        if mutated is None:
            runner.worker(output)
            assert json.loads((output / "result.json").read_text())["source_and_dataset_integrity"] is True
        else:
            with pytest.raises(ValueError, match="archive|events.jsonl"):
                runner.worker(output)
            assert not (output / "result.json").exists()
    finally:
        psutil.Process().cpu_affinity(affinity)


def test_job_close_failure_keeps_incomplete_resource_report(tmp_path, monkeypatch):
    import sys

    from scripts.phase2 import order_development as runner

    close = runner.WindowsJob.close

    def close_then_fail(job):
        close(job)
        raise OSError("injected close failure")

    monkeypatch.setattr(runner.WindowsJob, "close", close_then_fail)
    result = runner.supervise(tmp_path, [sys.executable, "-c", "pass"])
    assert result["status"] == "incomplete"
    assert "injected close failure" in result["monitor_error"]
    assert (tmp_path / "resources.json").is_file()
