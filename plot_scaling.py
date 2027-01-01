#!/usr/bin/env python3
"""Bar plots of how MPAS computing and communication time change with the number of MPI ranks.

    python plot_scaling.py RESULTS_DIR RESULTS_DIR ... [-o scaling.png] [--title TEXT]

Give one results directory of perf/001-baseline/job_profile.sh for each rank count. All runs must use the same grid
and forecast length. Draws three plots side by side: computing, communication, and the two together.

Times are the average over ranks, for the whole program, from rank_times.csv (mpiP). Communication includes waiting for
other ranks. Speedup is the time with the fewest ranks divided by the time. The printed table also has the speedup of
the forecast alone, from the timing runs without a profiler.
"""
import argparse
import csv
import re
import statistics
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

COMPUTE, COMM = "#257de0", "#f47230"
SURFACE, INK, MUTED, GRID = "#ffffff", "#191919", "#666666", "#efefef"


def read_run(results):
    with open(results / "rank_times.csv") as f:
        rows = list(csv.DictReader(f))
    summary = (results / "profile_summary.log").read_text()
    mesh = re.search(r"mesh (\S+), suite (\S+)", summary)
    hours = re.search(r"(\d+) simulated hours", summary)
    integration = [float(x) for x in re.findall(r"time integration +([\d.]+)", summary)]
    if not (rows and mesh and hours and integration):
        sys.exit(f"ERROR: {results} is not a complete results directory")
    return {
        "ranks": len(rows),
        "case": (mesh[1], mesh[2], int(hours[1])),
        "compute": statistics.mean(float(r["non_mpi_seconds"]) for r in rows),
        "comm": statistics.mean(float(r["mpi_seconds"]) for r in rows),
        "integration": statistics.mean(integration),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("results", type=Path, nargs="+")
    parser.add_argument("-o", "--output", type=Path, default=Path("scaling.png"))
    parser.add_argument("--title")
    args = parser.parse_args()

    runs = sorted((read_run(path) for path in args.results), key=lambda run: run["ranks"])
    ranks = [run["ranks"] for run in runs]
    if len(set(ranks)) != len(ranks):
        sys.exit(f"ERROR: more than one run with the same number of ranks: {ranks}")
    if len({run["case"] for run in runs}) != 1:
        sys.exit(f"ERROR: the runs differ in grid, physics or length: {[run['case'] for run in runs]}")
    mesh, suite, hours = runs[0]["case"]
    for run in runs:
        run["total"] = run["compute"] + run["comm"]
    first = runs[0]

    def speedup(run, key):
        return first[key] / run[key]

    print(f"{mesh}, physics {suite}, {hours} simulated hours; speedup relative to {ranks[0]} rank(s)\n")
    print("ranks  computing s  speedup  communication s  share  together s  speedup  efficiency  forecast only s  speedup")
    for run in runs:
        s = speedup(run, "total")
        print(f"{run['ranks']:5} {run['compute']:12.1f} {speedup(run, 'compute'):8.2f} {run['comm']:16.1f}"
              f" {100 * run['comm'] / run['total']:5.1f}% {run['total']:11.1f} {s:8.2f}"
              f" {100 * s * ranks[0] / run['ranks']:10.0f}% {run['integration']:16.1f} {speedup(run, 'integration'):8.2f}")

    plt.rcParams.update({"font.size": 12, "text.color": INK, "axes.labelcolor": MUTED,
                         "xtick.color": MUTED, "ytick.color": MUTED})
    fig, axes = plt.subplots(1, 3, figsize=(16, 6.5), sharey=True, facecolor=SURFACE)
    x = range(len(runs))
    top = max(run["total"] for run in runs)
    compute = [run["compute"] for run in runs]
    comm = [run["comm"] for run in runs]
    width = 0.5
    axes[0].bar(x, compute, width, color=COMPUTE)
    axes[1].bar(x, comm, width, color=COMM)
    axes[2].bar(x, compute, width, color=COMPUTE, label="Computing", edgecolor=SURFACE, linewidth=1.5)
    axes[2].bar(x, comm, width, bottom=compute, color=COMM, label="Communication", edgecolor=SURFACE, linewidth=1.5)
    axes[2].legend(frameon=False, loc="upper right", labelcolor=INK)

    for ax, key, name in zip(axes, ("compute", "comm", "total"),
                             ("Computing", "Communication (MPI, with waiting)", "Together")):
        ax.set_title(name, loc="left", fontsize=14, fontweight="bold", pad=12)
        ax.set_xticks(list(x), [str(n) for n in ranks])
        ax.set_xlabel("MPI ranks (CPU cores)")
        ax.set_facecolor(SURFACE)
        ax.set_axisbelow(True)
        ax.grid(axis="y", color=GRID)
        ax.tick_params(length=0, labelleft=True)
        ax.spines[["top", "right", "left"]].set_visible(False)
        ax.spines["bottom"].set_color(MUTED)
        for i, run in enumerate(runs):
            label = f"{run[key]:.1f} s"
            # Communication is nearly absent with one rank, so a speedup of it has no meaning
            if key == "comm":
                label += f"\n{100 * run['comm'] / run['total']:.0f}% of total"
            else:
                label += f"\nspeedup {speedup(run, key):.2f}x"
            ax.text(i, run[key] + 0.012 * top, label, ha="center", va="bottom", fontsize=12)
    axes[0].set_ylim(0, 1.2 * top)
    axes[0].set_ylabel("Seconds, average over ranks")
    fig.suptitle(args.title or f"MPAS-Atmosphere scaling: {mesh}, {hours}-hour forecast, physics {suite}",
                 x=0.01, ha="left", fontsize=16)
    fig.tight_layout()
    fig.savefig(args.output, dpi=130, facecolor=SURFACE)
    print(f"\n{args.output}")


if __name__ == "__main__":
    main()
