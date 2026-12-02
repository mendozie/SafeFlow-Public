"""Preregistered E0 order ablation, with independent grouped operating points."""

# ruff: noqa: E402 - direct CLI execution needs the repository root.
import argparse
import json
import os
import subprocess
import sys
import time
from collections import defaultdict
from contextlib import ExitStack
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np
import psutil
from threadpoolctl import threadpool_limits

from safeflow.experiment import digest, runtime_context, write_json

PROTOCOL = ROOT / "configs/phase2/order-development-v1.json"
ARCHIVE = ROOT / ".local/phase2/models/access-development-13-09-2026"

CONDITIONS = ("illustrative", "shuffled", "overlap")
PREVALENCES = ("0.01", "0.05")
SEEDS = (81001, 81002, 81003)


def budget_violation(seconds, rss_bytes):
    if seconds > 1800:
        return "wall_time_limit"
    if rss_bytes > 8 * 1024**3:
        return "rss_limit"
    return None


def case_uncertainty(case_ids, labels, flags, repeats=500):
    counts = defaultdict(lambda: np.zeros(4, dtype=np.int64))
    for case, label, flag in zip(case_ids, labels, flags, strict=True):
        counts[case][int(label) * 2 + int(flag)] += 1
    if not counts:
        raise ValueError("nonempty case observations required")
    matrix = np.asarray(list(counts.values()))
    draws = np.random.default_rng(5050).integers(len(matrix), size=(repeats, len(matrix)))
    tn, fp, fn, tp = matrix[draws].sum(axis=1).T
    result = {"clusters": len(matrix), "sampling_unit": "case within one seed and prevalence", "repeats": repeats}
    for name, numerator, denominator in (
        ("recall", tp, tp + fn),
        ("precision", tp, tp + fp),
        ("false_positive_rate", fp, fp + tn),
    ):
        valid = denominator > 0
        result[name] = {
            "interval": np.quantile(numerator[valid] / denominator[valid], [0.025, 0.975]).tolist()
            if valid.any()
            else None,
            "valid_repeats": int(valid.sum()),
        }
    result["limitation"] = "conditional percentile case bootstrap; not a real-bank or across-world confidence guarantee"
    return result


def candidate_configs():
    return [
        {
            "candidate_id": f"{condition}-train{rate}-{version}-{estimator}",
            "condition": condition,
            "training_prevalence": rate,
            "validation_prevalences": PREVALENCES,
            "feature_version": version,
            "estimator": estimator,
        }
        for condition in CONDITIONS
        for rate in PREVALENCES
        for version in ("features.v5", "features.v5-seq4")
        for estimator in ("hgb", "rf")
    ]


def verify_hashes(root, expected):
    for name, checksum in expected.items():
        path = root / name
        if not path.is_file() or digest(path) != checksum:
            raise ValueError(f"frozen artifact changed: {name}")


def reserve_output(output):
    output.mkdir(parents=True, exist_ok=False)


