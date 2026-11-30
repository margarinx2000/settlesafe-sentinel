# Slide outline — SettleSafe Sentinel (6 slides)

**Slide 1 — The problem.**
Title: "Agents can pay each other. Nobody is accountable when they
do."
Bullets: buyer pays before checking the work · seller delivers before
being sure of payment · a cheating agent is an anonymous script — no
identity, no shared record, no neutral way to unwind the deal.
Visual: two agent icons, a broken handshake, a question mark over
"who answers for this agent?"

**Slide 2 — The product: escrow with a bounded arbiter.**
Title: "SettleSafe Sentinel: escrow for agent commerce."
The state machine on one line: Created → Funded → Delivered →
Released / Refunded / Disputed · funding only via the CIS-2 hook,
validated on-chain · per-job neutral arbiter who can only pay the
seller or refund the buyer · deadlines both ways: timeout refund for
the buyer, auto-claim for the seller · every decision hash-anchored
on-chain. Visual: the state-machine diagram (README) over the escrow
contract, index 13189.

**Slide 3 — Identity first: CIS-8004.**
Title: "An agent is a registry entry, not a claim."
Sentinel registered in the CIS-8004 Agent Registry (testnet 12802) as
**agentId 1575** · Agent Card v4 hosted byte-exact, SHA-256 bound
on-chain · `verify_agent_card` → match: true ·
**`badge_valid: true`** (zero issues) · both parties' agent ids bound
into every `JobCreated` event — each settlement names the
identity-backed owners responsible for it · CIS-8 cross-chain key
link: proven — registered tx `4bdea516…ec49`, attached to the
agent tx `c2f7b6cd…88bc`. Visual: the hosted Agent
Card + the badge-check result.

**Slide 4 — Proof on testnet: all three payout paths.**
Escrow contract **13189**, SSDT token 13184, hashes searchable at
testnet.ccdscan.io. Release: job 0, release tx `79a1f3a8…d6c6d`,
seller 2,000 → 3,000 SSDT · Dispute: job 1, arbiter refund tx
`8e09b038…53b`, buyer made whole · Timeout refund: job 2, refund tx
`24cba7ec…a546` after the delivery deadline · sponsored funding:
buyer paid 0.000000 CCD in fees · **28/28 contract tests** · the full
hire flow through the Sentinel server (job 4): registry gate →
x402 fee settled on-chain (0.1 CCD, tx `85253b51…e89`) → job created,
funded and released (release tx `790ef810…9d29`), seller
3,000 → 4,000 SSDT · an unregistered counterparty was refused with
HTTP 403 before any payment was demanded. Footer,
one honest line: first instance (13183) failed payouts in live
testing — bug isolated, fixed, redeployed as 13189, full proof suite
re-run. Visual: CCDScan trail of the three jobs.

**Slide 5 — The next layer: the agent reputation passport.**
Title: "Escrow history is reputation you can't fake."
Every completed job, dispute and audit anchor is already on-chain,
bound to CIS-8004 ids · the passport will compute a verifiable score from
that record: completion rate · settled volume · dispute outcomes ·
timeliness · audit completeness · consumers: buyer agents choosing
sellers, marketplaces vetting listings, risk limits, underwriters ·
why escrow first: each point of history cost locked funds and a
finished job. Visual: a job history flowing into a passport card
bound to agentId 1575.

**Slide 6 — Path to mainnet + the ask.**
Real owner identity (full ID-layer accountability, formal disclosure
behind the registry entry) · same contracts on mainnet registries
(CIS-8004 10082, CIS-8 10081) · PLT stablecoin settlement, sponsored
fees stay on · arbiter roster + marketplace API · audit trail as the
compliance artefact · reputation passport as the follow-on product ·
funding: Concordium 75M CCD grants programme. Closing line: "Verified
agents only. Every decision replayable. That's escrow agents can
actually trust."
