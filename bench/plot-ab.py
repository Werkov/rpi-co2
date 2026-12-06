#!/usr/bin/env python3
"""
Render latency histograms and cross-dataset comparison plots from aggregated ab outputs.

Usage:
    python3 plot_ab.py --in-dir ./results --out-dir ./plots
"""

import argparse
import csv
from pathlib import Path
import numpy as np
import matplotlib.pyplot as plt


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
        next(reader, None)  # skip header
        for row in reader:
            if len(row) >= 2 and row[0].strip():
                pcts[int(float(row[0]))] = float(row[1])
    return pcts


def plot_dataset_histogram(
    dataset: str,
    stats: dict,
    pcts: dict[int, float],
    out_dir: Path,
    bins: int = 30,
    max_pct: int = 99,
):
    """
    Reconstruct a weighted latency histogram from the 100 percentile intervals [p-1, p]
    and mark the dataset mean.
    """
    # Each interval [pcts[p-1], pcts[p]] represents 1% of total requests.
    # Sample 10 sub-points uniformly per 1% interval (1,000 points total) for smooth binning.
    samples = []
    for p in range(1, 101):
        t0, t1 = pcts[p - 1], pcts[p]
        samples.extend(np.linspace(t0, t1, 10, endpoint=(p == 100)))
    samples = np.array(samples)

    upper_bound = pcts[max_pct]
    clipped = samples[samples <= upper_bound]
    weights = np.full(len(clipped), 100.0 / len(samples))  # percentage of total requests

    fig, ax = plt.subplots(figsize=(9, 5))
    ax.hist(
        clipped,
        bins=bins,
        weights=weights,
        color="#4C78A8",
        edgecolor="white",
        alpha=0.88,
    )

    # Mark mean (and median if visible within upper_bound)
    mean_val = stats["mean"]
    median_val = stats["median"]

    if mean_val <= upper_bound:
        ax.axvline(
            mean_val,
            color="#E45756",
            linestyle="--",
            linewidth=2,
            label=f"Mean: {mean_val:.1f} ms",
        )
    if median_val <= upper_bound:
        ax.axvline(
            median_val,
            color="#54A24B",
            linestyle=":",
            linewidth=2,
            label=f"Median (p50): {median_val:.1f} ms",
        )

    tail_note = f" (x-axis capped at p{max_pct}; max = {stats['max']:.1f} ms)" if max_pct < 100 else ""
    ax.set_title(f"Latency Distribution — {dataset} (n = {stats['requests']:,})", fontsize=12, fontweight="bold")
    ax.set_xlabel(f"Response Time (ms){tail_note}")
    ax.set_ylabel("Share of Requests (%)")
    ax.grid(axis="y", linestyle="--", alpha=0.4)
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
    whisker_mode: str = "p5_p95",
):
    """
    Box plot comparing latency distributions across datasets using precomputed percentiles.
    whisker_mode:
      - 'p5_p95': whiskers at 5th and 95th percentiles (prevents single outliers from squashing boxes)
      - 'minmax': whiskers at true min (p0) and max (p100)
    """
    bxp_stats = []
    for row in summary:
        ds = row["dataset"]
        p = pct_by_dataset[ds]
        whislo = p[5] if whisker_mode == "p5_p95" else row["min"]
        whishi = p[95] if whisker_mode == "p5_p95" else row["max"]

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
    bp = ax.bxp(
        bxp_stats,
        showfliers=False,
        showmeans=True,
        patch_artist=True,
        boxprops=dict(facecolor="#72B7B2", edgecolor="#2B5C58", alpha=0.85),
        medianprops=dict(color="#1F2937", linewidth=2),
        meanprops=dict(marker="D", markeredgecolor="#E45756", markerfacecolor="#E45756", markersize=6),
        whiskerprops=dict(color="#2B5C58", linewidth=1.3),
        capprops=dict(color="#2B5C58", linewidth=1.3),
    )

    # Dummy handles for legend
    ax.plot([], [], color="#1F2937", linewidth=2, label="Median (p50)")
    ax.plot([], [], marker="D", color="#E45756", linestyle="None", markersize=6, label="Mean")

    whisker_desc = "Whiskers: p5–p95, Box: p25–p75" if whisker_mode == "p5_p95" else "Whiskers: Min–Max, Box: p25–p75"
    ax.set_title(f"Latency Comparison ({whisker_desc})", fontsize=12, fontweight="bold")
    ax.set_xlabel("Dataset")
    ax.set_ylabel("Response Time (ms)")
    ax.grid(axis="y", linestyle="--", alpha=0.4)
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
    parser.add_argument("--bins", type=int, default=30, help="Number of histogram bins")
    parser.add_argument("--max-pct", type=int, default=99, help="Upper percentile cutoff for histogram x-axis (1..100)")
    parser.add_argument(
        "--whiskers",
        choices=["p5_p95", "minmax"],
        default="p5_p95",
        help="Whisker span for latency box plot (default: p5_p95)",
    )
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    summary = load_summary(args.in_dir / args.summary_file)

    pct_by_dataset = {}
    for row in summary:
        ds = row["dataset"]
        pcts = load_percentiles(args.in_dir / f"{ds}.csv")
        pct_by_dataset[ds] = pcts
        plot_dataset_histogram(ds, row, pcts, args.out_dir, bins=args.bins, max_pct=args.max_pct)

    plot_throughput_comparison(summary, args.out_dir)
    plot_latency_comparison(summary, pct_by_dataset, args.out_dir, whisker_mode=args.whiskers)

    print(f"Generated {len(summary)} histogram(s) and 2 comparison plots in {args.out_dir}/")


if __name__ == "__main__":
    main()