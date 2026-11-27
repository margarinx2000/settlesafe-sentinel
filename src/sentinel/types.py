"""Shared types for SettleSafe Sentinel.

A Job is the source of truth for a payment: who gets paid, how much, and
which checklist items must verify. Evidence text (delivery notes) is never
a source of truth — it only ever produces claims that tools then check.
"""
from __future__ import annotations

from dataclasses import dataclass, field

# Evidence statuses
PASS = "PASS"
FAIL = "FAIL"
ERROR = "ERROR"      # the tool itself failed (timeout, unreadable, ...)
UNKNOWN = "UNKNOWN"  # the tool ran but the result is ambiguous

# Verdicts
RELEASE = "RELEASE"
REFUSE = "REFUSE"
NEEDS_HUMAN = "NEEDS_HUMAN"

# Job lifecycle states (idempotency state machine)
FUNDED = "FUNDED"
VERIFYING = "VERIFYING"
RELEASED = "RELEASED"
REFUSED = "REFUSED"


class JobValidationError(ValueError):
    """Raised when a job spec fails intake validation. The run ends as
    NEEDS_HUMAN with this message in the trace — the agent never guesses."""


@dataclass
class CheckItem:
    id: str
    kind: str  # commit | ci | file_hash
    params: dict = field(default_factory=dict)
    hard: bool = True


@dataclass
class Job:
    job_id: str
    title: str
    client: str
    worker: str          # payee — only ever taken from the job spec
    amount: int          # smallest unit of the token
    token: str
    deadline: str        # ISO 8601, UTC
    checklist: list[CheckItem]
    note_path: str | None = None  # delivery note (untrusted evidence text)
    chain_id: int = 31337

    @classmethod
    def from_dict(cls, data: dict) -> "Job":
        if not isinstance(data, dict):
            raise JobValidationError("job spec is not a JSON object")
        required = ["job_id", "title", "client", "worker", "amount",
                    "token", "deadline", "checklist"]
        for key in required:
            if key not in data:
                raise JobValidationError(f"job spec is missing field: {key}")
        if not isinstance(data["amount"], int) or data["amount"] <= 0:
            raise JobValidationError("amount must be a positive integer")
        if not isinstance(data["checklist"], list) or not data["checklist"]:
            raise JobValidationError("checklist must be a non-empty list")
        items: list[CheckItem] = []
        seen: set[str] = set()
        for raw in data["checklist"]:
            if not isinstance(raw, dict) or "id" not in raw or "kind" not in raw:
                raise JobValidationError("each checklist item needs an id and a kind")
            if raw["kind"] not in ("commit", "ci", "file_hash"):
                raise JobValidationError(f"unknown check kind: {raw['kind']}")
            if raw["id"] in seen:
                raise JobValidationError(f"duplicate checklist item id: {raw['id']}")
            seen.add(raw["id"])
            items.append(CheckItem(id=raw["id"], kind=raw["kind"],
                                   params=raw.get("params", {}),
                                   hard=raw.get("hard", True)))
        return cls(
            job_id=str(data["job_id"]), title=str(data["title"]),
            client=str(data["client"]), worker=str(data["worker"]),
            amount=data["amount"], token=str(data["token"]),
            deadline=str(data["deadline"]), checklist=items,
            note_path=data.get("note_path"),
            chain_id=int(data.get("chain_id", 31337)),
        )


@dataclass
class EvidenceResult:
    check_id: str
    kind: str
    status: str  # PASS | FAIL | ERROR | UNKNOWN
    detail: str
    raw_hash: str | None = None


@dataclass
class Reason:
    code: str
    detail: str


@dataclass
class Verdict:
    decision: str  # RELEASE | REFUSE | NEEDS_HUMAN
    reasons: list[Reason] = field(default_factory=list)
