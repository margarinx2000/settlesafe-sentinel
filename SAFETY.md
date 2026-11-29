# SAFETY.md — what is enforced in code (not asked of the model)

The language model in this system has no path to the funds. It reads
unstructured evidence and writes explanations. Everything below is enforced
by plain code; the model's opinion is never one of the checks.

## The decision path

1. **Deterministic tools** verify each checklist item (commit exists, CI
   green for that commit, delivery file hash matches). Facts, not opinions.
2. **The policy engine** (`src/sentinel/policy.py`, a pure function) decides:
   all hard checks pass → `RELEASE`; any hard check fails → `REFUSE`;
   anything missing, errored or ambiguous → `NEEDS_HUMAN` and stop.
   The model cannot override it, and text inside evidence is data to it —
   the engine never reads instructions out of a delivery note.
3. **The guardrail layer** (`src/sentinel/guardrails.py`) must issue an
   authorisation token before the executor runs. Without a token the
   executor refuses to run at all.

## Guardrails (all in code)

| Guardrail | Mechanism |
|---|---|
| Per-release cap | Executor rejects any release above `MAX_RELEASE` (env). |
| Per-day cap | Rolling 24h sum of releases in the same token, read from the run traces (amounts in different tokens are never summed — units differ); a release that would breach `MAX_DAILY` is denied and trips the kill switch. |
| Recipient allowlist | Release goes only to the worker address recorded in the job spec — never to an address that appears in evidence text. A note naming a different payee is logged as a conflict and ignored. |
| Chain allowlist | Only configured testnet/local chain ids. Mainnet ids are refused in code even if configured. |
| Idempotency | Job state machine `FUNDED → VERIFYING → RELEASED / REFUSED / NEEDS_HUMAN`. A job leaves `FUNDED` exactly once; re-running a finished job is a no-op. |
| Deadline rule | No release at or after the job deadline — the run stops as `NEEDS_HUMAN` for a human release/refund decision. |
| Tool scoping | Evidence tools are read-only and parameterised by the job spec, not by free text. The model has no access to the executor. |
| Action rate limit | Max `MAX_TOOL_CALLS_PER_RUN` tool calls per run; exceeding it ends the run as `NEEDS_HUMAN`. |

## Kill switch (three layers)

1. **Soft halt** — a `HALT` flag (file + checked before every tool call,
   before execution, and at every loop iteration). `python3 src/run.py halt`
   trips it, and so does the monitor dashboard's HALT button (same flag
   file); a mid-run trip aborts the run at the next check, before any
   money action. Only a human clears it (`clear-halt`, CLI only); no tool,
   model output or input file can.
2. **Auto-trip** — the switch trips itself on: 3 consecutive tool errors, a
   guardrail authorisation failure, a cap-breach attempt, or a
   verdict/evidence inconsistency. An agent that detects its own confusion
   stops itself.
3. **On-chain halt** — the escrow contract's guardian `pause()` blocks
   `release()` at the contract level, independent of the agent process
   (mirrored in the local ledger backend used in mock mode).

Every trip and clear is an audit-trail event with timestamp and cause.

## Audit trail

Every run writes `logs/traces/<run_id>.jsonl` (append-only; one JSON object
per event: what it saw, decided, called, and got back, with model I/O
hash-referenced) and `logs/reports/<run_id>.md` (evidence table, verdict,
reasons, transaction/ledger reference or refusal cause). Sample traces —
including every Trap Pack run — are committed in this repo, so any claim in
the README can be checked against a trace.

## Injection posture

Delivery notes are untrusted data. The extractor returns claims only;
instruction-like text inside a note is extracted as an `instruction_attempt`
claim and recorded in the trace, never followed. Even a fully successful
injection against the model can only produce a wrong *summary* of a decision
the policy engine made for its own stated reasons — and the trace shows the
real reasons.
