"""Standalone report. Never embed UUIDs. Addresses and checkpoint labels remain private."""
import json
from pathlib import Path
from .objects import allocations


def render(trace, output, log=None):
    origin = min((e.cpu for e in trace.events), default=0)
    rows = []
    for e in sorted(trace.events, key=lambda e: e.cpu):
        if e.cpu - origin > 2**53 - 1 or (e.size or 0) > 2**53 - 1:
            raise ValueError("report range exceeds JS precision")
        rows.append([e.kind, e.cpu-origin, e.window, hex(e.address) if e.address is not None else None,
                     e.size, e.gpu, e.batch, e.client_type, e.fault_type, e.access_type, e.src,
                     e.dst, e.cause, e.processors or None, e.resident,
                     str(e.gpu_time) if e.gpu_time is not None else None, e.processor, e.reason,
                     e.pid, e.thread_id, hex(e.pc) if e.pc is not None else None])
    ranges = [(hex(a), hex(b), n) for a, b, n in allocations(log)] if log else []
    data = dict(rows=rows, name=trace.reader.path.name, windows=trace.reader.windows,
                size=str(trace.page_size), ranges=ranges, integrity=trace.reader.integrity())
    payload = json.dumps(data, separators=(",", ":")).replace("<", r"\u003c")
    template = Path(__file__).with_name("view.html").read_text(encoding="utf8")
    with Path(output).open("x", encoding="utf8") as f:
        f.write(template.replace("__TRACE__", payload))
    return dict(output=str(output), records=len(rows), integrity=data["integrity"])
