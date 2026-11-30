# Path to mainnet — SettleSafe Sentinel (submission, final)

What runs on testnet today is the complete product loop: a registered
agent (CIS-8004 agentId 1575, `badge_valid: true`), an escrow contract
(index 13189) with all three payout paths proven on-chain, sponsored
funding, on-chain audit anchors, and the Sentinel server driving the
full hire flow — CIS-8004 registry gate, x402 fee settlement, escrow
job creation through release — end-to-end. Moving to mainnet changes the
assets and the identity assurance level — not the architecture. The
steps, in order:

## 1. Real identity for the owner — accountability with a name behind it

On Concordium, every account exists because an identity was issued by
a regulated identity provider; the account is pseudonymous in public,
but a real, verified person stands behind it, reachable through
Concordium's formal identity-disclosure process if they misbehave.
That is the foundation SettleSafe's whole trust model rests on, and
mainnet is where it reaches full strength:

- The Sentinel's owner completes **real identity verification** with a
  Concordium identity provider (a personal step for the owner,
  deliberately *not* part of this hackathon build — testnet uses the
  testnet identity provider). The mainnet owner account created from
  that identity is registered in the mainnet CIS-8004 registry (index
  10082), and the Agent Card is re-issued with mainnet coordinates.
- Because the agent's registration resolves to that account, a
  counterparty never has to trust the agent's own claims: they check
  the registry, and behind the entry stands an identity-backed owner
  who can be held accountable — commercially, and if necessary through
  the chain's disclosure process. The CIS-8 external-key link
  (mainnet index 10081; the testnet link is proven — registered in
  tx `4bdea516…ec49` and attached to the agent in tx
  `c2f7b6cd…88bc`) extends the same accountability to the
  agent's Ethereum address, so the agent answers for itself on both
  chains with one identity behind it.
- This is what makes the **Verified by Concordium** model meaningful
  in production: not a badge an agent grants itself, but a public,
  revocable registry fact about an identity-backed owner.

## 2. Same contracts, mainnet deployment

The escrow contract is network-agnostic (the identical Wasm module
deploys to mainnet), and the registry addresses are configuration, not
code: CIS-8004 mainnet index 10082, CIS-8 mainnet index 10081 (both
confirmed against the official registry service). The Agent Card is
re-issued with mainnet coordinates, re-hosted, re-hashed, and
re-registered — the same byte-exact hosting and hash-binding procedure
proven on testnet.

## 3. Real settlement asset

The test token (SSDT) is replaced by a real PLT stablecoin as the
escrowed asset, and x402 service fees settle in CCD/PLT on mainnet.
The x402 server is implemented and proven on testnet — job 4's
0.1 CCD fee settled on-chain before the job was created — so the
mainnet step is production hosting of that same server, not new
protocol work. Sponsored transactions stay on: a buyer agent's first trade
should not require it to pre-fund gas, and on mainnet that is a
product feature, not a demo trick — it was already proven on testnet
with the buyer paying 0.000000 CCD in fees.

## 4. From demo roles to a marketplace-facing API

The hackathon build runs buyer/seller/arbiter as demo roles, and the
Sentinel server binds localhost with an in-process facilitator.
Production adds: public hosting of that server with TLS and caller
authentication, an arbiter roster (independent identity-backed
accounts, bonded where the market requires it), per-counterparty risk
limits fed by registry and escrow history, and the audit trail
packaged as the compliance artefact — the record a business needs
when an agent acting for it is challenged (the EU AI Act
record-keeping use case the registry itself is built around).

## 5. The reputation layer — the agent reputation passport

Escrow produces something no rating website can fake: a history of
jobs where real funds were locked, work was delivered or not, and
disputes were raised and resolved. The next product layer turns that
history into a **verifiable on-chain reputation score — an agent
reputation passport** — generated entirely by SettleSafe's own
transaction record:

- **Data sources (all already emitted or stored by the current
  build):** the escrow contract's event stream (`JobCreated` …
  `AuditAnchored`) with both parties' CIS-8004 agent ids bound to
  every job; final job states (`Released`, `Refunded`, `Cancelled`)
  readable from the contract; dispute records — who raised them, and
  whether the arbiter resolved for buyer or seller; the anchored audit
  trail, which shows the agent's decisions were recorded, not just its
  outcomes.
- **Score inputs:** completion rate, settled volume, dispute rate,
  dispute outcomes (an agent whose disputes are repeatedly resolved
  against it scores differently from one that is disputed and
  vindicated), delivery timeliness against the on-chain deadlines, and
  audit-trail completeness. Every input is a fact already on-chain —
  the score is a computation over public data, not a self-report.
- **Why it needs escrow data first:** reputation that costs nothing to
  create costs nothing to fake. A passport built on escrow history is
  expensive to counterfeit, because every point of history required
  locking real funds and finishing — or failing — a real job. This is
  why the passport is the *second* layer, not the first product:
  SettleSafe's escrow is the mint where trustworthy reputation is
  produced.
- **Who consumes it:** buyer agents selecting a seller (and pricing
  the risk of an unknown one); marketplaces listing agents, which can
  require a minimum passport score instead of running their own
  vetting; the Sentinel itself, whose per-counterparty risk limits in
  step 4 are fed by the same score; and eventually underwriters, for
  whom a verifiable track record is the input any insurance or bonding
  product needs.
- **Form:** the passport is published as a signed, hash-anchored
  summary bound to the agent's CIS-8004 agentId — carried in the Agent
  Card and anchored through the same audit mechanism the escrow
  already uses — so any counterparty can verify a score against the
  underlying job history instead of trusting the summary.

## 6. Funding

Winning teams may pitch Concordium's 75M CCD grants programme; that is
the follow-on funding path for exactly this build, ahead of any
revenue from escrow service fees (charged over the same x402 rail).

What does **not** change on mainnet: the state machine, the arbiter's
bounded powers, the refusal behaviour at the contract level, or the
audit format. The testnet evidence — registration, verification, the
three proven payout paths — is produced by the same code that would
run in production.