class WindowsJob:
    """Own a process tree before its first instruction; never allow breakaway.

    Job memory limits measure commit, not RSS. RSS is deliberately sampled
    separately; the job provides lifetime ownership and a hard affinity mask.
    """

    def __init__(self, allowed):
        import ctypes
        from ctypes import wintypes

        self.ctypes = ctypes
        self.api = ctypes.WinDLL("kernel32", use_last_error=True)
        signatures = {
            "CreateJobObjectW": ([ctypes.c_void_p, wintypes.LPCWSTR], wintypes.HANDLE),
            "SetInformationJobObject": (
                [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD],
                wintypes.BOOL,
            ),
            "QueryInformationJobObject": (
                [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p],
                wintypes.BOOL,
            ),
            "AssignProcessToJobObject": ([wintypes.HANDLE, wintypes.HANDLE], wintypes.BOOL),
            "TerminateJobObject": ([wintypes.HANDLE, wintypes.UINT], wintypes.BOOL),
            "IsProcessInJob": ([wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL)], wintypes.BOOL),
            "OpenThread": ([wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], wintypes.HANDLE),
            "ResumeThread": ([wintypes.HANDLE], wintypes.DWORD),
            "CloseHandle": ([wintypes.HANDLE], wintypes.BOOL),
        }
        for name, (args, result) in signatures.items():
            function = getattr(self.api, name)
            function.argtypes, function.restype = args, result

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

        self.handle = self.api.CreateJobObjectW(None, None)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        limits = ExtendedLimits()
        self.limits = limits
        limits.basic.flags = 0x2000 | 0x10  # KILL_ON_JOB_CLOSE | AFFINITY; no breakaway flags.
        limits.basic.affinity = sum(1 << cpu for cpu in allowed)
        try:
            self.check(self.api.SetInformationJobObject(self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)))
        except BaseException:
            self.close()
            raise

    def check(self, success):
        if not success:
            raise self.ctypes.WinError(self.ctypes.get_last_error())

    def attach_and_resume(self, child):
        # Popen closes its primary thread handle, so reopen the sole suspended
        # initial thread by ID. The process cannot spawn children before assign.
        self.check(self.api.AssignProcessToJobObject(self.handle, int(child._handle)))
        threads = psutil.Process(child.pid).threads()
        if len(threads) != 1:
            raise RuntimeError("expected one initial thread in suspended worker")
        handle = self.api.OpenThread(0x0002, False, threads[0].id)  # THREAD_SUSPEND_RESUME
        self.check(handle)
        try:
            if self.api.ResumeThread(handle) == 0xFFFFFFFF:
                raise self.ctypes.WinError(self.ctypes.get_last_error())
        finally:
            self.api.CloseHandle(handle)

    def pids(self):
        ctypes = self.ctypes
        capacity = 32
        while True:
            buffer = ctypes.create_string_buffer(8 + capacity * ctypes.sizeof(ctypes.c_size_t))
            if self.api.QueryInformationJobObject(self.handle, 3, buffer, len(buffer), None):
                listed = ctypes.c_uint32.from_buffer(buffer, 4).value
                return list((ctypes.c_size_t * listed).from_buffer(buffer, 8))
            if ctypes.get_last_error() != 234:  # ERROR_MORE_DATA
                self.check(False)
            capacity *= 2

    def terminate(self):
        import _winapi
        from ctypes import wintypes

        with ExitStack() as handles:
            owned = []
            try:
                # Prevent a live worker from creating another descendant between enumeration and termination.
                self.check(
                    self.api.QueryInformationJobObject(
                        self.handle, 9, self.ctypes.byref(self.limits), self.ctypes.sizeof(self.limits), None
                    )
                )
                self.limits.basic.flags |= 0x8  # JOB_OBJECT_LIMIT_ACTIVE_PROCESS
                self.limits.basic.active_process_limit = 1
                self.check(
                    self.api.SetInformationJobObject(
                        self.handle, 9, self.ctypes.byref(self.limits), self.ctypes.sizeof(self.limits)
                    )
                )
                for pid in self.pids():
                    try:
                        handle = _winapi.OpenProcess(
                            _winapi.SYNCHRONIZE | 0x1000, False, pid
                        )  # QUERY_LIMITED_INFORMATION
                    except OSError as exc:
                        if exc.winerror == 87:  # Process already disappeared.
                            continue
                        raise
                    handles.callback(_winapi.CloseHandle, handle)
                    member = wintypes.BOOL()
                    self.check(self.api.IsProcessInJob(handle, self.handle, self.ctypes.byref(member)))
                    if member.value:
                        owned.append(handle)
            finally:
                self.check(self.api.TerminateJobObject(self.handle, 1))
            deadline = time.monotonic() + 10
            for handle in owned:
                remaining_ms = max(0, int((deadline - time.monotonic()) * 1000))
                if _winapi.WaitForSingleObject(handle, remaining_ms) != _winapi.WAIT_OBJECT_0:
                    raise RuntimeError("owned process did not finish termination")
            while self.pids() and time.monotonic() < deadline:
                time.sleep(0.01)
            if self.pids():
                raise RuntimeError("owned job did not finish termination")

    def close(self):
        if self.handle:
            self.check(self.api.CloseHandle(self.handle))
            self.handle = None


