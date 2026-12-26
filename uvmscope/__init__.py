"""UVMScope offline tools. Processor IDs are UVM indices, not CUDA ordinals."""
from collections import Counter, defaultdict
from .reader import Event, Reader, convert


def check_size(size):
    if size <= 0 or size & (size - 1):
        raise ValueError("page size must be a positive power of two")


def summarize(events, page_size=4096):
    check_size(page_size)
    counts, matrix, directions, causes, sizes = (Counter() for _ in range(5))
    by_gpu, access, fault_types = Counter(), Counter(), Counter()
    pages, batch_pages = set(), set()
    batches, replays = Counter(), Counter()
    windows = defaultdict(set)
    remote, remote_causes, cpu_access, fatal_reasons = (Counter() for _ in range(4))
    active, intervals, anomalies = {}, [], Counter()
    thrash_sets = Counter()
    for e in events:
        counts[e.kind] += 1
        if e.kind in ("fault", "replay"):
            key = (e.gpu, e.batch, e.client_type)
            windows[key].add(e.window)
            if e.kind == "replay":
                replays[key] += 1
                continue
            page = e.address // page_size
            pages.add(page)
            batch_pages.add((key, page))
            by_gpu[e.gpu] += 1
            batches[key] += 1
            access[str(e.access_type) if e.access_type is not None else "unknown"] += 1
            fault_types[str(e.fault_type) if e.fault_type is not None else "unknown"] += 1
        elif e.kind == "migration":
            matrix[e.src, e.dst] += e.size
            route = ("cpu" if e.src == 0 else "gpu") + "_to_" + ("cpu" if e.dst == 0 else "gpu")
            directions[route] += e.size
            causes[e.cause] += e.size
            sizes[e.size] += 1
        elif e.kind == "map_remote":
            remote[e.src, e.dst] += e.size
            remote_causes[e.cause] += e.size
        elif e.kind == "cpu_fault":
            cpu_access[e.access_type] += 1
        elif e.kind == "fatal_fault":
            fatal_reasons[e.reason] += 1
        elif e.kind == "thrashing":
            thrash_sets[e.processors] += 1
        elif e.kind in ("throttle_start", "throttle_end"):
            # Preserve queue order. Never guess a pair after duplicate starts.
            key = (e.processor, e.address)
            if e.kind == "throttle_start":
                if key in active:
                    anomalies["duplicate_starts"] += 1
                    active[key] = None
                else:
                    active[key] = e.cpu
            elif key not in active:
                anomalies["orphan_ends"] += 1
            else:
                begin = active.pop(key)
                if begin is None or begin > e.cpu:
                    anomalies["invalid_pairs"] += 1
                else:
                    intervals.append(e.cpu - begin)
    if active:
        anomalies["open_keys"] = len(active)
    repeated = counts["fault"] - len(batch_pages)
    return {
        "records": sum(counts.values()), "counts": dict(counts), "page_bytes": page_size,
        "faults": dict(unique_va_pages=len(pages), by_processor=dict(by_gpu),
                       access_type=dict(access), fault_type=dict(fault_types),
                       batch_keys=len(batches), repeated_page_records=repeated,
                       repeated_fraction=repeated / counts["fault"] if counts["fault"] else None,
                       keys_without_replay=len(batches.keys() - replays.keys()),
                       replay_only_keys=len(replays.keys() - batches.keys()),
                       multi_replay_keys=sum(n > 1 for n in replays.values()),
                       keys_spanning_windows=sum(len(s) > 1 for s in windows.values())),
        "cpu_fault_access_types": dict(cpu_access), "fatal_reasons": dict(fatal_reasons),
        "thrashing_sets": [dict(processors=list(k), records=n) for k, n in thrash_sets.items()],
        "remote_mapping": dict(mapped_bytes_by_cause=dict(remote_causes),
                               routes=[dict(mapper=a, resident=b, mapped_bytes=n)
                                       for (a, b), n in sorted(remote.items())]),
        "throttling": dict(pairs=len(intervals), anomalies=dict(anomalies),
                           mean_ns=sum(intervals)/len(intervals) if intervals else None,
                           max_ns=max(intervals, default=None)),
        "migration": dict(total_bytes=sum(matrix.values()), direction_bytes=dict(directions),
                          cause_bytes=dict(causes), size_histogram=dict(sizes),
                          matrix=[dict(src=s, dst=d, bytes=n) for (s, d), n in sorted(matrix.items())])
    }


def _finish(result, reader):
    result["integrity"] = reader.integrity()
    subs = reader.subscriptions
    if subs is not None:
        for name in subs:
            result["counts"].setdefault(name, 0)
        for key, event in [("migration", "migration"), ("faults", "fault"),
                           ("cpu_fault_access_types", "cpu_fault"), ("fatal_reasons", "fatal_fault"),
                           ("remote_mapping", "map_remote"), ("thrashing_sets", "thrashing")]:
            if event not in subs:
                result[key] = None
        if "fault" in subs and "replay" not in subs:
            for k in ("keys_without_replay", "replay_only_keys", "multi_replay_keys"):
                result["faults"][k] = None
        if not {"throttle_start", "throttle_end"}.issubset(subs):
            result["throttling"] = None
    if reader.status in ("incomplete", "loss") and result["throttling"] is not None:
        result["throttling"] = {"unavailable": reader.status}
    return result


def summary(path, page_size=4096):
    reader = Reader(path)
    result = summarize(reader.events(), page_size)
    return _finish(result, reader)


class Trace:
    def __init__(self, path, page_size=4096, limit=None):
        check_size(page_size)
        self.page_size = page_size
        self.reader = Reader(path)
        self.events = []
        for e in self.reader.events():
            if limit is not None and len(self.events) >= limit:
                raise ValueError("report limit exceeded; use summary or raise --limit explicitly")
            self.events.append(e)

    def summary(self):
        return _finish(summarize(self.events, self.page_size), self.reader)

    def region(self, start, size):
        if start < 0 or size <= 0 or start + size > 1 << 64:
            raise ValueError("invalid virtual address range")
        return sorted((e for e in self.events if e.overlaps(start, size)), key=lambda e: e.cpu)

    def page(self, address):
        return self.region(address // self.page_size * self.page_size, self.page_size)

    def batch(self, gpu, batch_id, client_type=None):
        return sorted((e for e in self.events if e.gpu == gpu and e.batch == batch_id
                       and (client_type is None or client_type == e.client_type)), key=lambda e: e.cpu)


def load(path, page_size=4096):
    return Trace(path, page_size)
