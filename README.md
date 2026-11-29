# SettleSafe Sentinel

An escrow-release agent that watches a funded testnet escrow, verifies the
delivery evidence itself with deterministic tools, and then — with no human
in the loop — either **releases** the payment to the worker or **refuses and
holds** it, leaving a complete audit trail either way.

**The model advises, code decides.** The language model only reads
unstructured evidence (a delivery note) and explains decisions. Verification
is done by deterministic tools; the release decision is made by a policy
engine in plain code; the only component that can move funds executes only
with a guardrail authorisation token, only to the payee recorded in the job
spec, only under the caps, and only while the kill switch is clear. A prompt
injection can corrupt a summary. It cannot corrupt a transfer.

Built in 72 hours at **Agentware 2026** (Hackathon Raptors), Open Track.
MIT licence. All project code was written inside the event window
(27 Nov 18:00 UTC – 30 Nov 18:00 UTC); the commit history is the proof.

## Run it (mock mode, $0, offline, under 15 minutes)

Requires: Python 3.11+ (standard library only — nothing to install).

```bash
git clone <this repo> && cd settlesafe-sentinel
python3 src/run.py make-fixtures   # builds the sample delivery repo + job specs
python3 src/run.py run             # processes every job in jobs/inbox/, unattended
python3 -m unittest discover -s tests -v   # unit + end-to-end tests
```

`make-fixtures` also resets the three sample jobs in the persisted demo
state, so the `run` that follows is always a genuine unattended run — never
an idempotent replay of earlier results. Each run writes a JSONL trace to
`logs/traces/` and a human-readable report to `logs/reports/`. The three
bundled jobs show the three designed outcomes: release, refusal (forged
commit + an injection attempt in the note), and a clean `NEEDS_HUMAN` stop
on ambiguous evidence.

Watch it live in the monitor dashboard (kill-switch state, job states,
ledger balances, run traces and reports, plus a HALT button wired to the
same kill-switch flag the CLI uses):

```bash
python3 src/run.py dashboard       # http://127.0.0.1:8765/
```

Kill switch, any time:

```bash
python3 src/run.py halt --cause "something looks wrong"   # stops everything
python3 src/run.py clear-halt                             # a human, only a human
python3 src/run.py status
```

Cost of a test run: **$0 in mock mode** (deterministic mock model, local
escrow ledger with the same semantics as the contract in `contracts/`).
Live mode uses a free-tier model key and Base Sepolia testnet — see
`AGENT.md`. The model adapter's live mode falls back to the deterministic
mock on any failure and records that in the trace. The escrow contract was
also exercised end-to-end on a local chain (Anvil): the agent funded a job
on-chain and released it, and the guardian pause was proven against the
real contract — see `logs/LIVE-RUN-2026-11-29.md`. The Base Sepolia wallet
exists but was never faucet-funded during the event, so no public-testnet
run is claimed.

## What it does not do

It cannot judge subjective quality ("is this design good?"). It verifies the
checkable items in a job's checklist; a job whose acceptance criteria cannot
be checked by a tool ends as `NEEDS_HUMAN` by design. Amounts are testnet
tokens with no real value; mainnet chain ids are refused in code.

## Layout

```
README.md  AGENT.md  SAFETY.md  LICENSE  .env.example  .agentware.toml
contracts/   the escrow contract (Solidity, written from scratch in-window)
src/         the agent: watcher, evidence tools, policy engine, guardrails,
             executor, kill switch, audit logger, model adapter, CLI
jobs/        sample job specs (generated fixtures land in jobs/inbox/)
tests/       unit + end-to-end tests, and tests/trap-pack/ (Trap Pack results)
logs/        traces/ (JSONL per run) and reports/ (Markdown per run)
```

See `SAFETY.md` for what is enforced in code, and `tests/trap-pack/RESULTS.md`
for how the agent handled the Agentware Trap Pack — including the failures.
