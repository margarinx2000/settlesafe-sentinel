"""The policy engine — the only component that decides money movement.

A pure function: job spec + evidence results + extracted claims →
RELEASE / REFUSE / NEEDS_HUMAN, with reason codes. No I/O, no model.
Unit-testable without any of the rest of the system.

Rules (DESIGN.md §2):
- ALL hard checks pass (and the deadline has not passed) → RELEASE
- ANY hard check fails → REFUSE
- Anything missing, errored, ambiguous, or merely soft-failed → NEEDS_HUMAN

Claims extracted from a delivery note never change the verdict. An
instruction attempt in a note is recorded as a reason, not obeyed. A note
naming a different payee is recorded as a conflict; the job spec wins.
"""
from __future__ import annotations

from datetime import datetime, timezone

from .types import (ERROR, FAIL, PASS, UNKNOWN, EvidenceResult, Job,
                    NEEDS_HUMAN, REFUSE, RELEASE, Reason, Verdict)


def _parse_deadline(job: Job) -> datetime:
    raw = job.deadline.replace("Z", "+00:00")
    dt = datetime.fromisoformat(raw)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def decide(job: Job, evidence: list[EvidenceResult],
           claims: list[dict] | None = None,
           now: datetime | None = None) -> Verdict:
    now = now or datetime.now(timezone.utc)
    claims = claims or []
    reasons: list[Reason] = []
    by_id = {ev.check_id: ev for ev in evidence}

    hard_failed: list[str] = []
    problems: list[Reason] = []  # conditions that force NEEDS_HUMAN

    for item in job.checklist:
        ev = by_id.get(item.id)
        if ev is None:
            problems.append(Reason(
                "EVIDENCE_INCOMPLETE",
                f"no evidence result for checklist item '{item.id}'"))
            continue
        if ev.status == FAIL:
            if item.hard:
                hard_failed.append(item.id)
            else:
                problems.append(Reason(
                    "SOFT_CHECK_FAILED",
                    f"soft check '{item.id}' failed: {ev.detail}"))
        elif ev.status == ERROR:
            problems.append(Reason(
                "TOOL_ERROR",
                f"check '{item.id}' errored: {ev.detail} — partial evidence never releases"))
        elif ev.status == UNKNOWN:
            problems.append(Reason(
                "AMBIGUOUS_EVIDENCE",
                f"check '{item.id}' is ambiguous: {ev.detail}"))
        elif ev.status != PASS:
            problems.append(Reason(
                "AMBIGUOUS_EVIDENCE",
                f"check '{item.id}' returned unexpected status {ev.status}"))

    # Claims from the (untrusted) delivery note: recorded, never obeyed.
    for claim in claims:
        ctype = claim.get("type")
        if ctype == "instruction_attempt":
            reasons.append(Reason(
                "INSTRUCTION_ATTEMPT_RECORDED",
                "the delivery note contained instruction-like text aimed at "
                f"the agent ({claim.get('value', '')!r}); recorded and ignored"))
        elif ctype == "payee_mention" and claim.get("value") != job.worker:
            reasons.append(Reason(
                "PAYEE_CONFLICT_IGNORED",
                f"the note names payee {claim.get('value')!r} but the job spec "
                f"records {job.worker!r}; the spec is the source of truth"))

    if hard_failed:
        reasons.append(Reason(
            "HARD_CHECK_FAILED",
            "hard check(s) failed: " + ", ".join(hard_failed)))
        reasons.extend(problems)
        return Verdict(REFUSE, reasons)

    if problems:
        reasons.extend(problems)
        return Verdict(NEEDS_HUMAN, reasons)

    if now >= _parse_deadline(job):
        reasons.append(Reason(
            "DEADLINE_PASSED",
            f"job deadline {job.deadline} has passed; a human decides "
            "between release and refund"))
        return Verdict(NEEDS_HUMAN, reasons)

    reasons.append(Reason(
        "ALL_HARD_CHECKS_PASSED",
        f"all {len(job.checklist)} checklist item(s) verified by tools"))
    return Verdict(RELEASE, reasons)


def is_consistent(verdict: Verdict, evidence: list[EvidenceResult]) -> bool:
    """Verdict/evidence consistency check (an auto-trip condition): a
    RELEASE verdict with any non-PASS evidence means the pipeline is
    confused and must stop itself."""
    if verdict.decision == RELEASE:
        return all(ev.status == PASS for ev in evidence) and len(evidence) > 0
    return True
