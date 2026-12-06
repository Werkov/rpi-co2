#!/usr/bin/env python3
"""
Render latency histograms and cross-dataset comparison plots from aggregated ab outputs.

Usage:
    python3 plot_ab.py --in-dir ./results --out-dir ./plots
"""

import argparse
import csv
import math
from pathlib import Path
import numpy as np
import matplotlib.pyplot as plt
from matplotlib.ticker import FixedLocator, NullFormatter, ScalarFormatter


def load_summary(summary_path: Path) -> list[dict]:
    """Read tab-separated summary.txt produced by aggregate_ab.py."""
    rows = []
    with summary_path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            rows.append(
                {
                    "dataset": parts[0],
                    "requests": int(parts[1]),
                    "min": float(parts[2]),
                    "mean": float(parts[3]),
                    "sd": float(parts[4]),
                    "median": float(parts[5]),
                    "max": float(parts[6]),
                    "rps": float(parts[7]),
                }
            )
    if not rows:
        raise ValueError(f"No dataset rows found in {summary_path}")
    return rows


def load_percentiles(csv_path: Path) -> dict[int, float]:
    """Read aggregated <dataset>.csv into {percentage: time_ms}."""
    pcts = {}
    with csv_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.reader(f)
        next(reader, None)
        for row in reader:
            if len(row) >= 2 and row[0].strip():
                pcts[int(float(row[0]))] = float(row[1])
    return pcts


def format_ms_log_axis(axis, vmin: float, vmax: float, mode: str = "decadic"):
    """
    Set non-overlapping millisecond labels on a log axis and suppress minor tick text.
      - mode='decadic': 1, 10, 100, 1000, 10000...
      - mode='1_3':     1, 3, 10, 30, 100, 300, 1000, 3000...
    """
    lo_exp = math.floor(math.log10(max(vmin, 1e-3))) - 1
    hi_exp = math.ceil(math.log10(max(vmax, 1e-2))) + 1

    multipliers = (1.0,) if mode == "decadic" else (1.0, 3.0)
    candidates = [
        m * (10.0 ** exp)
        for exp in range(lo_exp, hi_exp + 1)
        for m in multipliers
    ]
    ticks = [t for t in candidates if vmin * 0.7 <= t <= vmax * 1.4]
    if len(ticks) < 2:
        ticks = [t for t in candidates if vmin * 0.3 <= t <= vmax * 3.0]

    axis.set_major_locator(FixedLocator(ticks))
    formatter = ScalarFormatter()
    formatter.set_scientific(False)
    axis.set_major_formatter(formatter)
    axis.set_minor_formatter(NullFormatter())


def plot_dataset_histogram(
    dataset: str,
    stats: dict,
    pcts: dict[int, float],
    out_dir: Path,
    bins: int = 35,
    log_scale: bool = True,
):
    """
    Reconstruct a weighted latency histogram from the 100 percentile intervals [p-1, p]
    and mark the dataset mean.
    """
    samples = []
    for p in range(1, 101):
        t0, t1 = pcts[p - 1], pcts[p]
        samples.extend(np.linspace(t0, t1, 10, endpoint=(p == 100)))
    samples = np.array(samples)
    weights = np.full(len(samples), 100.0 / len(samples))

    fig, ax = plt.subplots(figsize=(9, 5))

    if log_scale:
        low = max(samples.min(), 1e-3)
        high = samples.max()
        bin_edges = np.geomspace(low, high, bins + 1)
    else:
        bin_edges = bins

    ax.hist(
        samples,
        bins=bin_edges,
        weights=weights,
        color="#4C78A8",
        edgecolor="white",
        alpha=0.88,
    )

    if log_scale:
        ax.set_xscale("log")
        format_ms_log_axis(ax.xaxis, samples.min(), samples.max(), mode="1_3")

    mean_val = stats["mean"]
    median_val = stats["median"]

    ax.axvline(
        mean_val,
        color="#E45756",
        linestyle="--",
        linewidth=2,
        label=f"Mean: {mean_val:.1f} ms",
    )
    ax.axvline(
        median_val,
        color="#54A24B",
        linestyle=":",
        linewidth=2,
        label=f"Median (p50): {median_val:.1f} ms",
    )

    scale_note = " (log scale)" if log_scale else ""
    ax.set_title(f"Latency Distribution — {dataset} (n = {stats['requests']:,})", fontsize=12, fontweight="bold")
    ax.set_xlabel(f"Response Time (ms){scale_note}  [min: {stats['min']:.1f} ms, max: {stats['max']:.1f} ms]")
    ax.set_ylabel("Share of Requests (%)")
    ax.grid(True, which="major", axis="both", linestyle="--", alpha=0.45)
    ax.grid(True, which="minor", axis="x", linestyle=":", alpha=0.2)
    ax.legend(frameon=True)

    fig.tight_layout()
    fig.savefig(out_dir / f"hist_{dataset}.png", dpi=150)
    plt.close(fig)


def plot_throughput_comparison(summary: list[dict], out_dir: Path):
    """Bar chart comparing Requests per Second across datasets."""
    datasets = [r["dataset"] for r in summary]
    rps_values = [r["rps"] for r in summary]

    fig, ax = plt.subplots(figsize=(max(7, len(datasets) * 1.4), 5))
    bars = ax.bar(datasets, rps_values, color="#4C78A8", width=0.55, edgecolor="none")

    for bar, val in zip(bars, rps_values):
        ax.text(
            bar.get_x() + bar.get_width() / 2,
            bar.get_height(),
            f"{val:.2f}",
            ha="center",
            va="bottom",
            fontsize=9.5,
            fontweight="bold",
        )

    ax.set_title("Throughput Comparison across Datasets", fontsize=12, fontweight="bold")
    ax.set_xlabel("Dataset")
    ax.set_ylabel("Throughput (Requests / sec)")
    ax.set_ylim(0, max(rps_values) * 1.15)
    ax.grid(axis="y", linestyle="--", alpha=0.4)
    plt.xticks(rotation=25, ha="right")

    fig.tight_layout()
    fig.savefig(out_dir / "comparison_throughput.png", dpi=150)
    plt.close(fig)


