"""Escrow backends.

The executor talks to this interface only. Two backends share exactly the
semantics of contracts/SettleSafeEscrow.sol:

- LocalLedger — a file-backed ledger for mock mode (offline, $0). Its
  release references are labelled `local-ledger:` and are NOT chain
  transactions; reports say so.
- ChainEscrow — submits to the deployed contract over `cast` (Day 2).
  The contract enforces the same rules on-chain, including the guardian
  pause. Selected only when RPC_URL, AGENT_PRIVATE_KEY and
  ESCROW_CONTRACT_ADDRESS are all configured; the key lives in the
  environment / .env only, is passed to `cast` as an argument, and is
  redacted from every error message this module produces.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from datetime import datetime, timezone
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


def _job_key(job_id: str) -> str:
    """Deterministic bytes32 id for a job on-chain."""
    return "0x" + hashlib.sha256(job_id.encode()).hexdigest()


def _checklist_hash(job: Job) -> str:
    ids = [item.id for item in job.checklist]
    return "0x" + hashlib.sha256(json.dumps(ids).encode()).hexdigest()


class ChainEscrow:
    """Escrow backend talking to SettleSafeEscrow via `cast`.

    One key funds and releases: on a real deployment the funding call
    records that key as the job's client, and the contract's `agent`
    must be the same address for `release` to succeed. `pause` only
    works if the key is also the contract's guardian; on the demo
    deployment it is. Amounts are the job's smallest-unit amounts,
    sent as the native-token value.
    """

    def __init__(self, rpc_url: str, private_key: str,
                 contract_address: str, cast_path: str | None = None,
                 runner=None):
        self.rpc_url = rpc_url
        self._key = private_key
        self.contract = contract_address
        self.cast = cast_path or shutil.which("cast") or str(
            Path.home() / "workspace" / "tools" / "cast")
        self._runner = runner or self._subprocess_runner

    # -- cast plumbing ----------------------------------------------------
    def _subprocess_runner(self, argv: list[str]) -> str:
        proc = subprocess.run(argv, capture_output=True, text=True,
                              timeout=120)
        if proc.returncode != 0:
            raise EscrowError(self._redact(
                proc.stderr.strip() or f"cast exited {proc.returncode}"))
        return proc.stdout

    def _redact(self, text: str) -> str:
        return text.replace(self._key, "[redacted]") if self._key else text

    def _call(self, signature: str, *args: str) -> str:
        return self._runner([self.cast, "call", self.contract, signature,
                             *args, "--rpc-url", self.rpc_url])

    def _send(self, signature: str, *args: str,
              value: int | None = None) -> str:
        argv = [self.cast, "send", self.contract, signature, *args,
                "--private-key", self._key, "--rpc-url", self.rpc_url,
                "--json"]
        if value is not None:
            argv += ["--value", str(value)]
        out = self._runner(argv)
        try:
            return json.loads(out)["transactionHash"]
        except (json.JSONDecodeError, KeyError) as exc:
            raise EscrowError(f"unparseable cast send output: {exc}")

    def _job_state(self, job_id: str) -> int:
        out = self._call(
            "getJob(bytes32)(address,address,uint256,uint256,bytes32,uint8)",
            _job_key(job_id))
        lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
        if len(lines) < 6:
            raise EscrowError(f"unexpected getJob output: {out!r}")
        return int(lines[5].split()[0])

    # -- backend interface (same semantics as LocalLedger) -----------------
    def fund(self, job: Job) -> None:
        if self._job_state(job.job_id) != 0:
            raise EscrowError(f"job {job.job_id} already funded")
        deadline = int(datetime.fromisoformat(
            job.deadline.replace("Z", "+00:00")).timestamp())
        if deadline <= int(datetime.now(timezone.utc).timestamp()):
            raise EscrowError("job deadline is not in the future")
        self._send("fund(bytes32,address,uint256,bytes32)",
                   _job_key(job.job_id), job.worker, str(deadline),
                   _checklist_hash(job), value=job.amount)

    def is_funded(self, job_id: str) -> bool:
        return self._job_state(job_id) == 1

    def release(self, job: Job) -> str:
        if self.paused():
            raise EscrowPaused(
                "escrow is paused by the guardian (kill-switch layer 3)")
        if self._job_state(job.job_id) != 1:
            raise EscrowError(f"job {job.job_id} is not in a releasable state")
        tx = self._send("release(bytes32)", _job_key(job.job_id))
        return f"chain:{tx}"

    def refund(self, job: Job) -> str:
        if self._job_state(job.job_id) != 1:
            raise EscrowError(f"job {job.job_id} is not in a refundable state")
        tx = self._send("refund(bytes32)", _job_key(job.job_id))
        return f"chain:refund:{tx}"

    def pause(self) -> None:
        self._send("pause()")

    def unpause(self) -> None:
        self._send("unpause()")

    def paused(self) -> bool:
        return self._call("paused()(bool)").strip().lower().startswith("true")

    def balance_of(self, address: str) -> int:
        out = self._runner([self.cast, "balance", address,
                            "--rpc-url", self.rpc_url])
        return int(out.strip().split()[0])
