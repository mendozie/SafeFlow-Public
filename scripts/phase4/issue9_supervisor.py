"""Own one bounded #9 worker tree and retain resource evidence on every exit."""

import ctypes
import os
import shutil
import subprocess
import time
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

import psutil

from safeflow.experiment import write_json
from scripts.phase2.order_development import WindowsJob

ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class ResourceLimits:
    logical_cpu_affinity: int
    numerical_library_threads: int
    sampled_total_rss_bytes: int
    windows_job_commit_bytes: int
    minimum_free_ram_before_start_bytes: int
    minimum_free_disk_before_start_bytes: int
    maximum_new_output_bytes: int
    sampling_interval_seconds: float
    per_fit_wall_seconds: float
    total_wall_seconds: float
    max_simultaneous_fit_workers: int

    @classmethod
    def from_protocol(cls, values):
        result = cls(**{name: values[name] for name in cls.__dataclass_fields__})
        if (
            result.logical_cpu_affinity < 1
            or result.numerical_library_threads < 1
            or result.max_simultaneous_fit_workers != 1
            or result.sampled_total_rss_bytes <= 0
            or result.windows_job_commit_bytes <= 0
            or result.maximum_new_output_bytes <= 0
            or result.sampling_interval_seconds <= 0
            or result.per_fit_wall_seconds <= 0
            or result.total_wall_seconds <= 0
            or result.minimum_free_ram_before_start_bytes < 0
            or result.minimum_free_disk_before_start_bytes < 0
        ):
            raise ValueError("invalid issue #9 resource limits")
        return result


def _output_size(output):
    return sum(path.stat().st_size for path in output.rglob("*") if path.is_file())


def check_preflight(output, limits):
    """Reject a stage before launch if the host or output is outside the bound."""
    output = Path(output)
    disk_root = output if output.exists() else output.parent
    if psutil.virtual_memory().available < limits.minimum_free_ram_before_start_bytes:
        raise ValueError("free_ram_below_minimum")
    if shutil.disk_usage(disk_root).free < limits.minimum_free_disk_before_start_bytes:
        raise ValueError("free_disk_below_minimum")
    if output.exists() and _output_size(output) > limits.maximum_new_output_bytes:
        raise ValueError("output_size_limit")


class _LimitedWindowsJob(WindowsJob):
    """Use the historical suspended launch mechanism with a hard commit ceiling."""

    def __init__(self, allowed, commit_bytes):
        super().__init__(allowed)

        class BasicLimits(ctypes.Structure):
            _fields_ = [
                ("process_time", ctypes.c_int64),
                ("job_time", ctypes.c_int64),
                ("flags", wintypes.DWORD),
                ("minimum_working_set", ctypes.c_size_t),
                ("maximum_working_set", ctypes.c_size_t),
                ("active_process_limit", wintypes.DWORD),
                ("affinity", ctypes.c_size_t),
                ("priority", wintypes.DWORD),
                ("scheduling", wintypes.DWORD),
            ]

        class ExtendedLimits(ctypes.Structure):
            _fields_ = [
                ("basic", BasicLimits),
                ("io_counters", ctypes.c_uint64 * 6),
                ("process_memory", ctypes.c_size_t),
                ("job_memory", ctypes.c_size_t),
                ("peak_process_memory", ctypes.c_size_t),
                ("peak_job_memory", ctypes.c_size_t),
            ]

        limits = ExtendedLimits()
        limits.basic.flags = 0x2000 | 0x10 | 0x200  # kill on close, affinity, job commit memory
        limits.basic.affinity = sum(1 << cpu for cpu in allowed)
        limits.job_memory = commit_bytes
        try:
            self.check(self.api.SetInformationJobObject(self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)))
            effective = ExtendedLimits()
            self.check(
                self.api.QueryInformationJobObject(
                    self.handle, 9, ctypes.byref(effective), ctypes.sizeof(effective), None
                )
            )
            if effective.job_memory != commit_bytes or not effective.basic.flags & 0x200:
                raise RuntimeError("Windows Job commit ceiling was not applied")
        except BaseException:
            self.close()
            raise


