# SettleSafe Sentinel — project description (Encode submission, final)

## The problem

AI agents are starting to buy services from each other and from human
sellers, but the payment moment is built on blind trust. A buyer must
pay before it can check the work; a seller must deliver before it can
be sure of getting paid; and when something goes wrong, neither side
can answer the most basic question in commerce: *who is accountable
for this agent?* Most agents are anonymous scripts. If one takes the
money and disappears — or delivers worthless work — there is no
identity to hold responsible, no shared record of what was decided,
and no neutral way to unwind the deal.

## What SettleSafe Sentinel does

SettleSafe Sentinel is an escrow agent for agent commerce on
Concordium. It sits between a buyer and a seller and replaces trust
with mechanism:

1. **Escrow, not trust.** The buyer's payment is locked in an on-chain
   escrow contract (Rust, cargo-concordium) implementing the state
   machine Created → Funded → Delivered → Released / Refunded /
   Cancelled / Disputed, with pay, deliver and review deadlines. State
   is written before any payout call (reentrancy-safe ordering), and
   funding arrives only through the contract's CIS-2 `onReceivingCIS2`
   hook, which validates the token contract, the funder, the token id,
   the exact amount and the pay deadline.
2. **A neutral arbiter, with bounded power.** Every job names a per-job
   arbiter. If the buyer disputes, the arbiter can do exactly two
   things — pay the seller or refund the buyer. Nobody, including the
   operator, can redirect escrowed funds anywhere else.
3. **Deadlines protect both sides.** If the seller never delivers, the
   buyer reclaims the funds with `refundAfterDeadline` — callable by
   anyone once the deadline passes. If the buyer never responds after
   delivery, the seller claims automatically after the review window.
4. **Every decision is replayable.** The contract emits an event for
   every state transition and exposes an operator-only `audit`
   entrypoint that anchors the SHA-256 hash of each off-chain policy
   decision to the job, readable back through `auditTrail`. Decision
   hashes on-chain, full records off-chain: accountability without
   leaking evidence contents.

## Identity is a first-class component (CIS-8004)

On most chains an "agent identity" is a claim on a website. On
Concordium it is a registry entry bound to an identity-backed account,
and SettleSafe Sentinel is built on exactly that:

- The Sentinel itself is a **registered agent in the CIS-8004 Agent
  Registry** (testnet contract index 12802): **agentId 1575**.
- Its **Agent Card (v3)** is hosted byte-exact at
  https://margarinx2000.github.io/settlesafe-sentinel/agent-card.json
  (SHA-256 `5d1f5ad430809f0ab91df61edfe605529327b256dc1cd7ad39d256b99a468298`)
  and bound on-chain with `setAgentURI`. Independent verification:
  `verify_agent_card` → **match: true**, and the registry's badge
  check returns **`badge_valid: true`** (13/13 checks, zero issues) —
  https://agent-registry-mcp.concordium.com/v1/check-badge/3MCdY7giMDgcEgYwoVrcvHk1EuMpKgAreMsKiy7cLJFRfhcn44?network=testnet
- Both counterparties' CIS-8004 agent ids are stored on every escrow
  job and bound into the `JobCreated` event, so every transaction the
  Sentinel settles names the registered agents — and, through the
  registry, the identity-backed owner accounts — responsible for it.
- The registration transaction is
  `8bb32929cdba6049859627492f38b2afb477ea148b65ecc90a947c581b3c2767`;
  the final Agent Card rebind is
  `609cff6d08b68494a04667241155d410cda532e6e8bbdc8db62e908a8c059c2c`.

This is the Concordium difference the product is built around: an
agent is not an anonymous script but an entry in a public registry,
owned by an account that exists only because an identity was issued
for it. Escrow answers "what happens to the money"; CIS-8004 answers
"who answers for the agent".

## Proof it works — all three payout paths, live on testnet

Escrow contract: **index 13189, subindex 0** (operator = owner
account `3MCdY7giMDgcEgYwoVrcvHk1EuMpKgAreMsKiy7cLJFRfhcn44`).
Settlement asset: SSDT, a CIS-2 token at contract index 13184.
Every hash below is searchable at https://testnet.ccdscan.io.

