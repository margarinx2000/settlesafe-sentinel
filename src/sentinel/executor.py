"""Executor — the ONLY component that can move funds.

It holds no opinions: it takes a job plus a guardrail authorisation token,
re-verifies that the token matches the job exactly (id, amount, payee,
chain), checks the kill switch one final time, and submits the release to
the escrow backend. Without a token it refuses to run at all.
"""
from __future__ import annotations

from .escrow import ChainEscrow, LocalLedger
from .guardrails import AuthToken
from .killswitch import KillSwitch
from .types import Job


class ExecutorError(Exception):
    pass


class Executor:
    def __init__(self, backend: LocalLedger | ChainEscrow,
                 kill_switch: KillSwitch):
        self.backend = backend
        self.kill_switch = kill_switch

    def release(self, job: Job, token: AuthToken) -> str:
        if token is None:
            raise ExecutorError("no guardrail authorisation token — refusing to run")
        if (token.job_id != job.job_id or token.amount != job.amount
                or token.worker != job.worker or token.chain_id != job.chain_id):
            raise ExecutorError("authorisation token does not match the job")
        if self.kill_switch.tripped():
            raise ExecutorError("kill switch is tripped — release blocked")
        return self.backend.release(job)
