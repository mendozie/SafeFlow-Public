"""Render AUTH04 saved operating points; no dataset/model access or fitting."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D


def render(data_path: Path, output_prefix: Path) -> None:
    data = json.loads(data_path.read_text(encoding="utf-8"))
    groups = data["groups"]
    views = data["views"]
    assert len(groups) == 5 and len(views) == 3
    png = output_prefix.with_suffix(".png")
    svg = output_prefix.with_suffix(".svg")
    if png.exists() or svg.exists():
        raise FileExistsError("Choose a new output prefix to preserve prior figures")
    output_prefix.parent.mkdir(parents=True, exist_ok=True)
    plt.rcParams.update(
        {
            "font.family": "DejaVu Sans",
            "font.size": 10,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "svg.hashsalt": "SafeFlow-AUTH04-11-10-2026",
        }
    )
    fig, axes = plt.subplots(1, 2, figsize=(12.8, 7.4), sharey=True)
    colors = ["#176B87", "#B65B31", "#6D6A75"]
    markers = ["o", "s", "^"]
    offsets = [-0.19, 0.0, 0.19]
    handles = []
    checks = 0
    for vi, view in enumerate(views):
        rows = view["counts"]
        burden, recall, labels = [], [], []
        for group in groups:
            row = rows[group["id"]]
            positives = row["source_positive_events"]
            tp = row["source_TP"]
            unmarked = row["cohort_source_unmarked_events"]
            flagged = row["sampled_source_unmarked_flags"]
            assert positives > 0 and unmarked > 0
            assert 0 <= tp <= positives and 0 <= flagged <= unmarked
            assert positives == group["source_positive_events"]
            assert unmarked == group["cohort_source_unmarked_events"]
            assert math.isclose(tp / positives, row["source_recall"], abs_tol=1e-14)
            assert math.isclose(
                flagged / unmarked,
                row["cohort_source_unmarked_flag_rate"],
                abs_tol=1e-14,
            )
            burden.append(100 * flagged / unmarked)
            recall.append(100 * tp / positives)
            labels.append(f"{tp}/{positives}")
            checks += 6
        y = [i + offsets[vi] for i in range(len(groups))]
        for ax, values in zip(axes, (burden, recall), strict=True):
            ax.scatter(
                values,
                y,
                s=58,
                marker=markers[vi],
                color=colors[vi],
                edgecolors="white",
                linewidths=0.7,
                zorder=3,
            )
        for x, yy, label in zip(recall, y, labels, strict=True):
            axes[1].annotate(
                label,
                (x, yy),
                xytext=(7, -3),
                textcoords="offset points",
                color=colors[vi],
                fontsize=9,
                bbox={"facecolor": "white", "edgecolor": "none", "alpha": 0.85, "pad": 0.2},
            )
        handles.append(
            Line2D(
                [],
                [],
                color=colors[vi],
                marker=markers[vi],
                linestyle="none",
                markersize=7,
                label=view["label"],
            )
        )
    axes[0].axvspan(0, 0.5, color="#176B87", alpha=0.06)
    axes[1].axvspan(60, 110, color="#176B87", alpha=0.06)
    axes[0].axvline(0.5, color="#8F3442", linestyle="--", linewidth=1.3)
    axes[1].axvline(60, color="#8F3442", linestyle="--", linewidth=1.3)
    axes[0].set_xlim(-0.03, 0.94)
    axes[1].set_xlim(-5, 110)
    axes[0].set_xticks([0, 0.25, 0.5, 0.75])
    axes[1].set_xticks([0, 20, 40, 60, 80, 100])
    axes[0].set_title("Нагрузка на проверку: доля unmarked events, %", loc="left", pad=20)
    axes[1].set_title("Обнаружение source-defined ATO flags, %", loc="left", pad=20)
    axes[0].text(0.5, -0.55, "лимит 0,5%", ha="center", color="#8F3442", fontsize=9)
    axes[1].text(60, -0.55, "минимум 60%", ha="center", color="#8F3442", fontsize=9)
    axes[0].set_yticks(range(len(groups)))
    axes[0].set_yticklabels([g["label"] for g in groups])
    axes[0].set_ylim(len(groups) - 0.5, -0.65)
    for ax in axes:
        ax.grid(axis="x", color="#D7DADE", linewidth=0.7, zorder=0)
        ax.tick_params(axis="y", length=0)
        ax.set_xlabel("%")
    fig.suptitle(
        "AUTH04: замороженные рабочие точки на ранее просмотренном check",
        x=0.03,
        ha="left",
        y=0.98,
        fontsize=14,
        fontweight="bold",
    )
    fig.legend(handles=handles, loc="upper center", bbox_to_anchor=(0.57, 0.926), ncol=3, frameon=False)
    fig.subplots_adjust(left=0.19, right=0.98, top=0.79, bottom=0.25, wspace=0.2)
    fig.text(
        0.03,
        0.14,
        "Показаны разные selection-frozen thresholds; точки не сравниваются при одном FPR.\n"
        "Группы пересекаются. Числа справа: TP / source positives; unmarked не означает подтверждённый lawful.\n"
        "Pooled global8: 23/30, burden 0,4792%, weighted source PPV 0,1843%; это exploratory source diagnostic.",
        ha="left",
        va="top",
        fontsize=9.5,
        linespacing=1.55,
    )
    fig.text(
        0.03,
        0.018,
        "Источник: Wiefling et al., RBA dataset v1.0.0, CC BY 4.0; DOI 10.1145/3546069.\n"
        "График SafeFlow по сохранённым AUTH03/04 counts, 11-10-2026; native fraud gate не закрыт.",
        fontsize=8,
        color="#4F5359",
        va="bottom",
    )
    fig.savefig(png, dpi=180, metadata={"Software": "Matplotlib / SafeFlow"})
    fig.savefig(svg, metadata={"Date": None, "Creator": "Matplotlib / SafeFlow"})
    plt.close(fig)
    print(json.dumps({"status": "PASS", "count_checks": checks, "png": str(png), "svg": str(svg)}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--output-prefix", type=Path, required=True)
    args = parser.parse_args()
    render(args.data, args.output_prefix)
