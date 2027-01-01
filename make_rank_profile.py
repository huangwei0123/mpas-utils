#!/usr/bin/env python3
"""Turn the results of an MPAS profiling run into one value per MPI rank, to color on the globe.

    python make_rank_profile.py RESULTS_DIR [-o rank_profile.nc] [--top 8] [--partition FILE]

RESULTS_DIR is the directory that perf/001-baseline/job_profile.sh asks you to bring back. It needs:

    rank_times.csv            non-MPI and MPI seconds of each rank (mpiP)
    gprof_ranks/rank*.log     gprof flat profile of each rank
    *.graph.info.part.N       the partition file the run used

Each variable also has a <name>_ratio: the value divided by the average over the ranks, so 1.2 means 20%
above average. View the file with StarViewer, yamlfiles/rankprofile-config.yaml.
"""
import argparse
import csv
import re
import sys
from pathlib import Path

import netCDF4
import numpy as np

# %time, cumulative seconds, self seconds, then calls and seconds per call (missing for some), name
FLAT_ROW = re.compile(r"^\s*-?(?:[\d.]+|nan)\s+[\d.]+\s+([\d.]+)\s+(?:\d+\s+(?:[\d.]+\s+[\d.]+\s+)?)?(\S.*?)\s*$")


def routine_name(symbol):
    """(module, routine) from a GNU or Intel Fortran symbol; the module is '' if there is none."""
    symbol = re.sub(r"(\.(constprop|isra|part|cold|lto_priv|\d+))+(\.\d+)*$", "", symbol)
    for pattern in (r"^__(\w+?)_MOD_(\w+)$", r"^(\w+?)_mp_(\w+?)_?$"):
        m = re.match(pattern, symbol)
        if m:
            return m[1], m[2]
    return "", symbol


def read_flat_profile(path):
    """Self seconds of each routine."""
    seconds, in_table = {}, False
    for line in path.read_text(errors="replace").splitlines():
        if re.match(r"^\s*time\s+seconds\s+seconds", line):
            in_table = True
        elif in_table:
            m = FLAT_ROW.match(line)
            if not m:
                break
            name = routine_name(m[2])
            seconds[name] = seconds.get(name, 0.0) + float(m[1])
    if not in_table:
        sys.exit(f"ERROR: no flat profile in {path}")
    return seconds


def read_partition(path, ranks):
    owner = np.loadtxt(path, dtype=np.int32)
    if owner.min() < 0 or owner.max() >= ranks:
        sys.exit(f"ERROR: {path} uses ranks {owner.min()} to {owner.max()}, but the run had {ranks} ranks")
    cells = np.bincount(owner, minlength=ranks)
    if cells.min() == 0:
        sys.exit(f"ERROR: {path} gives no cells to rank {cells.argmin()}, but the run had {ranks} ranks")
    return owner, cells


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("results", type=Path)
    parser.add_argument("-o", "--output", type=Path, default=Path("rank_profile.nc"))
    parser.add_argument("--top", type=int, default=8, help="number of hottest routines to include (default 8)")
    parser.add_argument("--partition", type=Path, help="partition file, if it is not in RESULTS_DIR")
    args = parser.parse_args()

    times = args.results / "rank_times.csv"
    if not times.is_file():
        sys.exit(f"ERROR: {times} is missing")
    with open(times) as f:
        rows = sorted(csv.DictReader(f), key=lambda row: int(row["rank"]))
    ranks = len(rows)
    if [int(row["rank"]) for row in rows] != list(range(ranks)):
        sys.exit(f"ERROR: {times} does not list ranks 0 to {ranks - 1} once each")
    compute = np.array([float(row["non_mpi_seconds"]) for row in rows])
    mpi = np.array([float(row["mpi_seconds"]) for row in rows])

    partition = args.partition
    if partition is None:
        found = list(args.results.glob(f"*.part.{ranks}"))
        if len(found) != 1:
            sys.exit(f"ERROR: expected one *.part.{ranks} file in {args.results}, found {len(found)}; use --partition")
        partition = found[0]
    owner, cells = read_partition(partition, ranks)

    logs = [args.results / "gprof_ranks" / f"rank{n}.log" for n in range(ranks)]
    missing = [path.name for path in logs if not path.is_file()]
    if missing:
        sys.exit(f"ERROR: {len(missing)} of {ranks} files are missing in {logs[0].parent}, such as {missing[0]}")
    profiles = [read_flat_profile(path) for path in logs]

    def routine(name):
        return np.array([profile.get(name, 0.0) for profile in profiles])

    names = {name for profile in profiles for name in profile}
    hottest = sorted(names, key=lambda name: (-routine(name).sum(), name))[: args.top]

    variables = [  # name, units, description, values
        ("compute_seconds", "s", "time outside MPI, whole program (mpiP)", compute),
        ("mpi_seconds", "s", "time in MPI, including waiting for other ranks (mpiP)", mpi),
        ("mpi_percent", "%", "share of the rank's time spent in MPI (mpiP)", 100 * mpi / (compute + mpi)),
        ("compute_ms_per_cell", "ms", "time outside MPI per grid cell", 1000 * compute / cells),
        ("cells_per_rank", "1", "number of grid cells", cells.astype(float)),
        ("gprof_seconds", "s", "CPU time in all routines that gprof can see",
         np.array([sum(profile.values()) for profile in profiles])),
    ]
    used = set()
    for module, name in hottest:
        label = "gprof_" + name
        if label in used:
            label = f"gprof_{module}_{name}"
        used.add(label)
        label = re.sub(r"\W", "_", label)
        where = f" in module {module}" if module else ""
        variables.append((label, "s", f"CPU time in {name}{where}, without the routines it calls (gprof)",
                          routine((module, name))))

    with netCDF4.Dataset(args.output, "w") as ds:
        ds.title = "MPAS time per MPI rank"
        ds.partition_file = partition.name
        ds.createDimension("n_partitions", ranks)
        ds.createDimension("max_cells_per_partition", cells.max())
        ds.createDimension("total_cells", len(owner))

        # The same variables as analysis_partition.py
        ds.createVariable("nic", "i4", ("n_partitions",))[:] = cells
        pic = np.zeros((ranks, cells.max()), dtype=np.int32)
        for n in range(ranks):
            pic[n, : cells[n]] = np.flatnonzero(owner == n)
        ds.createVariable("pic", "i4", ("n_partitions", "max_cells_per_partition"), zlib=True)[:] = pic
        ds.createVariable("partition_assignment", "i4", ("total_cells",), zlib=True)[:] = owner

        for name, units, description, values in variables:
            var = ds.createVariable(name, "f4", ("n_partitions",))
            var.units, var.long_name = units, description
            var[:] = values
        for name, _, description, values in variables:
            var = ds.createVariable(name + "_ratio", "f4", ("n_partitions",))
            var.units, var.long_name = "1", description + ", divided by the average over ranks"
            var[:] = values / values.mean() if values.mean() > 0 else 1.0

    print(f"{args.output}: {ranks} ranks, {len(owner)} cells, partition {partition.name}\n")
    print(f"{'variable':58} {'min':>10} {'mean':>10} {'max':>10}  max/mean  rank of max")
    for name, units, _, v in variables:
        ratio = v.max() / v.mean() if v.mean() > 0 else 1.0
        print(f"{name + ' (' + units + ')':58} {v.min():10.3f} {v.mean():10.3f} {v.max():10.3f}  {ratio:8.3f}  {v.argmax()}")


if __name__ == "__main__":
    main()
