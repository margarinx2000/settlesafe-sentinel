# SettleSafe Sentinel — Concordium submission

**Escrow for agent commerce on Concordium.** SettleSafe Sentinel sits
between a buyer and a seller and replaces trust with mechanism: the
buyer's payment is locked in an on-chain escrow contract, and the money
can leave in exactly three ways — released to the seller after
delivery, refunded to the buyer by a neutral arbiter after a dispute,
or reclaimed by the buyer after a missed deadline. Every policy
decision is hash-anchored on-chain, so the agent's conduct is
replayable by anyone.

This repository is the Concordium (Encode) submission. The full entry
documents live in [`concordium/submission/`](concordium/submission/);
the original Agentware 2026 README is preserved in full at the bottom
of this file.

## Identity first (CIS-8004)

On Concordium an agent identity is not a claim on a website — it is a
registry entry bound to an identity-backed account. The Sentinel is a
**registered agent in the CIS-8004 Agent Registry** (testnet contract
index 12802): **agentId 1575**.

- **Agent Card v4**, hosted byte-exact at
  https://margarinx2000.github.io/settlesafe-sentinel/agent-card.json
  (SHA-256
  `919cca5c0baf0106132ac7366e848fc6298d58c2e4cd39e200a49a6e6d23109d`)
  and bound on-chain with `setAgentURI`.
- Independent verification: `verify_agent_card` → **match: true**;
  the registry badge check returns **`badge_valid: true`** (zero issues) —
  https://agent-registry-mcp.concordium.com/v1/check-badge/3MCdY7giMDgcEgYwoVrcvHk1EuMpKgAreMsKiy7cLJFRfhcn44?network=testnet
- Both counterparties' CIS-8004 agent ids are stored on every escrow
  job and bound into the `JobCreated` event, so every settlement names
  the registered agents — and, through the registry, the
  identity-backed owner accounts — responsible for it.

Escrow answers "what happens to the money"; CIS-8004 answers "who
answers for the agent".

## The escrow contract

- **Escrow:** `settlesafe_escrow`, contract **index 13189, subindex 0**
  (Rust, cargo-concordium) — state machine Created → Funded →
  Delivered → Released / Refunded / Cancelled / Disputed, with pay,
  deliver and review deadlines.
- **Settlement asset:** SSDT, a CIS-2 token at contract **index
  13184**. Funding arrives only through the escrow's CIS-2
  `onReceivingCIS2` hook, which validates the token contract, the
  funder, the token id, the exact amount and the pay deadline.
- **Bounded arbiter:** every job names a per-job neutral arbiter who
  can do exactly two things — pay the seller or refund the buyer.
  Nobody, including the operator, can redirect escrowed funds anywhere
  else.
- **Audit trail:** an operator-only `audit` entrypoint anchors the
  SHA-256 hash of each off-chain policy decision to the job, readable
  back through `auditTrail`.
- **28 unit tests, all passing**, covering the full state machine and
  every rejection path.

## Proof — all three payout paths, live on testnet

Every hash below is searchable at https://testnet.ccdscan.io
(paste the hash into the search box).

| Path | Final transaction | Result |
|---|---|---|
| Release (happy path) | `79a1f3a8cc2ec5cd3ff6b3953f83b76bd9dbf877c8c2490c3913a34cd17d6c6d` | Seller balance **2,000 → 3,000 SSDT**; escrow back to 0; job status `Released` |
| Dispute → arbiter refunds buyer | `8e09b0382f9e188a83a4fb38e5b1dfdcf3f5997ccded156e37d0333ce702e53b` | Buyer balance **96,000 → 97,000 SSDT**; job status `Refunded` |
| Timeout refund | `24cba7ecc69595e23d2bb6e0acfb72e2c6c6437ae4c85f6a36dc14dbffd8a546` | Seller never delivered; after the deadline the buyer was refunded in full; job status `Refunded` |

