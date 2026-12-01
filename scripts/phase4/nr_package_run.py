"""Bounded execution of the approved zero-fit diagnostic package."""

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

from scripts.phase4.issue9_supervisor import ResourceLimits, supervise_stage

ROOT = Path(__file__).resolve().parents[2]


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def validate_storage(archive, output, temporary):
    archive, output, temporary = (Path(p).resolve() for p in (archive, output, temporary))
    if output.is_relative_to(archive) or archive.is_relative_to(output):
        raise ValueError("output overlaps historical archive")
    if not temporary.is_relative_to(output) or temporary == output:
        raise ValueError("temporary directory must be inside output")


def validate_registration(root, protocol, registration):
    if digest(protocol) != registration["protocol_sha256"]:
        raise ValueError("protocol hash mismatch")
    root = Path(root).resolve()
    if not registration["sources"]:
        raise ValueError("missing source registration")
    for name, expected in registration["sources"].items():
        path = (root / name).resolve()
        if not path.is_relative_to(root) or digest(path) != expected:
            raise ValueError(f"source hash mismatch: {name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--stage", required=True, choices=("nr01", "nr02"))
    args = parser.parse_args()
    output = args.output.resolve(strict=True)
    config = json.loads((output / "local-config.json").read_text(encoding="utf-8"))
    archive, temporary = Path(config["archive"]), output / "tmp"
    validate_storage(archive, output, temporary)
    temporary.mkdir(exist_ok=True)
    if temporary.resolve() != Path(config["temporary"]).resolve():
        raise ValueError("temporary directory differs from local configuration")
    protocol_path = output / "protocol.json"
    registration = json.loads((output / "registration.json").read_text(encoding="utf-8"))
    validate_registration(ROOT, protocol_path, registration)
    protocol = json.loads(protocol_path.read_text(encoding="utf-8"))
    if protocol["fit_budget"] != 0 or protocol["final_allowed"]:
        raise ValueError("only zero-fit closed-final package supported")
    if Path(sys.executable).resolve() != Path(config["python"]).resolve():
        raise ValueError("registered interpreter required")
    if sys.platform != "win32":
        raise ValueError("Windows Job supervision required")
    import msvcrt

    # OS-held byte lock releases on exit, including crashes; the evidence file remains.
    with (output / "worker.lock").open("a+b") as lock:
        lock.seek(0, 2)
        if lock.tell() == 0:
            lock.write(b"0")
            lock.flush()
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        stage_output = output / args.stage
        if stage_output.exists():
            raise ValueError("stage already attempted; preserve evidence, no automatic rerun")
        limits = ResourceLimits.from_protocol(protocol["resources"] | {
            "total_wall_seconds": protocol["stage_seconds"][args.stage],
        })
        os.environ["TEMP"] = os.environ["TMP"] = str(temporary)
        os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
        stage_output.mkdir()
        module = "nr_null_control" if args.stage == "nr01" else "nr_frozen_diagnosis"
        command = [sys.executable, "-B", "-m", f"scripts.phase4.{module}",
                   "--output", str(stage_output), "--protocol", str(protocol_path)]
        if args.stage == "nr02":
            command += ["--archive", str(archive.resolve(strict=True))]
        report = supervise_stage(output, command, limits=limits, stage=args.stage,
                                 total_started=time.monotonic(), is_fit=False)
        validate_registration(ROOT, protocol_path, registration)
        print(json.dumps(report, ensure_ascii=False), flush=True)
        return 0 if report["status"] == "succeeded" else 1


if __name__ == "__main__":
    raise SystemExit(main())
