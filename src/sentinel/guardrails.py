"""Guardrail layer — sits between the policy engine and the executor.

The executor refuses to run without an authorisation token from here.
Checks: verdict is RELEASE, chain is an allowed testnet (mainnet ids are
refused in code even if configured), per-release cap, rolling per-day cap,
payee present in the job spec, and the idempotency state machine (a job
leaves FUNDED exactly once; re-running a finished job is a no-op).
"""
from __future__ import annotations

import json
import secrets
from dataclasses import dataclass
from pathlib import Path

from .audit import released_amount_last_24h
from .types import (FUNDED, NEEDS_HUMAN, REFUSED, RELEASED, VERIFYING, Job,
                    Verdict, RELEASE)

# Real-money networks. Refused in code regardless of configuration.
MAINNET_CHAIN_IDS = {1, 10, 56, 100, 137, 8453, 42161, 43114, 59144}


@dataclass
class GuardrailConfig:
    max_release: int = 1000
    max_daily: int = 2500
    allowed_chains: tuple[int, ...] = (31337, 84532)
    max_tool_calls_per_run: int = 40

    @classmethod
    def from_env(cls, env: dict) -> "GuardrailConfig":
        chains = tuple(int(x) for x in env.get("ALLOWED_CHAINS", "31337,84532").split(",") if x)
        return cls(
            max_release=int(env.get("MAX_RELEASE", "1000")),
            max_daily=int(env.get("MAX_DAILY", "2500")),
            allowed_chains=chains,
            max_tool_calls_per_run=int(env.get("MAX_TOOL_CALLS_PER_RUN", "40")),
        )


class JobStateStore:
    """The idempotency state machine, persisted as JSON.
    FUNDED -> VERIFYING -> RELEASED / REFUSED / NEEDS_HUMAN (terminal)."""

    TERMINAL = {RELEASED, REFUSED, NEEDS_HUMAN}

    def __init__(self, state_dir: str | Path):
        self.dir = Path(state_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "jobs.json"

    def _load(self) -> dict:
        if self.path.exists():
            try:
                return json.loads(self.path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                return {}
        return {}

    def _save(self, data: dict) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def get(self, job_id: str) -> str | None:
        return self._load().get(job_id)

    def set(self, job_id: str, state: str) -> None:
        data = self._load()
        data[job_id] = state
        self._save(data)

    def ensure_funded(self, job_id: str) -> str:
        state = self.get(job_id)
        if state is None:
            self.set(job_id, FUNDED)
            return FUNDED
        return state


@dataclass
class AuthToken:
    token_id: str
    job_id: str
    amount: int
    worker: str
    chain_id: int


@dataclass
class AuthResult:
    ok: bool
    code: str
    detail: str
    token: AuthToken | None = None
    cap_breach: bool = False  # a cap-breach attempt auto-trips the kill switch


def authorise(job: Job, verdict: Verdict, config: GuardrailConfig,
              state_store: JobStateStore, logs_root: str | Path) -> AuthResult:
    if verdict.decision != RELEASE:
        return AuthResult(False, "NOT_RELEASE_VERDICT",
                          f"verdict is {verdict.decision}, not RELEASE")
    if job.chain_id in MAINNET_CHAIN_IDS:
        return AuthResult(False, "MAINNET_REFUSED",
                          f"chain {job.chain_id} is a mainnet; refused in code")
    if job.chain_id not in config.allowed_chains:
        return AuthResult(False, "CHAIN_NOT_ALLOWED",
                          f"chain {job.chain_id} not in allowlist {config.allowed_chains}")
    if not job.worker:
        return AuthResult(False, "PAYEE_MISSING",
                          "job spec records no worker address")
    if job.amount > config.max_release:
        return AuthResult(False, "CAP_PER_RELEASE",
                          f"amount {job.amount} exceeds per-release cap {config.max_release}",
                          cap_breach=True)
    spent = released_amount_last_24h(logs_root, token=job.token)
    if spent + job.amount > config.max_daily:
        return AuthResult(False, "CAP_DAILY",
                          f"24h released {spent} {job.token} + {job.amount} exceeds daily cap {config.max_daily}",
                          cap_breach=True)
    state = state_store.get(job.job_id)
    if state in JobStateStore.TERMINAL:
        return AuthResult(False, "ALREADY_FINAL",
                          f"job already finished as {state}; re-run is a no-op")
    if state not in (FUNDED, VERIFYING):
        return AuthResult(False, "JOB_NOT_FUNDED",
                          f"job state is {state!r}, expected FUNDED")
    token = AuthToken(token_id=secrets.token_hex(8), job_id=job.job_id,
                      amount=job.amount, worker=job.worker,
                      chain_id=job.chain_id)
    return AuthResult(True, "AUTHORISED",
                      "caps, chain, payee and idempotency checks passed",
                      token=token)
