"""Paired analysis for the two-GPU disturbance example, with run-level resampling."""
import csv
import random
import statistics as st
import sys
from collections import Counter
from pathlib import Path

from .reader import Reader

MODES = {"off", "repeat", "basic", "gpu", "reuse", "lean", "replicas", "core",
         "full", "policy", "invalidate"}


def interval(values, stat, rng):
    # Preserve alternating launch order, using adjacent round pairs as blocks.
    blocks = list(zip(values[::2], values[1::2]))
    sims = sorted(stat([v for pair in rng.choices(blocks, k=len(blocks)) for v in pair])
                  for _ in range(3000))
    return [round(x, 3) for x in (stat(values), sims[75], sims[2924])]


def winner(r):
    return 100 * r["winners"].count(r["first"]) / len(r["winners"])


def analyze(path):
    path = Path(path)
    runs = {}
    traces = 0
    with (path / "runs.csv").open(newline="") as f:
        for r in csv.DictReader(f):
            w, m, i = r["workload"], r["mode"], int(r["round"])
            if (w not in {"serial", "race"} or m not in MODES or (w, m, i) in runs or
                    (w == "race" and (r["first"] != str(i % 2) or len(r["winners"]) != 256 or
                                      set(r["winners"]) - {"0", "1"}))):
                raise ValueError(f"invalid trial {w} {m} {i}")
            if m not in {"off", "repeat", "basic", "gpu", "reuse"}:
                rd = Reader(path / f"{w}-{i}-{m}.trace")
                r["events"] = Counter(e.kind for e in rd.events())
                if rd.status != "closed":
                    raise ValueError(f"discard incomplete trace {rd.path}")
                traces += 1
            if i >= 0:
                runs[w, m, i] = r
    n = max(i for _, _, i in runs) + 1
    modes = sorted({m for _, m, _ in runs})
    if n % 2 or len(runs) != 2*len(modes)*n:
        raise ValueError("expected matched even number of rounds")
    rng = random.Random(47371)
    print(f"rounds={n} closed_traces_including_warmup={traces}")
    out = []
    for w in ("serial", "race"):
        ref = [runs[w, "off", i] for i in range(n)]
        for m in modes:
            trials = [runs[w, m, i] for i in range(n)]
            d = dict(workload=w, mode=m, rounds=n)
            for field in ("work_us", "total_us"):
                ratios = [100*(float(a[field])/float(b[field])-1) for a, b in zip(trials, ref)]
                d[field] = round(st.median(float(a[field]) for a in trials), 3)
                center, lo, hi = interval(ratios, st.median, rng)
                d[field+"_pct"], d[field+"_lo"], d[field+"_hi"] = center, lo, hi
            if w == "race":
                d["first_win_pct"] = round(st.mean(map(winner, trials)), 3)
                diff = [winner(a)-winner(b) for a, b in zip(trials, ref)]
                d["diff_pp"], d["diff_lo"], d["diff_hi"] = interval(diff, st.mean, rng)
                d["mixed_rounds"] = sum(len(set(r["winners"])) > 1 for r in trials)
                d["win0_round_equiv"] = sum(r["winners"].count("0") for r in trials) / 256
            if "events" in trials[0]:
                for kind in sorted(set().union(*(r["events"] for r in trials))):
                    d[kind+"_median"] = st.median(r["events"][kind] for r in trials)
            if trials[0]["gpu_callbacks"]:
                d["gpu_callbacks_median"] = st.median(int(r["gpu_callbacks"]) for r in trials)
            out.append(d)
    return out


if __name__ == "__main__":
    rows = analyze(sys.argv[1])
    with Path(sys.argv[2]).open("x", newline="") as f:
        writer = csv.DictWriter(f, list(dict.fromkeys(k for d in rows for k in d)))
        writer.writeheader()
        writer.writerows(rows)