def supervise(output, command):
    """Sample RSS of an owned Windows job; preserve evidence on every exit."""
    environment = dict(os.environ)
    for key in (
        "OMP_NUM_THREADS",
        "MKL_NUM_THREADS",
        "OPENBLAS_NUM_THREADS",
        "BLIS_NUM_THREADS",
        "NUMEXPR_NUM_THREADS",
    ):
        environment[key] = "1"
    environment["PYTHONUTF8"] = "1"
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    supervisor = psutil.Process()
    original_affinity = supervisor.cpu_affinity()
    allowed = original_affinity[:4]
    started, peak = time.monotonic(), 0
    violation = error = returncode = None
    child = job = None
    descendants_after_exit = False
    try:
        supervisor.cpu_affinity(allowed)
        job = WindowsJob(allowed)
        with (output / "worker.log").open("w", encoding="utf-8") as log:
            child = subprocess.Popen(
                command,
                cwd=ROOT,
                env=environment,
                stdout=log,
                stderr=subprocess.STDOUT,
                creationflags=0x00000004 | subprocess.CREATE_NO_WINDOW,  # CREATE_SUSPENDED
            )
            job.attach_and_resume(child)
            while True:
                pids = job.pids()
                rss = supervisor.memory_info().rss
                for pid in pids:
                    try:
                        rss += psutil.Process(pid).memory_info().rss
                    except psutil.NoSuchProcess:
                        pass
                peak = max(peak, rss)
                violation = budget_violation(time.monotonic() - started, rss)
                if violation:
                    break
                returncode = child.poll()
                if returncode is not None:
                    descendants_after_exit = bool(job.pids())
                    break
                time.sleep(0.25)
    except BaseException as exc:
        error = f"{type(exc).__name__}: {exc}"
    finally:
        # Terminate the job even if monitoring failed, the launcher exited, or
        # descendants became orphaned between samples. Only owned handles act.
        if job is not None:
            try:
                job.terminate()
            except BaseException as exc:
                error = error or f"cleanup {type(exc).__name__}: {exc}"
            finally:
                try:
                    job.close()
                except BaseException as exc:
                    error = error or f"job close {type(exc).__name__}: {exc}"
        if child is not None:
            # Covers launch success followed by failure before assignment.
            try:
                if child.poll() is None:
                    child.kill()
                final_code = child.wait(timeout=10)
                if returncode is None:
                    returncode = final_code
            except BaseException as exc:
                error = error or f"worker cleanup {type(exc).__name__}: {exc}"
        try:
            supervisor.cpu_affinity(original_affinity)
        except BaseException as exc:
            error = error or f"affinity restore {type(exc).__name__}: {exc}"
    report = {
        "status": "succeeded"
        if returncode == 0 and violation is None and error is None and not descendants_after_exit
        else "incomplete",
        "returncode": returncode,
        "limit_exceeded": violation,
        "monitor_error": error,
        "descendants_after_worker_exit": descendants_after_exit,
        "elapsed_seconds": time.monotonic() - started,
        "peak_rss_bytes": peak,
        "cpu_affinity": allowed,
        "numerical_threads": 1,
        "sampling_interval_seconds": 0.25,
        "rss_scope": "supervisor plus complete owned Windows job; sampled sum of RSS, not commit",
        "ownership": "suspended launch assigned before resume; non-breakaway job with kill-on-close",
    }
    write_json(output / "resources.json", report)
    return report


def source_hashes():
    paths = [*sorted((ROOT / "safeflow").glob("*.py")), *sorted((ROOT / "scripts/phase2").glob("*.py"))]
    paths.extend([PROTOCOL, ROOT / "configs/phase2/access-development-v1.json"])
    return {path.relative_to(ROOT).as_posix(): digest(path) for path in paths}


def worker(output):
    from scripts.phase2.order_datasets import prepare_datasets
    from scripts.phase2.order_training import run_training

    psutil.Process().cpu_affinity(psutil.Process().cpu_affinity()[:4])
    preregistration = json.loads((output / "preregistration.json").read_text(encoding="utf-8"))
    verify_hashes(ROOT, preregistration["source_hashes"])
    with threadpool_limits(limits=1):
        records = prepare_datasets(output)
        frozen = {"datasets": records, "preregistration_sha256": digest(output / "preregistration.json")}
        write_json(output / "frozen.json", frozen)
        print("All datasets frozen; beginning exactly 24 fits", flush=True)
        result = run_training(output, records)
    verify_hashes(ROOT, preregistration["source_hashes"])
    if source_hashes() != preregistration["source_hashes"]:
        raise ValueError("source file inventory changed during E0")
    for record in records:
        verify_hashes(output / record["path"], record["file_hashes"])
        for key in ("archive_hash_match", "source_archive_hash_match"):
            archive_match = record.get(key)
            if archive_match is not None:
                verify_hashes(ARCHIVE / "datasets" / archive_match["archive_dataset"], archive_match["files"])
    if digest(ARCHIVE / "result.json") != preregistration["prior_archive_result_sha256"]:
        raise ValueError("original archive result changed during E0")
    write_json(output / "result.json", {**result, "source_and_dataset_integrity": True})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    output = args.output.resolve()
    if args.worker:
        worker(output)
        return 0
    reserve_output(output)
    write_json(
        output / "preregistration.json",
        {
            "protocol": json.loads(PROTOCOL.read_text(encoding="utf-8")),
            "source_hashes": source_hashes(),
            "environment": runtime_context(),
            "candidates": candidate_configs(),
            "prior_archive_result_sha256": digest(ARCHIVE / "result.json"),
        },
    )
    report = supervise(
        output, [sys.executable, "-B", str(Path(__file__).resolve()), "--worker", "--output", str(output)]
    )
    print(json.dumps(report, ensure_ascii=False), flush=True)
    return 0 if report["status"] == "succeeded" else 1


if __name__ == "__main__":
    raise SystemExit(main())
