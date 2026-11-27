"""Audit logger: append-only JSONL trace + per-run Markdown report.

Nothing in the agent acts without logging. Every run gets
`logs/traces/<run_id>.jsonl` (one JSON object per event) and, when it
finishes, `logs/reports/<run_id>.md` that a judge can read.
"""
from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


class AuditLog:
    def __init__(self, logs_root: str | Path, job_id: str):
        self.root = Path(logs_root)
        self.traces_dir = self.root / "traces"
        self.reports_dir = self.root / "reports"
        self.traces_dir.mkdir(parents=True, exist_ok=True)
        self.reports_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
        safe_job = "".join(c if c.isalnum() or c in "-_" else "-" for c in job_id)
        self.run_id = f"run-{stamp}-{safe_job}"
        self.job_id = job_id
        self.trace_path = self.traces_dir / f"{self.run_id}.jsonl"
        self.report_path = self.reports_dir / f"{self.run_id}.md"
        self._step = 0
        self.events: list[dict] = []
        self.started_at = utc_now_iso()

    def log(self, kind: str, **fields) -> dict:
        self._step += 1
        event = {
            "ts": utc_now_iso(),
            "ts_epoch": time.time(),
            "run_id": self.run_id,
            "job_id": self.job_id,
            "step": self._step,
            "kind": kind,
            **fields,
        }
        with self.trace_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(event, ensure_ascii=False) + "\n")
        self.events.append(event)
        return event

    def log_model_io(self, kind: str, prompt_text: str, output_text: str, **fields) -> dict:
        """Model inputs/outputs are hash-referenced in the trace; the full
        text of sample runs is kept alongside in the report."""
        return self.log(
            kind,
            model_input_hash=sha256_text(prompt_text),
            model_output_hash=sha256_text(output_text),
            model_output=output_text,
            **fields,
        )

    def finish(self, verdict: str, reasons: list, evidence: list,
               job_title: str = "", amount: int = 0, token: str = "",
               worker: str = "", tx_ref: str | None = None,
               explanation: str = "") -> Path:
        lines = [
            f"# Run report — {self.run_id}",
            "",
            f"- Job: `{self.job_id}` {job_title}",
            f"- Started: {self.started_at} · Finished: {utc_now_iso()}",
            f"- Verdict: **{verdict}**",
            f"- Amount held: {amount} {token} · Worker: `{worker}`",
        ]
        if tx_ref:
            lines.append(f"- Release reference: `{tx_ref}`")
        lines += ["", "## Evidence", "",
                  "| Check | Kind | Result | Detail |",
                  "|---|---|---|---|"]
        for ev in evidence:
            detail = ev.detail.replace("|", "/")
            lines.append(f"| {ev.check_id} | {ev.kind} | {ev.status} | {detail} |")
        lines += ["", "## Policy reasons", ""]
        for r in reasons:
            lines.append(f"- `{r.code}` — {r.detail}")
        if explanation:
            lines += ["", "## Explanation (written by the model, after the decision)", "",
                      explanation]
        lines += ["", f"Full trace: `logs/traces/{self.run_id}.jsonl`", ""]
        self.report_path.write_text("\n".join(lines), encoding="utf-8")
        self.log("run_finished", verdict=verdict,
                 report=str(self.report_path.name))
        return self.report_path


def system_event(logs_root: str | Path, kind: str, **fields) -> dict:
    """An event outside any single run (kill-switch trips/clears, daemon
    lifecycle). Appended to logs/traces/system.jsonl."""
    root = Path(logs_root)
    traces = root / "traces"
    traces.mkdir(parents=True, exist_ok=True)
    event = {"ts": utc_now_iso(), "kind": kind, **fields}
    with (traces / "system.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(event, ensure_ascii=False) + "\n")
    return event


def released_amount_last_24h(logs_root: str | Path, now: float | None = None) -> int:
    """Sum of amounts released in the last 24h, read from run traces.
    Used by the per-day cap guardrail."""
    root = Path(logs_root)
    traces = root / "traces"
    if not traces.exists():
        return 0
    cutoff = (now if now is not None else time.time()) - 24 * 3600
    total = 0
    for path in traces.glob("run-*.jsonl"):
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if event.get("kind") == "release_executed":
                ts = event.get("ts_epoch", 0)
                if ts >= cutoff:
                    total += int(event.get("amount", 0))
    return total
