"""Run from a fresh output directory. Each command runs the same application once."""
import csv
import random
import statistics as st
import subprocess
import sys
from pathlib import Path

launcher, app = sys.argv[1:3]
rng = random.Random(8471)
rows = []
for block in range(6):
    modes = ["off", "repeat", "invalidate", "full"]
    rng.shuffle(modes)
    for mode in modes:
        out = Path(f"{block}-{mode}")
        cmd = [app, "16"]
        if mode not in ("off", "repeat"):
            args = [] if mode == "invalidate" else ["--set", mode, "--queue-log2", "19"]
            cmd = [launcher, *args, "-o", str(out)+".trace", *cmd]
        rc = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
        out.with_suffix(".log").write_text(rc.stderr)
        if rc.returncode:
            raise SystemExit(rc.stderr)
        trials = list(csv.reader(rc.stdout.splitlines()))
        if len(trials) != 16:
            raise ValueError(rc.stdout)
        for r, first, zero, duration in trials:
            wins = 256-int(zero) if int(first) else int(zero)
            rows.append((block, mode, int(r), int(first), wins/256, float(duration)))
with open("observations.csv","x", newline="") as f:
    w=csv.writer(f)
    w.writerow(["block","mode","iteration","first","first_share","work_us"])
    w.writerows(rows)
for m in modes:
    sample = [r for r in rows if r[1]==m]
    print(m, len(sample), "first_share", st.mean(r[4] for r in sample),
          "median_us", st.median(r[5] for r in sample),
          "per_process", [st.mean(r[4] for r in sample if r[0]==b) for b in range(6)])
