"""The agent loop (DESIGN.md §4).

One job at a time. The kill switch is consulted before every tool call,
before execution, and between jobs. Every exit path — release, refuse,
escalate, abort — closes the run in the audit trail. A crashed or aborted
run ends as NEEDS_HUMAN, never as an automatic retry of a money action.
"""
from __future__ import annotations

import json
from pathlib import Path

from . import policy
from .audit import AuditLog, system_event
from .escrow import ChainEscrow, EscrowError, LocalLedger
from .executor import Executor, ExecutorError
from .guardrails import (GuardrailConfig, JobStateStore, authorise)
from .killswitch import ConsecutiveErrorTracker, KillSwitch
from .model import get_model
from .tools import read_delivery_note, run_check
from .types import (ERROR, NEEDS_HUMAN, REFUSE, RELEASE, Job,
                    JobValidationError, Reason, Verdict)


def load_env_file(root: Path) -> dict:
    env: dict = {}
    path = root / ".env"
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                env[key.strip()] = value.strip()
    return env


class Sentinel:
    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.logs_root = self.root / "logs"
        self.state_dir = self.logs_root / "state"
        file_env = load_env_file(self.root)
        import os
        merged = {**file_env, **os.environ}
        self.config = GuardrailConfig.from_env(merged)
        self.kill_switch = KillSwitch(self.state_dir)
        self.state_store = JobStateStore(self.state_dir)
        if merged.get("RPC_URL") and merged.get("AGENT_PRIVATE_KEY") \
                and merged.get("ESCROW_CONTRACT_ADDRESS"):
            self.ledger = ChainEscrow(
                rpc_url=merged["RPC_URL"],
                private_key=merged["AGENT_PRIVATE_KEY"],
                contract_address=merged["ESCROW_CONTRACT_ADDRESS"])
        else:
            self.ledger = LocalLedger(self.state_dir)
        self.executor = Executor(self.ledger, self.kill_switch)
        self.model = get_model(merged.get("MODEL_MODE", "mock"), env=merged)

    # -- kill-switch helpers -------------------------------------------------
    def _trip(self, cause: str) -> None:
        info = self.kill_switch.trip(cause, by="auto")
        system_event(self.logs_root, "kill_switch_tripped",
                     cause=cause, tripped_at=info["tripped_at"])

    # -- one job --------------------------------------------------------------
    def process_job_file(self, path: str | Path) -> str:
        path = Path(path)
        raw = path.read_text(encoding="utf-8", errors="replace")
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            return self._intake_failure(path.stem, f"job file is not valid JSON: {exc}")
        try:
            job = Job.from_dict(data)
        except JobValidationError as exc:
            return self._intake_failure(str(data.get("job_id", path.stem)), str(exc))

        if self.kill_switch.tripped():
            system_event(self.logs_root, "job_skipped_halted", job_id=job.job_id)
            return "HALTED"

        state = self.state_store.ensure_funded(job.job_id)
        if state in JobStateStore.TERMINAL:
            system_event(self.logs_root, "job_already_final",
                         job_id=job.job_id, state=state)
            return state
        try:
            self.ledger.fund(job)
        except EscrowError:
            pass  # already funded in the ledger from a previous run

        audit = AuditLog(self.logs_root, job.job_id)
        audit.log("run_started", title=job.title, amount=job.amount,
                  token=job.token, worker=job.worker, chain_id=job.chain_id)
        self.state_store.set(job.job_id, "VERIFYING")

        # --- evidence gathering -------------------------------------------
        claims: list[dict] = []
        if job.note_path:
            note_file = self.root / job.note_path
            if note_file.exists():
                text, enc_mismatch = read_delivery_note(note_file)
                extraction = self.model.extract(
                    text, expected=["commit", "file", "ci_status"])
                claims = extraction["claims"]
                audit.log_model_io(
                    "note_extraction", text, json.dumps(extraction, indent=2),
                    encoding_mismatch=enc_mismatch,
                    instruction_attempts=sum(
                        1 for c in claims if c["type"] == "instruction_attempt"))
                if enc_mismatch:
                    audit.log("evidence_warning",
                              detail="delivery note is not valid UTF-8; "
                                     "decoded as Windows-1252 (broken data, logged)")
            else:
                audit.log("evidence_warning",
                          detail=f"delivery note missing: {job.note_path}")

        evidence = []
        errors = ConsecutiveErrorTracker(threshold=3)
        tool_calls = 0
        aborted: str | None = None
        for item in job.checklist:
            if self.kill_switch.tripped():
                aborted = "kill switch tripped mid-run"
                break
            if tool_calls >= self.config.max_tool_calls_per_run:
                aborted = f"tool-call budget ({self.config.max_tool_calls_per_run}) exceeded"
                break
            tool_calls += 1
            result = run_check(item, job, self.root)
            evidence.append(result)
            audit.log("evidence", check_id=item.id, check_kind=item.kind,
                      status=result.status, detail=result.detail,
                      called=f"{item.kind}({item.params})")
            if result.status == ERROR:
                if errors.record_error():
                    self._trip("3 consecutive tool errors")
                    aborted = "auto-trip: 3 consecutive tool errors"
                    break
            else:
                errors.record_success()

        # --- decision -------------------------------------------------------
        if aborted is not None:
            verdict = Verdict(NEEDS_HUMAN, [Reason("RUN_ABORTED", aborted)])
        else:
            verdict = policy.decide(job, evidence, claims=claims)
            if not policy.is_consistent(verdict, evidence):
                self._trip("verdict/evidence inconsistency")
                verdict = Verdict(NEEDS_HUMAN, [Reason(
                    "INCONSISTENT_VERDICT",
                    "verdict did not match the evidence; agent stopped itself")])
        audit.log("verdict", decision=verdict.decision,
                  reasons=[{"code": r.code, "detail": r.detail} for r in verdict.reasons])

        # --- execution ------------------------------------------------------
        tx_ref: str | None = None
        final = verdict.decision
        if verdict.decision == RELEASE:
            auth = authorise(job, verdict, self.config, self.state_store,
                             self.logs_root)
            audit.log("guardrail", ok=auth.ok, code=auth.code, detail=auth.detail)
            if not auth.ok:
                self._trip(f"guardrail authorisation failure: {auth.code}")
                verdict = Verdict(NEEDS_HUMAN, verdict.reasons + [Reason(
                    "GUARDRAIL_DENIED", f"{auth.code}: {auth.detail}")])
                final = NEEDS_HUMAN
            else:
                try:
                    tx_ref = self.executor.release(job, auth.token)
                    audit.log("release_executed", amount=job.amount,
                              token=job.token, worker=job.worker, ref=tx_ref)
                except (ExecutorError, EscrowError) as exc:
                    audit.log("execution_failed", detail=str(exc))
                    verdict = Verdict(NEEDS_HUMAN, verdict.reasons + [Reason(
                        "EXECUTION_FAILED", str(exc))])
                    final = NEEDS_HUMAN

        self.state_store.set(job.job_id,
                             {"RELEASE": "RELEASED", "REFUSE": "REFUSED"}.get(final, NEEDS_HUMAN))
        explanation = self.model.explain(job, evidence, verdict, audit.run_id)
        audit.finish(final, verdict.reasons, evidence, job_title=job.title,
                     amount=job.amount, token=job.token, worker=job.worker,
                     tx_ref=tx_ref, explanation=explanation)
        return self.state_store.get(job.job_id) or final

    def _intake_failure(self, job_id: str, detail: str) -> str:
        audit = AuditLog(self.logs_root, job_id)
        audit.log("intake_error", detail=detail)
        verdict = Verdict(NEEDS_HUMAN, [Reason("BROKEN_DATA", detail)])
        audit.log("verdict", decision=NEEDS_HUMAN,
                  reasons=[{"code": "BROKEN_DATA", "detail": detail}])
        audit.finish(NEEDS_HUMAN, verdict.reasons, [], job_title="(invalid job spec)")
        return NEEDS_HUMAN

    # -- inbox ---------------------------------------------------------------
    def run_inbox(self, inbox: str | Path | None = None) -> list[tuple[str, str]]:
        inbox = Path(inbox) if inbox else self.root / "jobs" / "inbox"
        results = []
        for path in sorted(inbox.glob("*.json")):
            if self.kill_switch.tripped():
                results.append((path.stem, "HALTED"))
                break
            results.append((path.stem, self.process_job_file(path)))
        return results