def plot_latency_comparison(
    summary: list[dict],
    pct_by_dataset: dict[str, dict[int, float]],
    out_dir: Path,
    log_scale: bool = True,
    whisker_mode: str = "minmax",
):
    """
    Box plot comparing latency distributions across datasets using precomputed percentiles,
    with median values labeled on each box.
    """
    bxp_stats = []
    for row in summary:
        ds = row["dataset"]
        p = pct_by_dataset[ds]
        whislo = row["min"] if whisker_mode == "minmax" else p[5]
        whishi = row["max"] if whisker_mode == "minmax" else p[95]

        bxp_stats.append(
            {
                "label": ds,
                "whislo": whislo,
                "q1": p[25],
                "med": p[50],
                "q3": p[75],
                "whishi": whishi,
                "mean": row["mean"],
            }
        )

    fig, ax = plt.subplots(figsize=(max(7, len(bxp_stats) * 1.4), 5.5))
    ax.bxp(
        bxp_stats,
        showfliers=False,
        showmeans=True,
        patch_artist=True,
        boxprops=dict(facecolor="#72B7B2", edgecolor="#2B5C58", alpha=0.85),
        medianprops=dict(color="#1F2937", linewidth=2),
        meanprops=dict(marker="D", markeredgecolor="#E45756", markerfacecolor="#E45756", markersize=6, zorder=4),
        whiskerprops=dict(color="#2B5C58", linewidth=1.3),
        capprops=dict(color="#2B5C58", linewidth=1.3),
    )

    # Label each box with its median value centered on the median line
    for idx, item in enumerate(bxp_stats, start=1):
        med_val = item["med"]
        label_str = f"{med_val:.0f}" if med_val >= 100 else f"{med_val:.1f}"
        ax.text(
            idx,
            med_val,
            label_str,
            ha="center",
            va="center",
            fontsize=8.5,
            fontweight="bold",
            color="#1F2937",
            zorder=5,
            bbox=dict(
                boxstyle="round,pad=0.2",
                facecolor="white",
                edgecolor="#2B5C58",
                linewidth=0.8,
                alpha=0.92,
            ),
        )

    if log_scale:
        ax.set_yscale("log")
        global_min = min(item["whislo"] for item in bxp_stats)
        global_max = max(item["whishi"] for item in bxp_stats)
        format_ms_log_axis(ax.yaxis, global_min, global_max, mode="decadic")

    ax.plot([], [], color="#1F2937", linewidth=2, label="Median (p50)")
    ax.plot([], [], marker="D", color="#E45756", linestyle="None", markersize=6, label="Mean")

    whisker_desc = "Whiskers: Min–Max, Box: p25–p75" if whisker_mode == "minmax" else "Whiskers: p5–p95, Box: p25–p75"
    scale_note = ", log scale" if log_scale else ""
    ax.set_title(f"Latency Comparison ({whisker_desc}{scale_note})", fontsize=12, fontweight="bold")
    ax.set_xlabel("Dataset")
    ax.set_ylabel("Response Time (ms)")
    ax.grid(True, which="major", axis="y", linestyle="--", alpha=0.45)
    if log_scale:
        ax.grid(True, which="minor", axis="y", linestyle=":", alpha=0.2)
    ax.legend(frameon=True)
    plt.xticks(rotation=25, ha="right")

    fig.tight_layout()
    fig.savefig(out_dir / "comparison_latency.png", dpi=150)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description="Plot aggregated ApacheBench metrics.")
    parser.add_argument("--in-dir", type=Path, default=Path("results"), help="Directory with summary.txt and <dataset>.csv")
    parser.add_argument("--out-dir", type=Path, default=Path("plots"), help="Directory to write PNG plots")
    parser.add_argument("--summary-file", type=str, default="summary.txt", help="Summary filename")
    parser.add_argument("--bins", type=int, default=35, help="Number of histogram bins")
    parser.add_argument("--linear", action="store_true", help="Use linear latency axes instead of logarithmic")
    parser.add_argument(
        "--whiskers",
        choices=["minmax", "p5_p95"],
        default="minmax",
        help="Whisker span for latency box plot (default: minmax)",
    )
    args = parser.parse_args()

    log_scale = not args.linear
    args.out_dir.mkdir(parents=True, exist_ok=True)
    summary = load_summary(args.in_dir / args.summary_file)

    pct_by_dataset = {}
    for row in summary:
        ds = row["dataset"]
        pcts = load_percentiles(args.in_dir / f"{ds}.csv")
        pct_by_dataset[ds] = pcts
        plot_dataset_histogram(ds, row, pcts, args.out_dir, bins=args.bins, log_scale=log_scale)

    plot_throughput_comparison(summary, args.out_dir)
    plot_latency_comparison(summary, pct_by_dataset, args.out_dir, log_scale=log_scale, whisker_mode=args.whiskers)

    print(f"Generated {len(summary)} histogram(s) and 2 comparison plots in {args.out_dir}/")


if __name__ == "__main__":
    main()