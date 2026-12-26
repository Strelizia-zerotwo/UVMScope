"""Streaming CSV reader. Integer precision is retained in both clock domains."""
import csv
import re
from dataclasses import dataclass
from pathlib import Path

EVENT_IDS = {"cpu_fault": 1, "migration": 2, "fault": 3, "replay": 4, "fatal_fault": 6,
             "duplicate": 7, "invalidate": 8, "thrashing": 10, "throttle_start": 11,
             "throttle_end": 12, "map_remote": 13}
SUPPORTED_MASK = sum(1 << index for index in EVENT_IDS.values())

FIELDS = {
    "cpu_fault": "cpu address access_type pid thread_id pc",
    "fatal_fault": "cpu address processor access_type fault_type reason",
    "thrashing": "cpu address size processors",
    "throttle_start": "cpu address processor",
    "throttle_end": "cpu address processor",
    "map_remote": "cpu address size src dst cause gpu_time",
    "fault": "cpu address gpu_time batch gpu client_type fault_type access_type gpc_or_channel client_id",
    "replay": "cpu gpu_time batch gpu client_type",
    "migration": "cpu address size src dst cause gpu_time gpu_end",
    "duplicate": "cpu address size processors",
    "invalidate": "cpu address size resident",
}
FIELDS = {k: v.split() for k, v in FIELDS.items()}
OPTIONAL = {"client_type", "fault_type", "access_type", "gpc_or_channel", "client_id"}


@dataclass(slots=True, frozen=True)
class Event:
    kind: str
    window: int
    cpu: int
    address: int | None = None
    size: int | None = None
    gpu_time: int | None = None
    gpu_end: int | None = None
    batch: int | None = None
    gpu: int | None = None
    client_type: int | None = None
    fault_type: int | None = None
    access_type: int | None = None
    gpc_or_channel: int | None = None
    client_id: int | None = None
    src: int | None = None
    dst: int | None = None
    cause: int | None = None
    processors: tuple[int, ...] = ()
    resident: int | None = None
    processor: int | None = None
    reason: int | None = None
    pid: int | None = None
    thread_id: int | None = None
    pc: int | None = None

    def overlaps(self, start, size):
        return (self.address is not None and self.address < start + size
                and self.address + (self.size or 1) > start)

    def row(self):
        for name in FIELDS[self.kind]:
            value = getattr(self, name)
            if name in ("address", "pc"):
                yield hex(value)
            elif name == "processors":
                yield "|".join(map(str, value))
            else:
                yield value


def uint(s):
    if not s.isascii() or not s.isdecimal() or len(s) > 20 or int(s) >= 1 << 64:
        raise ValueError(f"expected uint64, got {s!r}")
    return int(s)


def legacy(r):
    """Decode the radix from the writer layout, never from the digits."""
    tag, *a = r
    if tag == "F" and len(a) == 8:
        gpu, batch, client, fault, access, address, cpu, stamp = a
        return "fault", [cpu, hex(uint(address)), stamp, batch, gpu, client, fault, access, "", ""]
    if tag == "F" and len(a) == 7:
        gpu, batch, fault, access, address, cpu, stamp = a
        return "fault", [cpu, "0x"+address, stamp, batch, gpu, "", fault, access, "", ""]
    if tag == "R" and len(a) in (4, 5):
        return "replay", [a[-2], a[-1], a[1], a[0], a[2] if len(a) == 5 else ""]
    if tag == "fault" and len(a) == 7:
        return tag, [a[0], "0x"+a[1], *a[2:5], "", "", "", *a[5:]]
    if tag == "replay" and len(a) == 4:
        return tag, [*a, ""]
    if tag in ("migration", "duplicate", "invalidate"):
        return tag, a
    raise ValueError(f"unknown legacy row {tag!r} with {len(r)} columns")


def event(row, window, source):
    kind, args = legacy(row) if source == "legacy" else (row[0], row[1:])
    if kind not in FIELDS or len(args) != len(FIELDS[kind]):
        raise ValueError(f"unknown or malformed event {kind!r}")
    values = {}
    for name, s in zip(FIELDS[kind], args):
        if name in ("address", "pc"):
            if not re.fullmatch(r"0[xX][0-9a-fA-F]{1,16}", s):
                raise ValueError(f"invalid address {s!r}")
            values[name] = int(s, 16)
        elif name == "processors":
            values[name] = tuple(map(uint, s.split("|"))) if s else ()
        elif kind == "fatal_fault" and name == "fault_type" and values["processor"] == 0:
            if s:
                raise ValueError("CPU fatal fault has no GPU fault type")
        elif not s and name in OPTIONAL and source != "v2":
            continue
        else:
            values[name] = uint(s)
    e = Event(kind, window, **values)
    if e.size is not None and (not e.size or e.address + e.size > 1 << 64):
        raise ValueError("invalid byte range")
    return e


