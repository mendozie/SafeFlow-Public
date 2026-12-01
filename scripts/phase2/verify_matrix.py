"""Reproduce the accepted baseline matrix without tuning on its test results."""

import argparse
import json
import statistics
import subprocess
import sys
from datetime import datetime
from pathlib import Path


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    summary = {"verified_on": datetime.now().strftime("%d-%m-%Y"), "status": "running", "runs": []}
    save(output / "summary.json", summary)

    def launch(name, config, expect_failure=False):
        config_path = output / f"{name}.json"
        folder = output / name
        save(config_path, config)
        process = subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                "-m",
                "safeflow",
                "run",
                "--config",
                str(config_path),
                "--output",
                str(folder),
            ],
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        (output / f"{name}.stdout.txt").write_text(process.stdout, encoding="utf-8")
        (output / f"{name}.stderr.txt").write_text(process.stderr, encoding="utf-8")
        if expect_failure:
            if process.returncode == 0 or load(folder / "status.json")["status"] != "failed":
                raise AssertionError(f"expected retained failure: {name}")
            return load(folder / "status.json")
        if process.returncode:
            raise RuntimeError(f"run failed: {name}; see retained stderr")
        verification = subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "safeflow", "verify", "--run-dir", str(folder)],
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        (output / f"{name}.verify.txt").write_text(verification.stdout + verification.stderr, encoding="utf-8")
        if verification.returncode or not json.loads(verification.stdout)["verified"]:
            raise AssertionError(f"reload verification failed: {name}")
        return load(folder / "result.json")

    try:
        for n in (3000, 30000):
            for seed in (42, 43, 44):
                name = f"n{n}-seed{seed}"
                config = load(root / "configs/phase2/control.json")
                config["generator"].update(n=n, seed=seed)
                result = launch(name, config)
                repeat = launch(name + "-repeat", config)
                if (
                    result["content_hashes"] != repeat["content_hashes"]
                    or result["test_metrics"] != repeat["test_metrics"]
                ):
                    raise AssertionError(f"same-config repeat differs: {name}")
                summary["runs"].append(
                    {
                        "name": name,
                        "rows": n,
                        "seed": seed,
                        "fraud_rows": result["fraud_rows"],
                        "repeat_equal": True,
                        "reloaded": True,
                        "test_metrics": result["test_metrics"],
                        "excluded_rows": result["excluded_rows"],
                        "split_sizes": result["split_sizes"],
                        "signals_by_part": result["signals_by_part"],
                        "resources": result["resources"],
                        "content_hashes": result["content_hashes"],
                    }
                )
                save(output / "summary.json", summary)
                print(
                    json.dumps({"completed": name, "repeat_equal": True, "metrics": result["test_metrics"]}), flush=True
                )
        baseline = load(output / "n3000-seed42/result.json")
        noise = launch("observation-noise", load(root / "configs/phase2/observation-noise.json"))
        for name in ("world.json", "clean-events.jsonl", "mechanism-traces.jsonl"):
            if baseline["content_hashes"][name] != noise["content_hashes"][name]:
                raise AssertionError(f"corruption changed clean data: {name}")
        relabel_config = load(root / "configs/phase2/control.json")
        relabel_config["generator"]["label_noise_ratio"] = "1"
        relabel = launch("labels-inverted", relabel_config)
        for name in ("events.jsonl", "features.jsonl", "decisions.jsonl"):
            if baseline["content_hashes"][name] != relabel["content_hashes"][name]:
                raise AssertionError(f"labels changed detector: {name}")
        disabled_config = load(root / "configs/phase2/control.json")
        disabled_config["rules"]["enabled"] = []
        disabled = launch("all-rules-disabled", disabled_config)
        if disabled["test_metrics"]["flagged_rows"] != 0:
            raise AssertionError("disabled rules still flag")
        failures = {
            "bad-config": launch("bad-config", {"generator": {"fraud_ratio": "NaN"}}, expect_failure=True),
            "one-class": launch("one-class", {"generator": {"n": 20, "fraud_ratio": "0"}}, expect_failure=True),
        }
        summary.update(
            status="succeeded",
            noise_keeps_clean_world=True,
            labels_do_not_change_detector=True,
            disabled_rules_produce_no_flags=True,
            expected_failures=failures,
            noise_metrics=noise["test_metrics"],
            disabled_metrics=disabled["test_metrics"],
        )
        summary["spread"] = {
            str(n): {
                metric: {"mean": statistics.mean(values), "min": min(values), "max": max(values)}
                for metric in ("precision", "recall", "average_precision", "roc_auc")
                for values in [[row["test_metrics"][metric] for row in summary["runs"] if row["rows"] == n]]
            }
            for n in (3000, 30000)
        }
        save(output / "summary.json", summary)
        print(json.dumps({"status": "succeeded", "paired_runs": 6, "checks": 5}), flush=True)
    except BaseException as exc:
        summary.update(status="failed", error_type=type(exc).__name__, message=str(exc))
        save(output / "summary.json", summary)
        raise


if __name__ == "__main__":
    main()