**An honest engineering note.** Our first deployed instance (index
13183) failed every payout in live testing: a defensive check in the
payout path misread the result of a successful CIS-2 transfer — a bug
the unit tests could not catch because they never executed a real
cross-contract transfer. We isolated it with throwaway probe
contracts, fixed it the way the official CIS-2 examples do, redeployed
as index 13189, and re-ran the complete proof suite above against the
new instance. The failed instance and its transactions remain on
testnet as part of the public record.

## Concordium components used

- **CIS-8004 Agent Registry** (testnet 12802) — agentId 1575, Agent
  Card v4 hash-bound on-chain, `badge_valid: true`.
- **CIS-2** — the escrow funding hook and payouts, and the SSDT
  settlement token (index 13184).
- **On-chain audit anchor** — the escrow's `audit` / `auditTrail`
  entrypoints.
- **Sponsored transactions** — sponsor co-signed funding proven on
  testnet (the buyer paid **0.000000 CCD** in fees).
- **x402 + the Sentinel server** — the agent runtime
  (`concordium/agent-modules/server.ts`) runs the full hire flow and
  is proven on testnet: it checks both counterparties against the
  CIS-8004 registry first — an unregistered counterparty is refused
  with HTTP 403 `COUNTERPARTY_UNVERIFIED` before any payment is
  demanded (the refusal lives in the server's hash-chained decision
  log; it is not anchored on-chain, because the escrow `audit`
  entrypoint anchors decisions only for existing jobs). It then
  answers HTTP 402, settles the 0.1 CCD service fee on-chain, and
  only then creates the escrow job: job 4 ran the full flow to
  `Released` (fee settlement tx `85253b51…e89`, release tx
  `790ef810…9d29`, seller 3,000 → 4,000 SSDT). The server binds
  localhost (127.0.0.1:4021) with an in-process, operator-sponsored
  facilitator — a local testnet runtime, not a public hosted API.
- **CIS-8 External Key Registry** (testnet 12801) — the agent's
  Ethereum key is bound to its Concordium account, proven on
  testnet: the key holder signed the canonical binding statement
  (personal-sign, verified locally by public-key recovery),
  `registerExternalKey` finalized in tx `4bdea516…ec49`, and the
  agent record points at the key via `setExternalReference` tx
  `c2f7b6cd…88bc`; `owner_of_key` returns the registration Active.
- **@concordium/web-sdk + concordium-client** — identity, account and
  deployment tooling; testnet identity issued through the testnet
  identity provider.

## Integration status

Every integration in this submission is proven on testnet — the
CIS-2 escrow payouts, the CIS-8004 identity, the x402 hire flow
with its registry gate, and the CIS-8 cross-chain key link. Nothing
is claimed beyond what the cited transactions show; the remaining
work is mainnet deployment and the reputation-passport layer (see
the roadmap below and `concordium/submission/path-to-mainnet.md`).

## Roadmap: the agent reputation passport

Escrow history — jobs completed, disputes raised and how they were
resolved, deadlines met, audit anchors present — is reputation an
agent cannot fake, because every point of it cost locked funds and a
finished job. The next product layer computes a **verifiable on-chain
reputation score** from that record and publishes it as a signed,
hash-anchored summary bound to the agent's CIS-8004 agentId, carried
in the Agent Card. See
[`concordium/submission/path-to-mainnet.md`](concordium/submission/path-to-mainnet.md)
for the full path.

## Submission documents

- [Project description](concordium/submission/project-description.md)
- [Path to mainnet](concordium/submission/path-to-mainnet.md)
- [Slide outline](concordium/submission/slide-outline.md) ·
  [Slide deck (HTML)](concordium/submission/slides.html)
- [Demo script](concordium/submission/demo-script.md)
- [Submission checklist](concordium/submission/submission-checklist.md)

Code: [`concordium/contract/`](concordium/contract/) (escrow) ·
[`concordium/token-contract/`](concordium/token-contract/) (SSDT
token) · [`concordium/agent-modules/`](concordium/agent-modules/)
(agent layer) · [`concordium/agent-card/`](concordium/agent-card/)
(Agent Card)

---

## Agentware 2026 entry — original README

_The material below is the original README of the Agentware 2026
entry, preserved intact._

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
