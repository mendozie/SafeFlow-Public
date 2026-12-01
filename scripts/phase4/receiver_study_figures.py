"""Render saved zero-fit source measurements; never rerun study calculations."""

import argparse
import hashlib
import json
import platform
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.colors import BoundaryNorm, ListedColormap
from matplotlib.patches import Patch


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def serializable_rates(values):
    return np.where(np.isfinite(values), values, None).tolist()


def render(output, destination, report_path=None):
    output, destination = Path(output).resolve(strict=True), Path(destination).resolve()
    if destination == output or destination.is_relative_to(output):
        raise ValueError("figures_must_preserve_scientific_stage_manifests")
    negative = report_path is not None
    if negative:
        report_path = Path(report_path).resolve(strict=True)
        report = read_json(report_path)
        if (
            report.get("status") != "blocked_negative_control"
            or report.get("fit_attempts") != 0
            or report.get("frontier", {}).get("status") != "not_run"
            or report.get("controls", {}).get("status") != "failed"
        ):
            raise ValueError("closed_negative_zero_fit_summary_required")
        if (output / "frontier").exists() or (output / "report").exists():
            raise ValueError("negative_downstream_not_run_required")
        paths = [
            output / "protocol.json",
            report_path,
            output / "controls/summary.json",
            output / "controls/panels.npz",
        ]
        controls = read_json(paths[2])
        if (
            controls != report["controls"]
            or report["inputs"].get("controls/summary.json") != digest(paths[2])
            or controls["panels_sha256"] != digest(paths[3])
        ):
            raise ValueError("saved_negative_control_provenance_mismatch")
        before = {
            name: digest(path)
            for name, path in zip(
                ("protocol.json", "posthoc_report.json", "controls/summary.json", "controls/panels.npz"),
                paths,
                strict=True,
            )
        }
        frontier = None
        protocol = read_json(paths[0])
    else:
        paths = [
            output / name
            for name in ("protocol.json", "report/result.json", "frontier/result.json", "controls/panels.npz")
        ]
        before = {path.relative_to(output).as_posix(): digest(path) for path in paths}
        protocol, report, frontier = map(read_json, paths[:3])
        if report["status"] != "passed" or report["fit_attempts"] != 0 or frontier["status"] != "passed":
            raise ValueError("complete_zero_fit_report_required")
    destination.mkdir(parents=True, exist_ok=True)
    regimes = [row["name"] for row in protocol["regimes"]]
    roots = protocol["world"]["roots"]
    groups = {(row["root"], row["regime"]): row for row in report["source"]["groups"]}
    if len(groups) != len(report["source"]["groups"]) or set(groups) != {
        (root, regime) for root in roots for regime in regimes
    }:
        raise ValueError("complete_paired_source_groups_required")
    plt.rcParams.update(
        {
            "font.family": "DejaVu Sans",
            "font.size": 11,
            "axes.titlesize": 13,
            "figure.facecolor": "white",
            "axes.spines.top": False,
            "axes.spines.right": False,
        }
    )
    files = []

    def save(figure, name):
        target = destination / ("NR05_SOURCE_STUDY_" + name + ".png")
        if target.exists():
            raise ValueError("existing_figure_preserved")
        figure.savefig(target, dpi=160, bbox_inches="tight", facecolor="white")
        plt.close(figure)
        files.append(target)

    figure, axes = plt.subplots(2, 2, figsize=(13, 11), layout="constrained")
    recovery = {}
    for axis, (label, direction) in zip(
        axes.flat, (("first", "incoming"), ("first", "outgoing"), ("all", "incoming"), ("all", "outgoing")), strict=True
    ):
        matrix = np.array(
            [
                [
                    sum(groups[root, regime][label]["windows"][window][direction]["delivered_count"] for root in roots)
                    / (
                        sum(
                            groups[root, regime][label]["windows"][window][direction]["canonical_count"]
                            for root in roots
                        )
                        or np.nan
                    )
                    for window in ("1h", "24h", "30d")
                ]
                for regime in regimes
            ]
        )
        recovery[label + "_" + direction] = serializable_rates(matrix)
        axis.imshow(matrix, vmin=0, vmax=1, cmap="Blues", aspect="auto")
        axis.set(
            xticks=range(3),
            xticklabels=["1h", "24h", "30d"],
            yticks=range(len(regimes)),
            yticklabels=regimes,
            title=f"{direction}; {label}; N={sum(groups[root, regimes[0]][label]['probes'] for root in roots)} probes",
        )
        for (i, j), value in np.ndenumerate(matrix):
            axis.text(
                j,
                i,
                ("n/a" if np.isnan(value) else f"{100 * value:.1f}%"),
                ha="center",
                va="center",
                color="white" if value > 0.6 else "#1c3450",
            )
    figure.suptitle(
        "Полученные записи / canonical записи в парных окнах\nСинтетический источник; пропуск не означает известный ноль"
    )
    save(figure, "RECOVERY")

    figure, axes = plt.subplots(1, 2, figsize=(13, 7), layout="constrained")
    missed = {}
    for column, direction in enumerate(("incoming", "outgoing")):
        rates = []
        for name in ("late_arrival_count", "stale_snapshot_count", "late_source_count"):
            rates.append(
                [
                    sum(groups[root, regime]["all"]["windows"]["24h"][direction][name] for root in roots)
                    / (
                        sum(
                            groups[root, regime]["all"]["windows"]["24h"][direction]["canonical_count"]
                            for root in roots
                        )
                        or np.nan
                    )
                    for regime in regimes
                ]
            )
        missed[direction] = serializable_rates(np.array(rates))
        left = np.zeros(len(regimes))
        for values, label, color in zip(
            rates,
            ("Ещё не поступила", "Устаревший снимок", "Источник после платежа"),
            ("#397a9e", "#dfa142", "#9a78a8"),
            strict=True,
        ):
            axes[column].barh(regimes, 100 * np.array(values), left=100 * left, label=label, color=color)
            left += values
        axes[column].invert_yaxis()
        axes[column].set(
            xlabel="% от canonical record/assessment pairs",
            xlim=(0, 100),
            title="Входящие: 24h" if column == 0 else "Исходящие: 24h",
        )
    handles, labels = axes[1].get_legend_handles_labels()
    figure.legend(handles, labels, loc="outside lower center", ncols=3, fontsize=9)
    figure.suptitle(
        "First availability: all probes, окно 24h\nScope, loss, retention и unknown могут давать дополнительные пропуски"
    )
    save(figure, "AVAILABILITY")

    figure, axes = plt.subplots(2, 2, figsize=(12, 8), layout="constrained")
    with np.load(paths[3], allow_pickle=False) as panels:
        for axis, name in zip(
            axes.flat, ("null_source", "null_position", "positive_source", "positive_position"), strict=True
        ):
            values = panels[name + "_maxima"]
            if (
                values.ndim != 1
                or len(values) != report["controls"]["panels"][name]["draws"] + 1
                or not np.isfinite(values).all()
                or values[0] != report["controls"]["panels"][name]["observed"]
            ):
                raise ValueError("saved_panel_draws_mismatch")
            axis.hist(values[1:], bins=35, color="#729eaa", alpha=0.9)
            axis.axvline(values[0], color="#a84237", linewidth=2, label="Наблюдённая statistic")
            details = report["controls"]["panels"][name]
            axis.set(
                title=f"{name}: p={details['p']:.3f}; {'passed' if details['passed'] else 'FAILED'}; {details['draws']} draws",
                xlabel="Maximum statistic",
                ylabel="Число randomizations",
            )
            axis.legend(fontsize=9)
    figure.suptitle(
        "Saved registered controls; original draws on each panel\nNull labels диагностические; они не являются fraud truth"
    )
    save(figure, "CONTROLS")

    grids = {}
    if not negative:
        settings = protocol["frontier"]
        pairs = [(a, b) for a in settings["app_fractions"] for b in settings["ato_fractions"]]
        cell_map = {
            (c["regime"], c["app_fraction"], c["ato_fraction"], c["lawful_fraction"], c["owner_exposure"]): c
            for c in frontier["cells"]
        }
        if len(cell_map) != len(frontier["cells"]) or len(cell_map) != len(regimes) * len(pairs) * 3 * 2:
            raise ValueError("unique_complete_frontier_required")
        colours = ListedColormap(["#c67368", "#e7cb78", "#83b4ac"])
        norm = BoundaryNorm([-0.5, 0.5, 1.5, 2.5], 3)
        codes = {"ruled_out": 0, "unresolved": 1, "not_ruled_out": 2}
        figure, axes = plt.subplots(2, 3, figsize=(17, 11), layout="constrained")
        grids = {}
        for row, exposure in enumerate(settings["owner_exposures"]):
            for column, lawful in enumerate(settings["lawful_fractions"]):
                matrix = np.array(
                    [
                        [codes[cell_map[regime, a, b, lawful, exposure]["status"]] for a, b in pairs]
                        for regime in regimes
                    ]
                )
                grids[f"{exposure}:{lawful}"] = matrix.tolist()
                axis = axes[row, column]
                axis.imshow(matrix, cmap=colours, norm=norm, aspect="auto")
                axis.set(
                    title=f"{exposure}; lawful rapid mass={lawful}",
                    xticks=range(len(pairs)),
                    xticklabels=[f"{a:.2f}/{b:.2f}" for a, b in pairs],
                    yticks=range(len(regimes)),
                    yticklabels=regimes if column == 0 else [""] * len(regimes),
                    xlabel="APP/ATO rapid masses",
                )
                axis.tick_params(axis="x", rotation=60, labelsize=9)
        figure.suptitle(
            "Условная граница first57: 756 unique cells\nnot_ruled_out = не исключено в благоприятной релаксации; рабочая модель не подтверждена"
        )
        figure.legend(
            handles=[
                Patch(facecolor=colours(i), label=label)
                for i, label in enumerate(
                    ("Исключено exact upper bound", "Не определено / solver limit", "Не исключено exact primal")
                )
            ],
            loc="outside lower center",
            ncols=3,
            fontsize=11,
        )
        save(figure, "FRONTIER")
    if any(digest(path) != value for path, value in zip(paths, before.values(), strict=True)):
        raise ValueError("scientific_inputs_changed")
    provenance = dict(
        date="03-10-2026",
        input_sha256=before,
        source_sha256=digest(Path(__file__)),
        matplotlib=matplotlib.__version__,
        numpy=np.__version__,
        python=platform.python_version(),
        result_status=report["status"],
        frontier_status="not_run" if negative else "passed",
        new_draws=0,
        fit_attempts=0,
        figure_sha256={p.name: digest(p) for p in files},
        plotted_data=dict(recovery=recovery, missed=missed, **({} if negative else dict(frontier=grids))),
        limits="Saved synthetic source/availability/diagnostic controls; no fraud association, learned or real-bank quality",
    )
    descriptor = destination / "NR05_SOURCE_STUDY_FIGURES.json"
    with descriptor.open("x", encoding="utf-8", newline="\n") as handle:
        json.dump(provenance, handle, ensure_ascii=False, allow_nan=False, indent=2)
        handle.write("\n")
    print(json.dumps(dict(figures=[str(p) for p in files], provenance_sha256=digest(descriptor)), indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--report-path", type=Path, help="External posthoc negative summary; frontier remains not run")
    render(**vars(parser.parse_args()))
