#!/usr/bin/env python3
"""
Aggregate ApacheBench (.out and -e .csv) benchmark results across datasets defined in YAML.

Usage:
    python3 aggregate_ab.py config.yaml --data-dir ./data --out-dir ./aggregated
"""

import argparse
import bisect
import csv
import math
import re
from pathlib import Path
import yaml


def parse_ab_out(filepath: Path) -> dict:
    """Extract request count, RPS, and Total latency line from an ab .out file."""
    text = filepath.read_text(encoding="utf-8", errors="replace")

    req_match = re.search(r"^Complete requests:\s+(\d+)", text, re.MULTILINE)
    rps_match = re.search(r"^Requests per second:\s+([0-9.]+)", text, re.MULTILINE)
    tot_match = re.search(
        r"^Total:\s+([0-9.]+)\s+([0-9.]+)\s+([0-9.]+)\s+([0-9.]+)\s+([0-9.]+)",
        text,
        re.MULTILINE,
    )

    if not (req_match and rps_match and tot_match):
        raise ValueError(f"Failed to parse required fields in {filepath}")

    return {
        "requests": int(req_match.group(1)),
        "rps": float(rps_match.group(1)),
        "min": float(tot_match.group(1)),
        "mean": float(tot_match.group(2)),
        "sd": float(tot_match.group(3)),
        "median": float(tot_match.group(4)),
        "max": float(tot_match.group(5)),
    }


def parse_ab_csv(filepath: Path) -> dict[int, float]:
    """Parse ab -e CSV into a {percentage: time_ms} dictionary."""
    percentiles = {}
    with filepath.open("r", encoding="utf-8", newline="") as f:
        reader = csv.reader(f)
        header = next(reader, None)
        if not header or not header[0].strip().startswith("Percentage"):
            raise ValueError(f"Unexpected CSV header in {filepath}: {header}")
        for row in reader:
            if len(row) >= 2 and row[0].strip():
                pct = int(float(row[0].strip()))
                val = float(row[1].strip())
                percentiles[pct] = val
    if len(percentiles) < 101:
        raise ValueError(f"Expected 101 percentile rows (0..100) in {filepath}, got {len(percentiles)}")
    return percentiles


def aggregate_histograms(runs: list[tuple[int, dict[int, float]]]) -> dict[int, float]:
    """
    Build a piecewise-linear pooled CDF from (request_count, percentiles_dict) pairs
    and invert it for percentages 0..100.
    """
    total_requests = sum(n for n, _ in runs)
    if total_requests == 0:
        raise ValueError("Total requests across runs is 0")

    # Collect all unique time breakpoints across all runs
    breakpoints = sorted({t for _, pct_map in runs for t in pct_map.values()})

    # Evaluate pooled CDF F(t) at every breakpoint
    cdf_times = []
    cdf_probs = []

    for t in breakpoints:
        weighted_cum_requests = 0.0
        for n, pct_map in runs:
            # Find cumulative fraction [0.0, 1.0] for this run at time t
            if t < pct_map[0]:
                frac = 0.0
            elif t >= pct_map[100]:
                frac = 1.0
            else:
                # Find the highest p where pct_map[p] <= t
                # Since p is 0..100 in order, linear scan or bisect works
                p_low = 0
                for p in range(1, 101):
                    if pct_map[p] <= t:
                        p_low = p
                    else:
                        break
                t0 = pct_map[p_low]
                if p_low == 100 or t == t0:
                    frac = p_low / 100.0
                else:
                    t1 = pct_map[p_low + 1]
                    if t1 > t0:
                        frac = (p_low + (t - t0) / (t1 - t0)) / 100.0
                    else:
                        # Multiple percentiles share the exact same timestamp; advance to last matching p
                        p_high = p_low
                        while p_high < 100 and pct_map[p_high + 1] == t0:
                            p_high += 1
                        frac = p_high / 100.0

            weighted_cum_requests += n * frac

        cdf_times.append(t)
        cdf_probs.append(weighted_cum_requests / total_requests)

    # Invert pooled CDF for integer percentages 0..100
    aggregated = {
        0: min(pct_map[0] for _, pct_map in runs),
        100: max(pct_map[100] for _, pct_map in runs),
    }

    for p in range(1, 100):
        target = p / 100.0
        idx = bisect.bisect_left(cdf_probs, target)
        if idx == 0:
            aggregated[p] = cdf_times[0]
        elif idx >= len(cdf_probs):
            aggregated[p] = cdf_times[-1]
        else:
            p0, p1 = cdf_probs[idx - 1], cdf_probs[idx]
            t0, t1 = cdf_times[idx - 1], cdf_times[idx]
            if p1 > p0:
                aggregated[p] = t0 + (target - p0) / (p1 - p0) * (t1 - t0)
            else:
                aggregated[p] = t1

    return aggregated


