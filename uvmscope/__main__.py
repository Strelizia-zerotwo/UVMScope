import argparse
import sys
import json
import re
from dataclasses import asdict
from . import Trace, convert, summary


def main():
    args = sys.argv[1:]
    commands = ("summary", "convert", "page", "batch", "report", "objects")
    if args and args[0] not in (*commands, "-h", "--help"):
        from .launch import record
        try:
            return record(args[1:] if args[0] == "record" else args)
        except (OSError, ValueError) as exc:
            print(f"UVMScope: {exc}", file=sys.stderr)
            return 2
    cli = argparse.ArgumentParser(prog="uvmscope",
        epilog="Live capture: uvmscope [record] [--set invalidate] [-o output.trace] ./app [args...]")
    sub = cli.add_subparsers(dest="command", required=True)
    for name in commands:
        p = sub.add_parser(name)
        p.add_argument("trace")
        if name in ("summary", "report", "page"):
            p.add_argument("--page-size", type=int, default=4096)
        if name in ("convert", "report"):
            p.add_argument("-o", "--output", required=True)
        if name == "page":
            p.add_argument("address", type=lambda s: int(s, 0))
        if name == "batch":
            p.add_argument("gpu", type=int)
            p.add_argument("batch_id", type=int)
            p.add_argument("--client-type", type=int)
        if name == "report":
            p.add_argument("--log", help="static managed allocation log")
            p.add_argument("--limit", type=int, default=250000)
        if name == "objects":
            p.add_argument("log")
            p.add_argument("--exclude", help="regex for checkpoint labels to omit")
    a = cli.parse_args()
    try:
        if a.command == "summary":
            result = summary(a.trace, a.page_size)
        elif a.command == "objects":
            from .objects import objects
            result = objects(a.trace, a.log, a.exclude)
        elif a.command == "convert":
            result = {"integrity": convert(a.trace, a.output)}
        elif a.command == "report":
            from .report import render
            result = render(Trace(a.trace, a.page_size, a.limit), a.output, a.log)
        else:
            t = Trace(a.trace, getattr(a, "page_size", 4096))
            events = (t.page(a.address) if a.command == "page"
                      else t.batch(a.gpu, a.batch_id, a.client_type))
            result = dict(integrity=t.reader.integrity(), events=[asdict(e) for e in events])
        print(json.dumps(result, indent=2))
        return 2 if result["integrity"]["status"] in ("loss", "incomplete") else 0
    except (ValueError, OSError, re.error) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
