"""Launch a single CUDA application via the official CUDA tools loader."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from .reader import Reader

SETS = ("invalidate", "replicas", "fault", "migration", "policy", "core", "full")


def record(argv):
    p = argparse.ArgumentParser(prog="uvmscope record", allow_abbrev=False)
    p.add_argument("--set", choices=SETS, default="invalidate")
    p.add_argument("-o", "--output", type=Path)
    p.add_argument("--queue-log2", type=int, default=16)
    p.add_argument("application", help="single Linux CUDA executable")
    p.add_argument("args", nargs=argparse.REMAINDER)
    a = p.parse_args(argv)
    if not sys.platform.startswith("linux"):
        p.error("live capture requires Linux")
    if not 1 <= a.queue_log2 <= 21:
        p.error("queue-log2 must be 1..21")
    lib = Path(os.environ.get("UVMSCOPE_COLLECTOR", ""))
    if not lib.is_file():
        p.error("use the CMake-built uvmscope launcher with UVMSCOPE_LAUNCHER=ON")
    if os.environ.get("CUDA_INJECTION64_PATH"):
        p.error("another CUDA tool is already configured")
    dest = (a.output or Path(f"{Path(a.application).name}-{os.getpid()}.trace")).absolute()
    if os.path.lexists(dest):
        p.error(f"output already exists: {dest}")
    with tempfile.TemporaryDirectory(prefix=".uvmscope-", dir=dest.parent) as directory:
        raw = Path(directory) / "data"
        env = dict(os.environ, CUDA_INJECTION64_PATH=str(lib.resolve()), UVMSCOPE_OUTPUT=str(raw),
                   UVMSCOPE_SET=a.set, UVMSCOPE_LOG2=str(a.queue_log2))
        # Pass argv literally and bind the collector to the exec'd process.
        cmd = ["/bin/sh", "-c", 'export UVMSCOPE_PID=$$; exec "$@"', "uvmscope", a.application, *a.args]
        rc = subprocess.run(cmd, env=env).returncode
        if rc:
            print(f"UVMScope: application exited with {rc}; no validated trace", file=sys.stderr)
            return rc if rc > 0 else 128 - rc
        if not raw.is_file() or not (Path(directory) / "data.done").is_file():
            p.error("no complete capture; check managed allocation, CUPTI support, queue size and normal exit")
        reader = Reader(raw)
        counts = {}
        for e in reader.events():
            counts[e.kind] = counts.get(e.kind, 0) + 1
        if reader.status != "closed":
            p.error(f"trace rejected: {reader.status}")
        raw.chmod(0o600)
        os.link(raw, dest)
        print(f"UVMScope  {a.set}  |  {dest}", file=sys.stderr)
        print("  ".join(f"{k}={counts.get(k,0)}" for k in reader.subscriptions), file=sys.stderr)
        print("Queue drops=0  |  Behavior equivalence unverified", file=sys.stderr)
    return 0