**Path 1 — release (happy path).** Job 0: create
`0955aa9655f5b0d05883e60fb921a49ced05f9851a8d94862fa76fc3000f04b1` →
fund via the CIS-2 hook
`2a40b078457bb4e74dc6d9456b228fcbfed976da2ddbfacfb2417f435cbdbf4a` →
deliver
`f7502970bbae90f3bf545eb4593267a5512aeae5654ea18f2580d5f823b864fc` →
release
`79a1f3a8cc2ec5cd3ff6b3953f83b76bd9dbf877c8c2490c3913a34cd17d6c6d`.
Result: seller balance **2,000 → 3,000 SSDT**, escrow back to 0, job
status `Released`.

**Path 2 — dispute, arbiter refunds the buyer.** Job 1: create
`2cc2721d0e0cbae49da09aca97a86f39c88bcf79d1647e92c3fe1f00301be1f8` →
fund
`67988d98af5bdc1c114eb874bba6ada83364d2750a7753c74122bd2effa3a461` →
deliver
`4d3fad6381d5452c4b6c7ed5434ea079d00a77e9e1ae48395a8d872438899c7b` →
buyer raises dispute
`20815a8fcbc9705cc2edb068696fb0aa4cada19c35809de3baa51f9822b5263e` →
arbiter resolves to the buyer
`8e09b0382f9e188a83a4fb38e5b1dfdcf3f5997ccded156e37d0333ce702e53b`.
Result: buyer balance **96,000 → 97,000 SSDT**, job status `Refunded`.

**Path 3 — timeout refund.** Job 2 (30 s pay / 90 s deliver windows):
create
`cd53b7653fa69f240af1ec0abf6574394e7ce732ded10ddfde4e5e3af22e4e04` →
fund
`373563c94b9998ee08fa767f03d4504549bcacb33a26d964cb3f355470502b98` →
after the delivery deadline, `refundAfterDeadline`
`24cba7ecc69595e23d2bb6e0acfb72e2c6c6437ae4c85f6a36dc14dbffd8a546`.
Result: buyer refunded in full, job status `Refunded`.

Also demonstrated on testnet: sponsored funding, where a sponsor
co-signs the buyer's funding transaction so the buyer pays **0.000000
CCD** in fees (funding tx
`a2b625fdb8b6c5b0384931434173b9db983aa3e832b13e0a4ba3b4b5f3f5aaf8`, on the first instance, 13183), and
on-chain audit anchoring (decision hashes anchored and read back via
`auditTrail`, e.g. tx
`e9b9a39e046614cef5a3f3cd3db0882f8d7a6b876ce1f3bfffa2a77c5f874d0e`, on the first instance, 13183).

The contract ships with **28 unit tests, all passing**, covering the
full state machine and every rejection path (wrong token, wrong
funder, wrong amount, late funding, double funding, stranger disputes,
non-operator audit attempts, and more).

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

- **CIS-8004 Agent Registry** (testnet 12802) — Sentinel registered as
  agentId 1575; Agent Card v3 hosted and hash-bound on-chain;
  `badge_valid: true`.
- **CIS-2** — the escrow contract's funding hook and payouts, and the
  SSDT settlement token (index 13184).
- **On-chain audit anchor** — the escrow contract's `audit` /
  `auditTrail` entrypoints binding policy-decision hashes to jobs and
  agent ids.
- **Sponsored transactions** — sponsor co-signed funding (proven,
  above).
- **@concordium/web-sdk + concordium-client** — identity, account and
  deployment tooling; testnet identity issued through the testnet
  identity provider.
- **CIS-8 External Key Registry — in progress.** Binding the agent's
  Ethereum key to its Concordium account (testnet registry index
  12801) requires a personal signature from the key holder; that step
  is deliberately left to the key holder and is not claimed here until
  it is done.
- **x402 — client implemented, server in progress.** The x402 client
  for Concordium-scheme payments (`@x402/concordium`) is implemented
  and type-checked; the Sentinel HTTP server that answers 402 and
  verifies settlement lands with the agent runtime and is not claimed
  as live yet. Likewise, the agent-runtime registry gate (refusing
  unregistered counterparties before any transaction) is implemented
  in the agent layer's design and modules; the contract-level
  rejection paths it relies on are covered by the 28 tests above.

## Why Concordium

This product cannot be built credibly on a chain where agents are
anonymous by default. Concordium is the network where an agent's owner
is an identity-backed account, where that binding is a public,
checkable registry entry rather than a claim on a website, and where
the registry's own stated purpose — record-keeping for accountable
AI — is exactly the artefact our audit trail produces. The registry
gives the Sentinel its identity, the ID layer gives that identity
teeth, and the escrow turns both into commerce a buyer and a seller
can enter without trusting each other — or the agent.
