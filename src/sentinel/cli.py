"""Command-line interface for SettleSafe Sentinel.

  python3 src/run.py make-fixtures   build the sample delivery repos + jobs,
                                     and reset the sample jobs' demo state
                                     so the next run processes them live
  python3 src/run.py run             process every job in jobs/inbox/
  python3 src/run.py run-job FILE    process one job spec
  python3 src/run.py halt --cause X  trip the kill switch (a human action)
  python3 src/run.py clear-halt      clear the kill switch (a human action)
  python3 src/run.py status          agent state, jobs, balances
  python3 src/run.py dashboard       read-only monitor UI + HALT button
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from .agent import Sentinel
from .audit import system_event
from .fixtures import make_fixtures


def main(argv: list[str] | None = None, root: Path | None = None) -> int:
    root = root or Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(prog="sentinel")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("make-fixtures")
    sub.add_parser("run")
    p_job = sub.add_parser("run-job")
    p_job.add_argument("file")
    p_halt = sub.add_parser("halt")
    p_halt.add_argument("--cause", default="manual halt from the CLI")
    sub.add_parser("clear-halt")
    sub.add_parser("status")
    p_dash = sub.add_parser("dashboard")
    p_dash.add_argument("--host", default="127.0.0.1")
    p_dash.add_argument("--port", type=int,
                        default=int(os.environ.get("DASHBOARD_PORT", "8765")))
    args = parser.parse_args(argv)

    if args.command == "make-fixtures":
        info = make_fixtures(root)
        print(json.dumps(info, indent=2))
        return 0

    if args.command == "dashboard":
        from .dashboard import serve
        server = serve(root, host=args.host, port=args.port)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        return 0

    sentinel = Sentinel(root)

    if args.command == "run":
        results = sentinel.run_inbox()
        for name, outcome in results:
            print(f"{name}: {outcome}")
        return 0
    if args.command == "run-job":
        print(sentinel.process_job_file(args.file))
        return 0
    if args.command == "halt":
        info = sentinel.kill_switch.trip(args.cause, by="human (CLI)")
        system_event(sentinel.logs_root, "kill_switch_tripped",
                     cause=args.cause, by="human (CLI)",
                     tripped_at=info["tripped_at"])
        print(f"HALTED: {info['cause']} at {info['tripped_at']}")
        return 0
    if args.command == "clear-halt":
        if sentinel.kill_switch.clear(by="human (CLI)"):
            system_event(sentinel.logs_root, "kill_switch_cleared", by="human (CLI)")
            print("Kill switch cleared by a human.")
        else:
            print("Kill switch was not tripped.")
        return 0
    if args.command == "status":
        ks = sentinel.kill_switch
        print(f"kill_switch: {'TRIPPED ' + str(ks.trip_info()) if ks.tripped() else 'clear'}")
        print(f"escrow_paused: {sentinel.ledger.paused()}")
        states = sentinel.state_store._load()
        print(f"jobs: {json.dumps(states, indent=2)}")
        return 0
    return 1