def supervise_stage(output, command, *, limits, stage, total_started, is_fit=False):
    """Run one process tree; return an incomplete report on any breach or worker error."""
    output = Path(output).resolve()
    if not stage or any(
        char not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for char in stage
    ):
        raise ValueError("stage must be a simple file-safe identifier")
    if not output.is_dir():
        raise ValueError("existing absolute run output required")
    try:
        check_preflight(output, limits)
        if time.monotonic() - total_started >= limits.total_wall_seconds:
            raise ValueError("total_wall_time_limit")
        allowed = psutil.Process().cpu_affinity()[: limits.logical_cpu_affinity]
        if len(allowed) != limits.logical_cpu_affinity:
            raise ValueError("insufficient_cpu_affinity")
    except (OSError, ValueError) as exc:
        reason = str(exc) if isinstance(exc, ValueError) else f"{type(exc).__name__}: {exc}"
        report = {
            "status": "incomplete",
            "stage": stage,
            "returncode": None,
            "reason": reason,
            "limit_exceeded": reason,
            "monitor_error": None,
            "descendants_after_worker_exit": False,
            "descendants_after_cleanup": False,
            "elapsed_seconds": 0.0,
            "peak_rss_bytes": 0,
            "cpu_affinity": [],
            "numerical_threads": limits.numerical_library_threads,
            "job_commit_limit_bytes": limits.windows_job_commit_bytes,
            "sampling_interval_seconds": limits.sampling_interval_seconds,
            "stdout_stderr_path": None,
            "rss_scope": "supervisor plus complete owned Windows job; sampled total RSS",
        }
        write_json(output / f"resources-{stage}.json", report)
        return report
    env = dict(os.environ)
    for name in (
        "OMP_NUM_THREADS",
        "MKL_NUM_THREADS",
        "OPENBLAS_NUM_THREADS",
        "BLIS_NUM_THREADS",
        "NUMEXPR_NUM_THREADS",
    ):
        env[name] = str(limits.numerical_library_threads)
    env["PYTHONUTF8"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    started = time.monotonic()
    peak = 0
    violation = error = returncode = None
    child = job = None
    descendants_after_worker_exit = descendants_after_cleanup = False
    log_path = output / f"worker-{stage}.log"
    try:
        job = _LimitedWindowsJob(allowed, limits.windows_job_commit_bytes)
        with log_path.open("w", encoding="utf-8") as log:
            child = subprocess.Popen(
                command,
                cwd=ROOT,
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
                creationflags=0x00000004 | subprocess.CREATE_NO_WINDOW,
            )
            job.attach_and_resume(child)
            while True:
                rss = psutil.Process().memory_info().rss
                for pid in job.pids():
                    try:
                        rss += psutil.Process(pid).memory_info().rss
                    except psutil.NoSuchProcess:
                        pass
                peak = max(peak, rss)
                elapsed = time.monotonic() - started
                total_elapsed = time.monotonic() - total_started
                if rss > limits.sampled_total_rss_bytes:
                    violation = "rss_limit"
                elif _output_size(output) > limits.maximum_new_output_bytes:
                    violation = "output_size_limit"
                elif shutil.disk_usage(output).free < limits.minimum_free_disk_before_start_bytes:
                    violation = "free_disk_below_minimum"
                elif is_fit and elapsed > limits.per_fit_wall_seconds:
                    violation = "fit_wall_time_limit"
                elif total_elapsed > limits.total_wall_seconds:
                    violation = "total_wall_time_limit"
                if violation:
                    break
                returncode = child.poll()
                if returncode is not None:
                    descendants_after_worker_exit = bool(job.pids())
                    break
                time.sleep(limits.sampling_interval_seconds)
    except BaseException as exc:
        error = f"{type(exc).__name__}: {exc}"
    finally:
        if job is not None:
            try:
                job.terminate()
                deadline = time.monotonic() + 10
                while job.pids() and time.monotonic() < deadline:
                    time.sleep(0.01)
                descendants_after_cleanup = bool(job.pids())
                if descendants_after_cleanup:
                    raise RuntimeError("owned job did not finish termination")
            except BaseException as exc:
                error = error or f"cleanup {type(exc).__name__}: {exc}"
            finally:
                try:
                    job.close()
                except BaseException as exc:
                    error = error or f"job close {type(exc).__name__}: {exc}"
        if child is not None:
            try:
                if child.poll() is None:
                    child.kill()
                code = child.wait(timeout=10)
                if returncode is None:
                    returncode = code
            except BaseException as exc:
                error = error or f"worker cleanup {type(exc).__name__}: {exc}"
    report = {
        "status": "succeeded"
        if returncode == 0 and violation is None and error is None and not descendants_after_worker_exit
        else "incomplete",
        "stage": stage,
        "returncode": returncode,
        "reason": violation
        or error
        or ("descendants_after_worker_exit" if descendants_after_worker_exit else None)
        or (f"worker_exit_{returncode}" if returncode != 0 else None),
        "limit_exceeded": violation,
        "monitor_error": error,
        "descendants_after_worker_exit": descendants_after_worker_exit,
        "descendants_after_cleanup": descendants_after_cleanup,
        "elapsed_seconds": time.monotonic() - started,
        "peak_rss_bytes": peak,
        "cpu_affinity": allowed,
        "numerical_threads": limits.numerical_library_threads,
        "job_commit_limit_bytes": limits.windows_job_commit_bytes,
        "sampling_interval_seconds": limits.sampling_interval_seconds,
        "stdout_stderr_path": log_path.relative_to(output).as_posix(),
        "rss_scope": "supervisor plus complete owned Windows job; sampled total RSS",
    }
    write_json(output / f"resources-{stage}.json", report)
    return report
