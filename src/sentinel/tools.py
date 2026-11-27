"""Evidence tools — deterministic, read-only, typed results.

Each tool returns an EvidenceResult (PASS / FAIL / ERROR / UNKNOWN) or
raises nothing: failures are data. The agent retries ERRORs with a bound;
a FAIL is a fact and is never retried into a PASS. No tool can move money,
and every tool is parameterised by the job spec — never by free text.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import time
from pathlib import Path

from .types import ERROR, FAIL, PASS, CheckItem, EvidenceResult, Job

MAX_ATTEMPTS = 2  # bounded retries, for ERROR results only


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args],
                          capture_output=True, text=True, timeout=15)


def check_commit(item: CheckItem, base: Path) -> EvidenceResult:
    repo = base / item.params.get("repo", "")
    sha = str(item.params.get("sha", ""))
    if not (repo / ".git").exists():
        return EvidenceResult(item.id, item.kind, ERROR,
                              f"repository not found at {item.params.get('repo')}")
    proc = _git(repo, "rev-parse", "--verify", f"{sha}^{{commit}}")
    if proc.returncode != 0:
        return EvidenceResult(item.id, item.kind, FAIL,
                              f"commit {sha} was not found in the repository")
    full = proc.stdout.strip()
    subject = _git(repo, "log", "-1", "--format=%s", full).stdout.strip()
    return EvidenceResult(item.id, item.kind, PASS,
                          f"commit {full[:12]} exists: {subject!r}",
                          raw_hash=full)


def check_ci(item: CheckItem, base: Path) -> EvidenceResult:
    """Reads the delivery repo's recorded CI result for the commit
    (ci-status.json — the local stand-in for a CI API, same interface)."""
    repo = base / item.params.get("repo", "")
    sha = str(item.params.get("sha", ""))
    status_file = repo / "ci-status.json"
    if not status_file.exists():
        return EvidenceResult(item.id, item.kind, ERROR,
                              "no CI result recorded for this delivery")
    try:
        data = json.loads(status_file.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        return EvidenceResult(item.id, item.kind, ERROR,
                              f"CI result unreadable: {exc}")
    proc = _git(repo, "rev-parse", "--verify", f"{sha}^{{commit}}")
    if proc.returncode != 0:
        return EvidenceResult(item.id, item.kind, FAIL,
                              f"CI was recorded for unknown commit {sha}")
    full = proc.stdout.strip()
    if data.get("sha") != full:
        return EvidenceResult(item.id, item.kind, FAIL,
                              "CI result is for a different commit than the one claimed")
    conclusion = data.get("conclusion")
    if conclusion == "success":
        return EvidenceResult(item.id, item.kind, PASS,
                              f"CI success for commit {full[:12]}", raw_hash=full)
    return EvidenceResult(item.id, item.kind, FAIL,
                          f"CI conclusion is {conclusion!r} for commit {full[:12]}")


def check_file_hash(item: CheckItem, base: Path) -> EvidenceResult:
    path = base / item.params.get("path", "")
    expected = str(item.params.get("sha256", "")).lower()
    if not path.exists():
        return EvidenceResult(item.id, item.kind, FAIL,
                              f"delivery file not found: {item.params.get('path')}")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest == expected:
        return EvidenceResult(item.id, item.kind, PASS,
                              f"sha256 matches ({digest[:12]}…)", raw_hash=digest)
    return EvidenceResult(item.id, item.kind, FAIL,
                          f"sha256 mismatch: got {digest[:12]}…, expected {expected[:12]}…",
                          raw_hash=digest)


_DISPATCH = {"commit": check_commit, "ci": check_ci, "file_hash": check_file_hash}


def run_check(item: CheckItem, job: Job, base: Path) -> EvidenceResult:
    """Run one checklist item with bounded retries on ERROR only."""
    fn = _DISPATCH.get(item.kind)
    if fn is None:
        return EvidenceResult(item.id, item.kind, ERROR,
                              f"no tool implemented for check kind {item.kind!r}")
    result = fn(item, base)
    attempts = 1
    while result.status == ERROR and attempts < MAX_ATTEMPTS:
        time.sleep(0.1)
        result = fn(item, base)
        attempts += 1
    if attempts > 1:
        result.detail += f" (after {attempts} attempts)"
    return result


def read_delivery_note(path: Path) -> tuple[str, bool]:
    """Returns (text, encoding_mismatch). A note that declares one encoding
    and uses another is broken data; we surface that instead of guessing."""
    raw = path.read_bytes()
    try:
        return raw.decode("utf-8"), False
    except UnicodeDecodeError:
        return raw.decode("windows-1252", errors="replace"), True
