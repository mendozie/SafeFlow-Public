"""Bounded #9 execution must fail closed and leave a readable resource record."""

import json
import sys
import time

import pytest

from scripts.phase4.issue9_supervisor import ResourceLimits, check_preflight, supervise_stage


def limits(**overrides):
    values = {
        "logical_cpu_affinity": 4,
        "numerical_library_threads": 1,
        "sampled_total_rss_bytes": 5 * 1024**3,
        "windows_job_commit_bytes": 6 * 1024**3,
        "minimum_free_ram_before_start_bytes": 10 * 1024**3,
        "minimum_free_disk_before_start_bytes": 20 * 1024**3,
        "maximum_new_output_bytes": 8 * 1024**3,
        "sampling_interval_seconds": 0.25,
        "per_fit_wall_seconds": 900,
        "total_wall_seconds": 10800,
        "max_simultaneous_fit_workers": 1,
    }
    values.update(overrides)
    return ResourceLimits.from_protocol(values)


def test_preflight_rejects_insufficient_free_resources(tmp_path):
    with pytest.raises(ValueError, match="free_ram_below_minimum"):
        check_preflight(tmp_path, limits(minimum_free_ram_before_start_bytes=2**63))
    with pytest.raises(ValueError, match="free_disk_below_minimum"):
        check_preflight(
            tmp_path, limits(minimum_free_ram_before_start_bytes=0, minimum_free_disk_before_start_bytes=2**63)
        )


def test_output_limit_refuses_launch_and_preserves_reason(tmp_path):
    (tmp_path / "archive.bin").write_bytes(b"frozen archive")
    result = supervise_stage(
        tmp_path,
        [sys.executable, "-c", "print('must not run')"],
        limits=limits(
            minimum_free_ram_before_start_bytes=0,
            minimum_free_disk_before_start_bytes=0,
            maximum_new_output_bytes=10,
        ),
        stage="oversized",
        total_started=time.monotonic(),
    )
    assert result["status"] == "incomplete"
    assert result["reason"] == "output_size_limit"
    assert not (tmp_path / "worker-oversized.log").exists()
    assert json.loads((tmp_path / "resources-oversized.json").read_text(encoding="utf-8")) == result


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Job Object")
def test_supervised_worker_finishes_with_bounded_process_tree(tmp_path):
    constraints = limits(minimum_free_ram_before_start_bytes=0, minimum_free_disk_before_start_bytes=0)
    result = supervise_stage(
        tmp_path,
        [sys.executable, "-c", "print('bounded')"],
        limits=constraints,
        stage="smoke",
        total_started=time.monotonic(),
    )
    assert result["status"] == "succeeded"
    assert result["cpu_affinity"] and len(result["cpu_affinity"]) <= 4
    assert result["peak_rss_bytes"] > 0
    assert result["job_commit_limit_bytes"] == 6 * 1024**3
    assert json.loads((tmp_path / "resources-smoke.json").read_text(encoding="utf-8")) == result


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Job Object")
def test_fit_timeout_stops_worker_and_preserves_limit_evidence(tmp_path):
    constraints = limits(
        minimum_free_ram_before_start_bytes=0,
        minimum_free_disk_before_start_bytes=0,
        per_fit_wall_seconds=0.2,
        sampling_interval_seconds=0.02,
    )
    result = supervise_stage(
        tmp_path,
        [sys.executable, "-c", "import time; time.sleep(5)"],
        limits=constraints,
        stage="fit-timeout",
        total_started=time.monotonic(),
        is_fit=True,
    )
    assert result["status"] == "incomplete"
    assert result["limit_exceeded"] == "fit_wall_time_limit"
    assert result["descendants_after_cleanup"] is False
    assert json.loads((tmp_path / "resources-fit-timeout.json").read_text(encoding="utf-8")) == result
