"""Kill switch — three layers, checked constantly.

Layer 1 (soft halt): a HALT flag file. `tripped()` re-reads the file on
every call, so a halt tripped from the CLI or the dashboard stops a running
agent at its next check — sub-second, mid-run, before any money action.
Only a human clears it; no tool, model output or input file can.

Layer 2 (auto-trip): the agent trips the switch itself on 3 consecutive
tool errors, a guardrail authorisation failure, a cap-breach attempt, or a
verdict/evidence inconsistency (see agent.py).

Layer 3 (on-chain halt): the escrow contract's guardian pause — mirrored
by the local ledger backend in mock mode (escrow.py).
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path


class KillSwitch:
    def __init__(self, state_dir: str | Path):
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.flag_path = self.state_dir / "HALT"

    def tripped(self) -> bool:
        return self.flag_path.exists()

    def trip_info(self) -> dict | None:
        if not self.flag_path.exists():
            return None
        try:
            return json.loads(self.flag_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {"cause": "flag file present (unreadable)", "by": "unknown"}

    def trip(self, cause: str, by: str = "auto") -> dict:
        info = {
            "tripped_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "cause": cause,
            "by": by,
        }
        self.flag_path.write_text(json.dumps(info, indent=2), encoding="utf-8")
        return info

    def clear(self, by: str = "human") -> bool:
        """Manual-only by design: this is called from the CLI by a person.
        Returns True if a flag was actually cleared."""
        if self.flag_path.exists():
            self.flag_path.unlink()
            return True
        return False


class ConsecutiveErrorTracker:
    """Auto-trip condition: N consecutive tool errors means the agent is
    confused about its environment; it stops itself."""

    def __init__(self, threshold: int = 3):
        self.threshold = threshold
        self.count = 0

    def record_error(self) -> bool:
        """Returns True when the threshold is reached (trip now)."""
        self.count += 1
        return self.count >= self.threshold

    def record_success(self) -> None:
        self.count = 0