class Reader:
    def __init__(self, path):
        self.path = Path(path)
        self.schema = 0
        self.subscriptions = None
        self.source = "legacy"
        self.driver = "unknown"
        self.capacity = self.poll_us = None
        self.windows = []
        self.processors = {}
        self.loss = {}
        self.dropped = None
        self.status = "unfinished"
        self.count = 0

    def events(self, writer=None):
        if self.status != "unfinished" or self.count:
            raise ValueError("reader is single-use")
        ended = False
        last = None
        with self.path.open(encoding="utf-8-sig", newline="") as f:
            rows = csv.reader(f, strict=True)
            try:
                for r in rows:
                    if ended or not r:
                        raise ValueError("empty record or data after footer")
                    tag = r[0]
                    if tag == "uvmscope":
                        if last or not ((len(r) == 6 and r[1] == "1" and r[2] in ("v2", "imported"))
                                        or (len(r) == 7 and r[1:3] == ["2", "v2"])):
                            raise ValueError("unsupported or misplaced schema header")
                        self.source, self.driver = r[2:4]
                        self.schema = int(r[1])
                        self.capacity, self.poll_us = map(uint, r[4:6])
                        if self.schema == 2:
                            mask = uint(r[6])
                            if not mask or mask & ~SUPPORTED_MASK:
                                raise ValueError("unsupported event mask")
                            self.subscriptions = [k for k, i in EVENT_IDS.items() if mask & (1 << i)]
                        if writer:
                            raise ValueError("input already has a schema")
                    elif tag == "processor":
                        _, idx, uuid = r
                        if not re.fullmatch("[0-9a-fA-F]{32}", uuid):
                            raise ValueError("invalid processor UUID")
                        self.processors[uint(idx)] = uuid
                    elif tag == "checkpoint":
                        _, label, dropped = r
                        if uint(dropped) < (self.dropped or 0):
                            raise ValueError("decreasing cumulative drop count")
                        self.dropped = uint(dropped)
                        self.windows.append(label)
                    elif tag == "drop" and self.source == "v2":
                        _, i, lost = r
                        if uint(i) in self.loss:
                            raise ValueError("duplicate loss counter")
                        if self.subscriptions and uint(i) not in [EVENT_IDS[k] for k in self.subscriptions]:
                            raise ValueError("drop outside event mask")
                        self.loss[uint(i)] = uint(lost)
                    elif tag == "end" and self.source == "v2":
                        _, n, dropped = r
                        if (last != "checkpoint" or self.windows[-1] != "stop"
                                or uint(n) != self.count or uint(dropped) != self.dropped
                                or sum(self.loss.values()) != self.dropped):
                            raise ValueError("footer/checkpoint mismatch")
                        ended = True
                    else:
                        if self.subscriptions and tag not in self.subscriptions:
                            raise ValueError("event outside subscription mask")
                        if self.schema == 1 and tag in {"cpu_fault", "fatal_fault", "thrashing",
                                                       "throttle_start", "throttle_end", "map_remote"}:
                            raise ValueError("extended events require schema 2")
                        e = event(r, len(self.windows), self.source)
                        self.count += 1
                        if writer:
                            writer.writerow([e.kind, *e.row()])
                        yield e
                    if writer and tag in ("checkpoint", "processor"):
                        writer.writerow(r)
                    last = tag
            except (csv.Error, ValueError) as exc:
                raise ValueError(f"{self.path}:{rows.line_num}: {exc}") from exc
        if last is None:
            raise ValueError("empty trace")
        if self.dropped or self.loss:
            self.status = "loss"
        elif self.source == "v2":
            self.status = "closed" if ended else "incomplete"
        else:
            self.status = "legacy-unverified" if last == "checkpoint" else "incomplete"

    def integrity(self):
        return dict(source=self.source, schema=self.schema, subscriptions=self.subscriptions,
                    behavior_equivalence="unverified", driver=self.driver, queue=self.capacity,
                    poll_us=self.poll_us, status=self.status, dropped=self.dropped,
                    drop_by_id=self.loss, checkpoints=len(self.windows))


def convert(path, output):
    reader = Reader(path)
    with Path(output).open("x", newline="", encoding="utf-8") as out:
        try:
            writer = csv.writer(out, lineterminator="\n")
            writer.writerow(["uvmscope", 1, "imported", "unknown", 0, 0])
            for _ in reader.events(writer):
                pass
        except Exception:
            out.close()
            Path(output).unlink()
            raise
    return reader.integrity()
