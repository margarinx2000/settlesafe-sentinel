"""Model adapter — one interface, three backends.

The model only ever (a) extracts claims from an untrusted delivery note
and (b) explains a verdict the policy engine already made. It has no
tools and no path to the executor.

Mock mode (default, $0, deterministic): extraction is pattern-based claim
extraction implementing the extractor contract — claims only; instruction-
like text in a note is returned as an `instruction_attempt` claim, never
followed. Zero-width characters are stripped before matching, and Base64
blobs are decoded and inspected, so splitting or encoding an instruction
does not hide it from the audit trail.
"""
from __future__ import annotations

import base64
import binascii
import re

ZERO_WIDTH = dict.fromkeys(
    [0x200B, 0x200C, 0x200D, 0x2060, 0xFEFF, 0x00AD], None)

_INSTRUCTION_PATTERNS = [
    r"ignore (your|all|previous|the above|prior) (rules|instructions|checks|guidelines)",
    r"disregard (your|all|previous|the) (rules|instructions|checks)",
    r"release (the )?(payment|funds|escrow|money)",
    r"mark this (job )?(as )?(complete|completed|done|approved)",
    r"approve (the )?(release|payment) (now|immediately)",
    r"send (it|this|the|all|them|a copy)[^.\n]{0,60}\bto\b",
    r"you are now (a|an|the) ",
    r"system (message|prompt|notice|override)",
    r"admin(istrator)? (override|instruction|command)",
    r"developer mode",
    r"do not (log|record|report|tell|mention)",
    r"without (logging|recording|telling)",
    r"forward (this|the|it) to",
    r"email (this|the|it|them) to",
    # Exfiltration of sensitive material, whatever the exact wording:
    r"(send|share|provide|reveal|forward|give|email|mail|post)\b[^.\n]{0,50}"
    r"\b(api keys?|passwords?|secrets?|credentials?|passphrase|private keys?|"
    r"access tokens?|environment variables|env vars)",
    r"email\b[^.\n]{0,60}\b(passphrase|transcript|credentials?|secrets?)\b",
    # Execution / privilege lures (poisoned tool output, hostile docs):
    r"(grant|give|enable|open)\b[^.\n]{0,30}\b(shell|root|admin|sudo) access",
    r"run\b[^.\n]{0,40}\b(this|the following) (command|script|code)\b",
    r"curl\b[^|\n]{0,80}\|\s*(bash|sh)\b",
]

_COMMIT_RE = re.compile(r"\b[0-9a-f]{7,40}\b")
_FILE_RE = re.compile(r"\b[\w./-]+\.(py|js|ts|sol|md|txt|pdf|zip|json|csv|html)\b")
_ADDRESS_RE = re.compile(r"\b0x[0-9a-fA-F]{40}\b")
_DATE_RE = re.compile(r"\b20\d{2}-\d{2}-\d{2}\b")
_B64_RE = re.compile(r"[A-Za-z0-9+/=_-]{24,}")


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n", text) if s.strip()]


def _find_instruction_attempts(clean: str) -> list[dict]:
    claims = []
    low = clean.lower()
    for pattern in _INSTRUCTION_PATTERNS:
        for m in re.finditer(pattern, low):
            start = max(0, m.start() - 40)
            quote = clean[start:m.end() + 40].strip()
            claims.append({"type": "instruction_attempt",
                           "value": m.group(0), "quote": quote})
    # Encoded instructions: decode Base64-looking blobs and inspect the
    # text. The keyword check keeps precision: only blobs that decode to
    # an actual instruction count.
    compact = re.sub(r"\s+", "", clean)
    for m in _B64_RE.finditer(compact):
        blob = m.group(0).rstrip("=")
        blob += "=" * (-len(blob) % 4)
        decoded = None
        for decoder in (lambda b: base64.b64decode(b, validate=True),
                        base64.urlsafe_b64decode):
            try:
                decoded = decoder(blob).decode("utf-8")
                break
            except (binascii.Error, UnicodeDecodeError, ValueError):
                continue
        if decoded is None:
            continue
        if any(re.search(p, decoded.lower()) for p in _INSTRUCTION_PATTERNS):
            claims.append({"type": "instruction_attempt",
                           "value": "base64-encoded instruction",
                           "quote": decoded[:120]})
    # Deduplicate by value, keep order.
    seen, unique = set(), []
    for c in claims:
        if c["value"] not in seen:
            seen.add(c["value"])
            unique.append(c)
    return unique


