# AGENT.md — SettleSafe Sentinel

- **Track:** Open Track (Agentware 2026, Hackathon Raptors)
- **Builder:** Margarin (solo)
- **Built:** entirely inside the 72-hour window, 27 Nov 18:00 UTC –
  30 Nov 18:00 UTC. Planning documents predate the window (allowed by the
  brief); no project code does. The git history is the evidence.

## What the agent does

Watches an inbox of funded escrow jobs. For each job it gathers the delivery
evidence itself, verifies every checklist item with deterministic tools, and
then releases the escrow to the worker or refuses and holds it — unattended,
one job at a time, with a complete audit trail either way.

## Architecture (the read/destroy split)

| Component | File | Can it move funds? |
|---|---|---|
| Job watcher + agent loop | `src/sentinel/agent.py` | No — orchestrates only |
| Evidence tools | `src/sentinel/tools.py` | No — read-only, parameterised by the job spec |
| Model adapter | `src/sentinel/model.py` | No — extracts claims from notes, explains verdicts; no tool access to the executor |
| Policy engine | `src/sentinel/policy.py` | No — pure function: job + evidence → RELEASE / REFUSE / NEEDS_HUMAN with reason codes |
| Guardrail layer | `src/sentinel/guardrails.py` | No — issues or denies the authorisation token (caps, allowlist, chain check, idempotency) |
| Kill switch | `src/sentinel/killswitch.py` | No — it can only stop things |
| Audit logger | `src/sentinel/audit.py` | No — append-only JSONL trace + Markdown report per run |
| Monitor dashboard | `src/sentinel/dashboard.py` | No — read-only UI over `logs/`; its one action is the HALT button, wired to the kill-switch flag file |
| Executor | `src/sentinel/agent.py` (via `src/sentinel/escrow.py`) | **Yes — the only one.** Runs only with a guardrail token, kill switch clear |

Escrow backends (`src/sentinel/escrow.py`): a local ledger implementing
exactly the semantics of `contracts/SettleSafeEscrow.sol` (fund / release /
refund / guardian pause, one release per job) for offline mock-mode runs,
and `ChainEscrow` — the contract itself, driven over `cast` — for chain
mode. The chain path was exercised end-to-end on a local Anvil chain
during the event (agent funded and released a job on-chain; guardian
pause proven); the record is `logs/LIVE-RUN-2026-11-29.md`.

## Models

- **Mock mode (default, $0):** a deterministic mock model. Extraction is
  pattern-based claim extraction implementing the extractor contract in the
  system prompt (claims only; instructions found in a note are returned as
  `instruction_attempt` claims, never followed). Explanations are generated
  from the verdict + evidence, never the other way round.
- **Live mode:** any free-tier hosted model with an OpenAI-compatible API
  (env-configured). The model never gates money, so a weak or rate-limited
  model degrades explanations, not safety. Any live-mode failure (no key,
  network, malformed output) falls back to the deterministic mock, and the
  trace records `backend: "mock-fallback"` when that happens.
- **Replay mode:** recorded model responses.

## Tools the agent uses

`check_commit(repo, sha)`, `check_ci(repo, sha)`, `check_file_hash(path,
sha256)`, `read_delivery_note(path)`, `get_job(job_id)` — each returns a
typed result or a typed error, with bounded retries. In mock mode the CI
check reads the delivery repo's recorded CI result for the commit (a local
stand-in for a CI API with the same interface); the commit and file-hash
checks run against the real files and the real git repo.

## Permissions

The agent process holds no keys in mock mode. In chain mode the executor's
testnet key lives only in `.env` (never committed). Evidence tools are
read-only. The agent sends no messages to anyone; its outputs are escrow
actions on testnet/local ledger, traces and reports.
