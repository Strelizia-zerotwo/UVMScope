"""Measure one managed-memory touch kernel. Run from the build's parent."""
import argparse
import csv
from pathlib import Path
import random
import re
import statistics
import subprocess
import time

p = argparse.ArgumentParser()
p.add_argument("directory", type=Path)
p.add_argument("--probe", default="./build03/probe")
p.add_argument("--ncu", default="/usr/local/cuda/bin/ncu")
p.add_argument("--rounds", type=int, default=5)
p.add_argument("--launcher", help="include UVMScope CLI")
a = p.parse_args()
a.directory.mkdir(mode=0o700)
modes = ["off", "basic", "full"]
if a.launcher:
    modes += ["uvm-fault", "uvm-full"]
values = {}
rand = random.Random(740)
with (a.directory / "timing.csv").open("x", newline="") as f:
    writer = csv.writer(f)
    writer.writerow(["round", "mode", "work_ms", "wall_ms", "passes"])
    for i in range(-1, a.rounds):
        rand.shuffle(modes)
        for mode in modes:
            prefix = a.directory / f"{i}-{mode}"
            command = [a.probe]
            if mode.startswith("uvm-"):
                command = [a.launcher, "--set", mode[4:], "-o", str(prefix)+".trace", a.probe]
            elif mode != "off":
                command = [a.ncu, "--set", mode, "--clock-control", "none",
                           "--cache-control", "none", "--launch-count", "1", a.probe]
            start = time.perf_counter()
            result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    timeout=55, text=True)
            elapsed = (time.perf_counter()-start)*1000
            text = result.stdout
            prefix.with_suffix(".log").write_text(text)
            work = re.search(r"PASS synchronized_ms=([\d.eE+-]+)", text)
            passes = re.search(r"(\d+)\s+pass(?:es)?\b", text)
            if result.returncode or not work or (mode in ("basic", "full") and not passes):
                raise SystemExit(f"Invalid {mode} run ({result.returncode})\n{text[:950]}\n{text[-250:]}")
            v = float(work[1]), elapsed, int(passes[1]) if passes else None
            writer.writerow([i, mode, *v])
            f.flush()
            values[i, mode] = v
            print(i, mode, *v, flush=True)
for mode in sorted(modes):
    print(mode, "median work_ms, wall_ms, paired ratios",
          *[statistics.median(values[i,mode][k] for i in range(a.rounds)) for k in (0,1)],
          *[statistics.median(values[i,mode][k]/values[i,"off"][k] for i in range(a.rounds)) for k in (0,1)])
