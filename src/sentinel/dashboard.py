"""Monitor dashboard — read-only web UI over logs/, plus the HALT button.

The dashboard reads the same files the CLI reads: job states and the
ledger in logs/state/, run traces in logs/traces/, reports in
logs/reports/. It starts no runs and moves no money. The single write
it can perform is the kill switch: POST /halt trips the same HALT flag
file the CLI trips (kill-switch layer 1), and the running agent stops
at its next check. Clearing the halt stays a CLI action, so a halted
agent is never un-halted from the monitoring page.

Standard library only. Bind defaults to localhost.
"""
from __future__ import annotations

import html
import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from .audit import system_event
from .killswitch import KillSwitch

_NAME_RE = re.compile(r"[A-Za-z0-9._-]+")


def _read_json(path: Path) -> dict:
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {}
    return {}


def collect_status(root: str | Path) -> dict:
    root = Path(root)
    logs_root = root / "logs"
    state_dir = logs_root / "state"
    ks = KillSwitch(state_dir)
    ledger = _read_json(state_dir / "ledger.json")
    runs = []
    traces_dir = logs_root / "traces"
    if traces_dir.exists():
        for path in sorted(traces_dir.glob("run-*.jsonl"), reverse=True):
            run_id = path.stem
            verdict = ""
            try:
                for line in path.read_text(
                        encoding="utf-8", errors="replace").splitlines():
                    event = json.loads(line)
                    if event.get("kind") == "run_finished":
                        verdict = event.get("verdict", "")
            except (json.JSONDecodeError, OSError):
                pass
            runs.append({
                "run_id": run_id,
                "verdict": verdict,
                "report": (logs_root / "reports" / f"{run_id}.md").exists(),
            })
    return {
        "kill_switch": {"tripped": ks.tripped(), "info": ks.trip_info()},
        "escrow_paused": bool(ledger.get("paused", False)),
        "jobs": _read_json(state_dir / "jobs.json"),
        "ledger_jobs": ledger.get("jobs", {}),
        "balances": ledger.get("balances", {}),
        "runs": runs,
    }


def _page(status: dict) -> str:
    ks = status["kill_switch"]
    ks_html = (f"<p class='halted'>KILL SWITCH TRIPPED — "
               f"{html.escape(str(ks['info']))}</p>" if ks["tripped"]
               else "<p class='ok'>Kill switch: clear</p>")
    jobs = "".join(
        f"<tr><td>{html.escape(str(j))}</td><td>{html.escape(str(s))}</td></tr>"
        for j, s in sorted(status["jobs"].items())) or "<tr><td colspan=2>none</td></tr>"
    balances = "".join(
        f"<tr><td>{html.escape(str(a))}</td><td>{html.escape(str(v))}</td></tr>"
        for a, v in sorted(status["balances"].items())) or "<tr><td colspan=2>none</td></tr>"
    runs = "".join(
        f"<tr><td>{html.escape(r['run_id'])}</td>"
        f"<td>{html.escape(r['verdict'])}</td>"
        f"<td><a href='/trace/{html.escape(r['run_id'])}'>trace</a>"
        + (f" · <a href='/report/{html.escape(r['run_id'])}'>report</a>"
           if r["report"] else "")
        + "</td></tr>"
        for r in status["runs"]) or "<tr><td colspan=3>none</td></tr>"
    return f"""<!doctype html>
<html><head><meta charset="utf-8"><title>SettleSafe Sentinel — monitor</title>
<meta http-equiv="refresh" content="5">
<style>body{{font-family:system-ui,sans-serif;margin:2em;max-width:60em}}
.halted{{color:#b00;font-weight:700}} .ok{{color:#070}}
table{{border-collapse:collapse}} td,th{{border:1px solid #ccc;padding:.3em .6em}}
button{{background:#b00;color:#fff;border:0;padding:.6em 1.2em;font-size:1em;cursor:pointer}}</style>
</head><body>
<h1>SettleSafe Sentinel — monitor</h1>
{ks_html}
<p>Escrow paused (guardian): {status["escrow_paused"]}</p>
<form method="post" action="/halt"
      onsubmit="return confirm('Trip the kill switch? The agent stops at its next check.')">
  <button type="submit">HALT — trip the kill switch</button>
</form>
<h2>Jobs</h2><table><tr><th>Job</th><th>State</th></tr>{jobs}</table>
<h2>Balances (local ledger)</h2><table><tr><th>Address</th><th>Balance</th></tr>{balances}</table>
<h2>Runs</h2><table><tr><th>Run</th><th>Verdict</th><th>Audit trail</th></tr>{runs}</table>
<p><a href="/api/status">/api/status</a> (JSON)</p>
</body></html>"""


def make_handler(root: Path):
    logs_root = root / "logs"
    state_dir = logs_root / "state"

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep the console clean
            pass

        def _send(self, code: int, body: str, ctype: str) -> None:
            data = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _serve_file(self, subdir: str, name: str, suffix: str) -> None:
            if not _NAME_RE.fullmatch(name) or ".." in name:
                self._send(400, "bad name", "text/plain")
                return
            path = (logs_root / subdir / f"{name}{suffix}").resolve()
            if path.parent != (logs_root / subdir).resolve() \
                    or not path.exists():
                self._send(404, "not found", "text/plain")
                return
            text = path.read_text(encoding="utf-8", errors="replace")
            self._send(200, f"<pre>{html.escape(text)}</pre>",
                       "text/html; charset=utf-8")

        def do_GET(self):
            path = urlparse(self.path).path
            if path == "/":
                self._send(200, _page(collect_status(root)),
                           "text/html; charset=utf-8")
            elif path == "/api/status":
                self._send(200, json.dumps(collect_status(root), indent=2),
                           "application/json")
            elif path.startswith("/report/"):
                self._serve_file("reports", unquote(path[8:]), ".md")
            elif path.startswith("/trace/"):
                self._serve_file("traces", unquote(path[7:]), ".jsonl")
            else:
                self._send(404, "not found", "text/plain")

        def do_POST(self):
            path = urlparse(self.path).path
            if path != "/halt":
                self._send(404, "not found", "text/plain")
                return
            ks = KillSwitch(state_dir)
            info = ks.trip("manual halt from the dashboard",
                           by="human (dashboard)")
            system_event(logs_root, "kill_switch_tripped",
                         cause=info["cause"], by="human (dashboard)",
                         tripped_at=info["tripped_at"])
            self._send(200,
                       "<p><strong>Kill switch tripped.</strong> The agent "
                       "stops at its next check. Clear it from the CLI: "
                       "<code>python3 src/run.py clear-halt</code></p>"
                       "<p><a href='/'>back to the monitor</a></p>",
                       "text/html; charset=utf-8")

    return Handler


def serve(root: str | Path, host: str = "127.0.0.1",
          port: int = 8765) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), make_handler(Path(root)))
    print(f"SettleSafe Sentinel monitor: http://{host}:{server.server_address[1]}/")
    return server
