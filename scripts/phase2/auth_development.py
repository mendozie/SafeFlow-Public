"""Preregister, supervise and freeze the bounded H3 authentication experiment."""

# ruff: noqa: E402 - direct CLI uses the repository root.
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from threadpoolctl import threadpool_limits

from safeflow.experiment import digest, runtime_context, write_json
from scripts.phase2.order_development import reserve_output, supervise, verify_hashes

PROTOCOL = ROOT / "configs/phase2/auth-development-v1.json"
HOLDOUT = ROOT / "configs/phase2/auth-holdout-v1.json"
ARCHIVES = (
    ".local/phase2/models/access-development-13-09-2026/result.json",
    ".local/phase2/models/order-development-15-09-2026/result.json",
    "safeflow/generator.py",
    "safeflow/access_generator.py",
    "configs/phase2/quality-holdout-v1.json",
    "safeflow/recipient_generator.py",
    "scripts/phase2/recipient_training.py",
    "scripts/phase2/recipient_development.py",
    "configs/phase2/recipient-holdout-v1.json",
    ".local/phase2/models/recipient-development-15-09-2026/result.json",
)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def source_hashes():
    paths = [
        *sorted((ROOT / "safeflow").glob("*.py")),
        *sorted((ROOT / "scripts/phase2").glob("*.py")),
        PROTOCOL,
        HOLDOUT,
    ]
    return {p.relative_to(ROOT).as_posix(): digest(p) for p in paths}


def final_stage(output, records, selection, holdout):
    from scripts.phase2.auth_datasets import prepare_datasets
    from scripts.phase2.auth_training import audit_selected_final

    final_records = []
    if selection["selected"]["capability"] is not None:
        verify_final_candidate(output, selection)
        final_records = prepare_datasets(output, holdout, final=True)
    result = audit_selected_final(output, final_records, selection)
    write_json(output / "final-summary.json", result)
    return final_records, result


def verify_final_candidate(output, selection):
    if selection != read_json(output / "selection.json"):
        raise ValueError("selection differs from frozen file")
    if digest(output / "candidates.json") != selection["candidates_sha256"]:
        raise ValueError("candidate records changed after selection")
    candidates = read_json(output / "candidates.json")
    chosen = [c for c in candidates if c["candidate_id"] == selection["selected"]["capability"]]
    if len(chosen) != 1 or chosen[0]["condition"] != "capability" or not chosen[0]["validation"]["feasible"]:
        raise ValueError("final worlds require one feasible capability candidate")
    candidate = chosen[0]
    point = selection["operating_points"]["capability"]
    if (
        point["threshold"] != candidate["validation"]["threshold"]
        or point["feasible"] is not True
        or point["manifest_sha256"] != candidate["artifact"]["manifest_sha256"]
    ):
        raise ValueError("frozen operating point changed")
    directory = output / candidate["artifact"]["directory"]
    if digest(directory / "manifest.json") != point["manifest_sha256"]:
        raise ValueError("candidate manifest changed")
    manifest = read_json(directory / "manifest.json")
    if digest(directory / "pipeline.joblib") != manifest["pipeline_sha256"]:
        raise ValueError("candidate pipeline changed")


def worker(output):
    from scripts.phase2.auth_datasets import prepare_datasets
    from scripts.phase2.auth_training import run_training

    preregistration = read_json(output / "preregistration.json")
    verify_hashes(ROOT, preregistration["source_hashes"])
    with threadpool_limits(limits=1):
        records = prepare_datasets(output, preregistration["protocol"])
        write_json(
            output / "frozen.json",
            {
                "datasets": records,
                "preregistration_sha256": digest(output / "preregistration.json"),
                "final_configuration_sha256": digest(HOLDOUT),
                "final_worlds_not_generated": True,
            },
        )
        print("Twelve development datasets frozen; beginning exactly eight fits", flush=True)
        training = run_training(output, records)
        selection = read_json(output / "selection.json")
        final_records, final = final_stage(output, records, selection, preregistration["holdout"])
    if source_hashes() != preregistration["source_hashes"]:
        raise ValueError("source/configuration inventory changed during experiment")
    verify_hashes(ROOT, preregistration["archive_hashes"])
    for record in records + final_records:
        verify_hashes(output / record["path"], record["file_hashes"])
    write_json(
        output / "result.json",
        {
            "status": "completed",
            "role": "bounded synthetic H3; no banking activation",
            "training": training,
            "final": final,
            "source_dataset_and_archive_integrity": True,
            "final_configuration_sha256": digest(HOLDOUT),
            "final_worlds_consumed": bool(final_records),
        },
    )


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
            "protocol": read_json(PROTOCOL),
            "holdout": read_json(HOLDOUT),
            "source_hashes": source_hashes(),
            "environment": runtime_context(),
            "archive_hashes": {name: digest(ROOT / name) for name in ARCHIVES},
            "final_configuration_sha256": digest(HOLDOUT),
        },
    )
    resources = supervise(
        output, [sys.executable, "-B", str(Path(__file__).resolve()), "--worker", "--output", str(output)]
    )
    print(json.dumps(resources, ensure_ascii=False), flush=True)
    return 0 if resources["status"] == "succeeded" else 1


if __name__ == "__main__":
    raise SystemExit(main())