def aggregate_dataset(identifiers: list[str], data_dir: Path) -> tuple[dict, dict[int, float]]:
    out_records = []
    hist_records = []

    for ident in identifiers:
        out_path = data_dir / f"{ident}.out"
        csv_path = data_dir / f"{ident}.csv"
        out_data = parse_ab_out(out_path)
        csv_data = parse_ab_csv(csv_path)

        out_records.append(out_data)
        hist_records.append((out_data["requests"], csv_data))

    total_reqs = sum(r["requests"] for r in out_records)
    if total_reqs == 0:
        raise ValueError("Dataset has 0 total completed requests")

    agg_hist = aggregate_histograms(hist_records)

    agg_min = min(r["min"] for r in out_records)
    agg_max = max(r["max"] for r in out_records)
    agg_mean = sum(r["requests"] * r["mean"] for r in out_records) / total_reqs
    agg_rps = sum(r["requests"] * r["rps"] for r in out_records) / total_reqs

    # Exact pooled variance: sum(N_i * (sd_i^2 + (mean_i - mean_pooled)^2)) / sum(N_i)
    pooled_var = (
        sum(
            r["requests"] * (r["sd"] ** 2 + (r["mean"] - agg_mean) ** 2)
            for r in out_records
        )
        / total_reqs
    )
    agg_sd = math.sqrt(pooled_var)
    agg_median = agg_hist[50]

    summary = {
        "requests": total_reqs,
        "min": agg_min,
        "mean": agg_mean,
        "sd": agg_sd,
        "median": agg_median,
        "max": agg_max,
        "rps": agg_rps,
    }
    return summary, agg_hist


def main():
    parser = argparse.ArgumentParser(description="Aggregate ApacheBench (.out / .csv) datasets.")
    parser.add_argument("config", type=Path, help="YAML file mapping dataset names to file identifiers")
    parser.add_argument("--data-dir", type=Path, default=Path("data"), help="Directory containing .out and .csv files")
    parser.add_argument("--out-dir", type=Path, default=Path("aggregated"), help="Output directory")
    parser.add_argument("--summary-file", type=str, default="summary.txt", help="Output summary filename")
    args = parser.parse_args()

    with args.config.open("r", encoding="utf-8") as f:
        config = yaml.safe_load(f)

    if not isinstance(config, dict) or not config:
        raise ValueError("YAML config must be a non-empty mapping of dataset -> list of identifiers")

    args.out_dir.mkdir(parents=True, exist_ok=True)
    summary_path = args.out_dir / args.summary_file

    with summary_path.open("w", encoding="utf-8") as sf:
        sf.write("# dataset\trequests\tmin_ms\tmean_ms\tsd_ms\tmedian_ms\tmax_ms\trps\n")

        for dataset, identifiers in config.items():
            if not identifiers:
                continue
            str_ids = [str(i) for i in identifiers]
            summary, agg_hist = aggregate_dataset(str_ids, args.data_dir)

            sf.write(
                f"{dataset}\t"
                f"{summary['requests']}\t"
                f"{summary['min']:.3f}\t"
                f"{summary['mean']:.3f}\t"
                f"{summary['sd']:.3f}\t"
                f"{summary['median']:.3f}\t"
                f"{summary['max']:.3f}\t"
                f"{summary['rps']:.3f}\n"
            )

            hist_path = args.out_dir / f"{dataset}.csv"
            with hist_path.open("w", encoding="utf-8", newline="") as hf:
                writer = csv.writer(hf)
                writer.writerow(["Percentage served", "Time in ms"])
                for pct in range(101):
                    writer.writerow([pct, f"{agg_hist[pct]:.3f}"])

    print(f"Wrote summary to {summary_path} and {len(config)} dataset CSV(s) to {args.out_dir}/")


if __name__ == "__main__":
    main()