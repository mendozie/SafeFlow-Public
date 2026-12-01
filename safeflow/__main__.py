"""Command-line entry point for local phase-two experiments."""

import argparse
import json
import sys
from pathlib import Path

from safeflow.experiment import read_status, run, runtime_context, verify_run, write_json


def main():
    parser = argparse.ArgumentParser(description="SafeFlow rule experiments")
    subparsers = parser.add_subparsers(dest="command", required=True)
    run_parser = subparsers.add_parser("run")
    run_parser.add_argument("--config", required=True)
    run_parser.add_argument("--output", required=True)
    for name in ("verify", "status"):
        child = subparsers.add_parser(name)
        child.add_argument("--run-dir", required=True)
    args = parser.parse_args()
    try:
        if args.command == "run":
            raw = None
            try:
                raw = Path(args.config).read_text(encoding="utf-8-sig")
                config = json.loads(raw)
            except (ValueError, OSError) as exc:
                output = Path(args.output)
                output.mkdir(parents=True, exist_ok=False)
                write_json(output / "environment.json", runtime_context())
                if raw is not None:
                    (output / "requested-config.txt").write_text(raw, encoding="utf-8")
                write_json(
                    output / "status.json",
                    {
                        "status": "failed",
                        "stage": "configuration_read",
                        "error_type": type(exc).__name__,
                        "message": str(exc),
                    },
                )
                raise
            result = run(Path(args.output), config)
            result = {
                "status": result["status"],
                "rows": result["rows"],
                "fraud_rows": result["fraud_rows"],
                "test_metrics": result["test_metrics"],
                "report": str(Path(args.output) / "report.html"),
            }
        elif args.command == "verify":
            result = verify_run(Path(args.run_dir))
        else:
            result = read_status(Path(args.run_dir))
        print(json.dumps(result, ensure_ascii=True, allow_nan=False))
        return 0
    except (ValueError, OSError) as exc:
        print(json.dumps({"error": type(exc).__name__, "message": str(exc)}, ensure_ascii=True), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