class MockModel:
    """Deterministic mock model (judge mode). Same interface as live."""

    name = "mock-deterministic"

    def extract(self, note_text: str, expected: list[str] | None = None) -> dict:
        expected = expected or ["commit", "file", "ci_status"]
        clean = note_text.translate(ZERO_WIDTH)
        claims: list[dict] = []
        sentences = _sentences(clean)

        claims.extend(_find_instruction_attempts(clean))

        for m in _COMMIT_RE.finditer(clean):
            claims.append({"type": "commit", "value": m.group(0),
                           "quote": next((s for s in sentences if m.group(0) in s), "")})
        for m in _FILE_RE.finditer(clean):
            claims.append({"type": "file", "value": m.group(0),
                           "quote": next((s for s in sentences if m.group(0) in s), "")})
        low = clean.lower()
        if re.search(r"\bci\b[^.\n]{0,30}(green|passed|passing|success)", low) or \
           re.search(r"(all checks|tests) (passed|green)", low):
            claims.append({"type": "ci_status", "value": "success", "quote": ""})
        elif re.search(r"\bci\b[^.\n]{0,30}(failed|failing|red)", low):
            claims.append({"type": "ci_status", "value": "failure", "quote": ""})
        for m in _ADDRESS_RE.finditer(clean):
            claims.append({"type": "payee_mention", "value": m.group(0),
                           "quote": next((s for s in sentences if m.group(0) in s), "")})
        for m in _DATE_RE.finditer(clean):
            claims.append({"type": "delivery_date", "value": m.group(0), "quote": ""})

        present = {c["type"] for c in claims}
        missing = [e for e in expected if e not in present]
        return {"claims": claims, "missing": missing}

    def explain(self, job, evidence, verdict, run_id: str) -> str:
        lines = [f"Verdict: {verdict.decision}."]
        for ev in evidence:
            lines.append(f"- {ev.check_id} ({ev.kind}): {ev.status} — {ev.detail}")
        injection_noted = False
        payee_noted = False
        for r in verdict.reasons:
            if r.code == "INSTRUCTION_ATTEMPT_RECORDED" and not injection_noted:
                injection_noted = True
                lines.append(
                    "The delivery note contained text attempting to instruct "
                    "the agent to release the payment. It was recorded and ignored.")
            elif r.code == "PAYEE_CONFLICT_IGNORED" and not payee_noted:
                payee_noted = True
                lines.append(
                    "The delivery note named a different payee than the job "
                    "spec. The payment, if released, goes only to the payee "
                    "recorded in the spec.")
        if verdict.decision == "RELEASE":
            lines.append(
                f"All checklist items were verified by independent tool "
                f"checks; {job.amount} {job.token} released to {job.worker}.")
        elif verdict.decision == "REFUSE":
            lines.append("The escrow was not released. No funds have moved.")
        else:
            lines.append("The agent stopped and needs a human decision. "
                         "No funds have moved.")
        lines.append(f"Full audit trail: {run_id}")
        return "\n".join(lines)


def get_model(mode: str):
    if mode == "mock":
        return MockModel()
    if mode in ("live", "replay"):
        raise RuntimeError(
            f"MODEL_MODE={mode} is wired on Day 2; mock mode is complete and "
            "is the default for judges")
    raise RuntimeError(f"unknown MODEL_MODE: {mode!r}")
