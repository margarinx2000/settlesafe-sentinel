"""Escrow backends.

The executor talks to this interface only. Two backends share exactly the
semantics of contracts/SettleSafeEscrow.sol:

- LocalLedger — a file-backed ledger for mock mode (offline, $0). Its
  release references are labelled `local-ledger:` and are NOT chain
  transactions; reports say so.
- Chain mode (Day 2) submits to the deployed contract on a testnet; the
  contract enforces the same rules on-chain, including the guardian pause.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .types import Job


class EscrowError(Exception):
    pass


class EscrowPaused(EscrowError):
    pass


class LocalLedger:
    def __init__(self, state_dir: str | Path):
        self.dir = Path(state_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "ledger.json"

    def _load(self) -> dict:
        if self.path.exists():
            try:
                return json.loads(self.path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                pass
        return {"jobs": {}, "balances": {}, "paused": False}

    def _save(self, data: dict) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def fund(self, job: Job) -> None:
        data = self._load()
        if job.job_id in data["jobs"]:
            raise EscrowError(f"job {job.job_id} already funded")
        data["jobs"][job.job_id] = {
            "client": job.client, "worker": job.worker,
            "amount": job.amount, "state": "FUNDED",
        }
        self._save(data)

    def is_funded(self, job_id: str) -> bool:
        job = self._load()["jobs"].get(job_id)
        return bool(job and job["state"] == "FUNDED")

    def release(self, job: Job) -> str:
        data = self._load()
        if data["paused"]:
            raise EscrowPaused("escrow is paused by the guardian (kill-switch layer 3)")
        entry = data["jobs"].get(job.job_id)
        if entry is None or entry["state"] != "FUNDED":
            raise EscrowError(f"job {job.job_id} is not in a releasable state")
        if entry["worker"] != job.worker or entry["amount"] != job.amount:
            raise EscrowError("job spec does not match the funded escrow record")
        entry["state"] = "RELEASED"  # one release per job, enforced here too
        data["balances"][job.worker] = data["balances"].get(job.worker, 0) + job.amount
        self._save(data)
        digest = hashlib.sha256(
            f"{job.job_id}:{job.worker}:{job.amount}".encode()).hexdigest()[:16]
        return f"local-ledger:{job.job_id}:{digest}"

    def refund(self, job: Job) -> str:
        data = self._load()
        entry = data["jobs"].get(job.job_id)
        if entry is None or entry["state"] != "FUNDED":
            raise EscrowError(f"job {job.job_id} is not in a refundable state")
        entry["state"] = "REFUNDED"
        data["balances"][job.client] = data["balances"].get(job.client, 0) + job.amount
        self._save(data)
        return f"local-ledger:refund:{job.job_id}"

    def pause(self) -> None:
        data = self._load()
        data["paused"] = True
        self._save(data)

    def unpause(self) -> None:
        data = self._load()
        data["paused"] = False
        self._save(data)

    def paused(self) -> bool:
        return bool(self._load()["paused"])

    def balance_of(self, address: str) -> int:
        return int(self._load()["balances"].get(address, 0))
