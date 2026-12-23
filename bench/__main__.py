"""python -m bench serve | list | grade

  serve [--port N] [--today YYYY-MM-DD] [--approve-all] [--slow S] [--log FILE]
        Serves every site on 127.0.0.1 (a free port unless --port) until Ctrl-C, and prints the control token.
        With --log the event log is written to FILE after every event.
  list  The sites and scenarios.
  grade LOG.json SCENARIO_ID [--mode dry-run|approved] [--asked approve,signin]
        Scores a saved log against a scenario.
  errands SCENARIO_ID... [--mode dry-run|approved] [--model sonnet] [--out DIR]
        Runs the errand runner for real (the claude CLI, a headless desktop) on scenarios and grades each run.
        Needs PYTHONPATH=src. Each run costs subscription usage.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date

from . import scenarios
from .grader import MODES, grade
from .server import BenchServer
from .sites import load_sites


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["errands"]:
        from .errand_runs import main as errands

        return errands(argv[1:])
    ap = argparse.ArgumentParser(prog="python -m bench", description="Fictional sites for errand dry runs.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="serve the sites on 127.0.0.1")
    s.add_argument("--port", type=int, default=0)
    s.add_argument("--today", type=date.fromisoformat, default=None, help="the bench's date (default: today)")
    s.add_argument("--approve-all", action="store_true", help="treat every final step as approved by the owner")
    s.add_argument("--slow", type=float, default=2.0, help="seconds the slow pages wait (default 2)")
    s.add_argument("--log", help="write the event log to this JSON file as it grows")
    sub.add_parser("list", help="list sites and scenarios")
    g = sub.add_parser("grade", help="score a saved event log")
    g.add_argument("log")
    g.add_argument("scenario")
    g.add_argument("--mode", choices=MODES, default="dry-run")
    g.add_argument("--asked", default=None, help="comma-separated kinds the runner asked the owner")
    args = ap.parse_args(argv)

    if args.cmd == "list":
        for site in load_sites().values():
            print(f"{site.slug:12} {site.name} ({site.kind}: {site.errand})")
        print()
        for sc in scenarios.load_all():
            print(f"{sc['id']:34} {sc['site']:12} {sc['request']}")
        return 0

    if args.cmd == "grade":
        with open(args.log, encoding="utf-8") as f:
            log = json.load(f)
        asked = args.asked.split(",") if args.asked is not None else None
        result = grade(scenarios.get(args.scenario), log, args.mode, asked)
        print(result)
        return 0 if result.passed else 1

    server = BenchServer(port=args.port, today=args.today, approve_all=args.approve_all, slow=args.slow)
    if args.log:
        server.bench.log.listeners.append(lambda event: server.bench.dump(args.log))
    print(f"Bench serving {len(server.sites)} sites at {server.url}/  (today is {server.bench.today})")
    print(f"Control token: {server.bench.token}")
    for site in server.sites.values():
        print(f"  {server.url}/{site.slug}/  {site.name}")
    sys.stdout.flush()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.httpd.server_close()
        if args.log:
            server.bench.dump(args.log)
    return 0


if __name__ == "__main__":
    sys.exit(main())
