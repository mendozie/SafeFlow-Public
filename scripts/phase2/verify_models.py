"""Frozen replication and fresh-seed matrix; do not tune from this output."""

import argparse
import json
import statistics
import subprocess
import sys
from pathlib import Path


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    summary = {
        "status": "running",
        "runs": [],
        "protocol": "fixed before training; old seeds replication, fresh seeds independent draws of same generator",
    }
    save(output / "summary.json", summary)

    def launch(name, config, failed=False):
        config_file = output / f"{name}.config.json"
        save(config_file, config)
        process = subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                "-m",
                "safeflow.ml_experiment",
                "run",
                "--config",
                str(config_file),
                "--output",
                str(output / name),
            ],
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        (output / f"{name}.stdout.txt").write_text(process.stdout, encoding="utf-8")
        (output / f"{name}.stderr.txt").write_text(process.stderr, encoding="utf-8")
        if failed:
            status = load(output / name / "status.json")
            assert process.returncode != 0 and status["status"] == "failed"
            return status
        if process.returncode:
            raise AssertionError(f"failed {name}: {process.stderr[-2000:]}")
        verify = subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "safeflow.ml_experiment", "verify", "--run-dir", str(output / name)],
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        (output / f"{name}.verify.txt").write_text(verify.stdout + verify.stderr, encoding="utf-8")
        assert verify.returncode == 0, verify.stderr
        verification = json.loads(verify.stdout)
        assert verification["verified"] and verification["max_score_difference"] <= 1e-12
        return load(output / name / "result.json")

    try:
        for size, seed in [(n, s) for n in (3000, 30000) for s in (42, 43, 44)] + [
            (30000, s) for s in (1042, 1043, 1044)
        ]:
            name = f"n{size}-seed{seed}"
            config = load(root / "configs/phase2/models.json")
            config["experiment"]["generator"].update(n=size, seed=seed)
            result = launch(name, config)
            repeat = launch(name + "-repeat", config)
            assert result["models"] == repeat["models"]
            assert result["selected_model"] == repeat["selected_model"]
            for filename in ["events.jsonl", "features.jsonl", "truth.jsonl"]:
                assert (output / name / "dataset" / filename).read_bytes() == (
                    output / (name + "-repeat") / "dataset" / filename
                ).read_bytes()
            for candidate in result["models"]:
                assert (output / name / f"{candidate}-predictions.jsonl").read_bytes() == (
                    output / (name + "-repeat") / f"{candidate}-predictions.jsonl"
                ).read_bytes()
            summary["runs"].append(
                {
                    "name": name,
                    "rows": size,
                    "seed": seed,
                    "cohort": "fresh" if seed >= 1000 else "replication",
                    "repeat_equal": True,
                    "reload_verified": True,
                    "selected_model": result["selected_model"],
                    "split_sizes": result["split_sizes"],
                    "models": {
                        candidate: {
                            key: row[key] for key in ("test_metrics", "validation_metrics", "threshold", "groups")
                        }
                        | {"brier_score": row.get("brier_score")}
                        for candidate, row in result["models"].items()
                    },
                    "resources": result["resources"],
                }
            )
            save(output / "summary.json", summary)
            print(
                json.dumps({"completed": name, "selected": result["selected_model"], "repeat_equal": True}), flush=True
            )
        noise_config = load(root / "configs/phase2/models.json")
        noise_config["experiment"] = load(root / "configs/phase2/observation-noise.json")
        noise = launch("observation-noise", noise_config)
        summary["noise"] = {
            "models": {name: row["test_metrics"] for name, row in noise["models"].items()},
            "selected_model": noise["selected_model"],
        }
        summary["expected_failure"] = launch(
            "all-labels-unknown",
            {"experiment": {"generator": {"n": 600, "fraud_ratio": "0.2", "label_missing_ratio": "1"}}},
            failed=True,
        )
        summary["fresh_spread"] = {
            name: {
                metric: {"mean": statistics.mean(values), "min": min(values), "max": max(values)}
                for metric in ("precision", "recall", "average_precision", "false_positive_rate")
                for values in [
                    [row["models"][name]["test_metrics"][metric] for row in summary["runs"] if row["cohort"] == "fresh"]
                ]
            }
            for name in ("rules", "logistic", "random_forest", "hybrid")
        }
        summary["status"] = "succeeded"
        save(output / "summary.json", summary)
        print(json.dumps({"status": "succeeded", "paired_configs": len(summary["runs"])}), flush=True)
    except BaseException as exc:
        summary.update(status="failed", error_type=type(exc).__name__, message=str(exc))
        save(output / "summary.json", summary)
        raise


if __name__ == "__main__":
    main()
