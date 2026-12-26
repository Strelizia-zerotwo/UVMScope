"""Join a single, static managed-allocation map to a trace."""
from collections import Counter, defaultdict
from pathlib import Path
import re

from .reader import Reader


def allocations(log):
    ranges = []
    for line in Path(log).read_text(encoding="utf8").splitlines():
        if not line.startswith("managed="):
            continue
        m = re.match(r"managed=(\S+) address=(0x[\da-fA-F]+) bytes=(\d+)(?:\s|$)", line)
        if not m:
            raise ValueError("malformed managed allocation")
        name, address, length = m.groups()
        start = int(address, 16)
        end = start + int(length)
        if (end <= start or end > 1 << 64 or name == "<unmapped>" or
                any(n == name or (a < end and start < b) for a, b, n in ranges)):
            raise ValueError("need a single non-overlapping allocation map with unique names")
        ranges.append((start, end, name))
    if not ranges:
        raise ValueError("no managed allocations found")
    return sorted(ranges)


def objects(path, log, exclude=None):
    reader = Reader(path)
    ranges = allocations(log)
    windows = defaultdict(lambda: defaultdict(Counter))
    for e in reader.events():
        if e.address is None:
            continue
        start = e.address
        end = start + (e.size or 1)
        remaining = end - start
        row = windows[e.window]
        for lo, hi, name in ranges:
            if lo >= end:
                break
            if hi <= start:
                continue
            size = min(end, hi) - max(lo, start)
            remaining -= size
            if e.kind == "fault":
                row[name]["fault"] += 1
                row[name][f"fault_type_{e.fault_type}"] += 1
            elif e.size is None:
                row[name][e.kind] += 1
            else:
                row[name][e.kind + "_bytes"] += size
        if remaining:
            row["<unmapped>"][e.kind if e.size is None else e.kind + "_bytes"] += remaining
    result = defaultdict(Counter)
    selected = []
    for i, label in enumerate(reader.windows + (["<tail>"] if len(reader.windows) in windows else [])):
        if exclude and re.search(exclude, label):
            continue
        selected.append(label)
        for name, counts in windows[i].items():
            result[name].update(counts)
    if not any(n != "<unmapped>" for n in result):
        raise ValueError("no mapped events in selection; check log/trace pairing")
    for _, _, name in ranges:
        for metric in ("fault", "migration_bytes", "duplicate_bytes", "invalidate_bytes"):
            if reader.subscriptions is None or metric.removesuffix("_bytes") in reader.subscriptions:
                result[name].setdefault(metric, 0)
    return dict(integrity=reader.integrity(), selected=selected, objects=result)
