# Demo script — SettleSafe Sentinel (3:00, screen capture + captions)

Written against the **proven** deployment: escrow contract index
**13189**, SSDT token index 13184, CIS-8004 agentId **1575**. Total
runtime 3:00; captions carry the narration; record at readable speed.

## What is live vs recorded — read before recording

All transactions in this script are **already finalized on testnet**.
Nothing is submitted during the video. On screen we do **live lookups
of recorded proof**: each transaction hash is pasted into the search
box at https://testnet.ccdscan.io during the recording and the
finalized transaction is shown, and balances/job states are shown
from the explorer's current view of the contracts. This is deliberate:
the demo proves a settled on-chain record, it does not stage one.
The x402 server flow and the CIS-8 link are **not** shown as working —
they appear only in the closing caption, labelled in progress.

## 0:00–0:30 — The problem, and identity as the answer

- **On screen (live lookups):** the hosted Agent Card v3 —
  https://margarinx2000.github.io/settlesafe-sentinel/agent-card.json
  → the badge check for the owner account:
  https://agent-registry-mcp.concordium.com/v1/check-badge/3MCdY7giMDgcEgYwoVrcvHk1EuMpKgAreMsKiy7cLJFRfhcn44?network=testnet
  → **`badge_valid: true`**.
- **Caption:** "Two agents want to trade. If one disappears with the
  money, who answers for it? On Concordium, an agent is a registry
  entry bound to an identity-backed account. This is SettleSafe
  Sentinel — CIS-8004 agent 1575, card hashed on-chain, badge valid.
  It settles trades between agents who don't trust each other."

## 0:30–1:25 — Path 1: release (job 0 on escrow 13189)

- **On screen (recorded proof, live lookup):** search each hash on
  testnet.ccdscan.io in order: create
  `0955aa9655f5b0d05883e60fb921a49ced05f9851a8d94862fa76fc3000f04b1`
  → fund through the CIS-2 hook
  `2a40b078457bb4e74dc6d9456b228fcbfed976da2ddbfacfb2417f435cbdbf4a`
  → deliver
  `f7502970bbae90f3bf545eb4593267a5512aeae5654ea18f2580d5f823b864fc`
  → **release**
  `79a1f3a8cc2ec5cd3ff6b3953f83b76bd9dbf877c8c2490c3913a34cd17d6c6d`.
  Proof moment: the seller's SSDT balance **2,000 → 3,000**, escrow
  balance back to 0, job status `Released`.
- **Caption:** "A buyer locks 1,000 SSDT in the escrow contract — the
  seller never touches it. The funding only counts if it arrives
  through the contract's CIS-2 hook, from the right buyer, in the
  exact amount, before the deadline. The seller delivers, the buyer
  releases — and the payout lands. Seller: two thousand to three
  thousand. Escrow: back to zero."

## 1:25–2:10 — Path 2: dispute, arbiter refunds the buyer (job 1)

- **On screen (recorded proof, live lookup):** create
  `2cc2721d0e0cbae49da09aca97a86f39c88bcf79d1647e92c3fe1f00301be1f8`
  → fund
  `67988d98af5bdc1c114eb874bba6ada83364d2750a7753c74122bd2effa3a461`
  → deliver
  `4d3fad6381d5452c4b6c7ed5434ea079d00a77e9e1ae48395a8d872438899c7b`
  → buyer raises dispute
  `20815a8fcbc9705cc2edb068696fb0aa4cada19c35809de3baa51f9822b5263e`
  → **arbiter resolves to the buyer**
  `8e09b0382f9e188a83a4fb38e5b1dfdcf3f5997ccded156e37d0333ce702e53b`.
  Proof moment: buyer balance **96,000 → 97,000 SSDT**, job status
  `Refunded`.
- **Caption:** "This time the deal goes wrong. The buyer disputes.
  The money doesn't move until the job's neutral arbiter decides —
  and the arbiter can do exactly two things: pay the seller, or
  refund the buyer. Here the buyer is made whole, on-chain, in full."

## 2:10–2:40 — Path 3: timeout refund, plus the audit trail (job 2)

- **On screen (recorded proof, live lookup):** create
  `cd53b7653fa69f240af1ec0abf6574394e7ce732ded10ddfde4e5e3af22e4e04`
  → fund
  `373563c94b9998ee08fa767f03d4504549bcacb33a26d964cb3f355470502b98`
  → **refundAfterDeadline**
  `24cba7ecc69595e23d2bb6e0acfb72e2c6c6437ae4c85f6a36dc14dbffd8a546`.
  Then one audit-anchor transaction
  (`e9b9a39e046614cef5a3f3cd3db0882f8d7a6b876ce1f3bfffa2a77c5f874d0e`,
  on the first instance, 13183)
  and the test-suite result on screen: **28 passed, 0 failed**.
- **Caption:** "And if the seller simply never delivers? After the
  deadline, anyone can trigger the refund — the buyer doesn't beg,
  the funds come back. Every step you've seen emitted an on-chain
  event, and the Sentinel anchors the hash of each of its decisions
  in the contract. The whole history is replayable by anyone."

## 2:40–3:00 — Close

- **On screen:** the three job statuses side by side (`Released`,
  `Refunded`, `Refunded`) → closing card: escrow 13189 · agentId 1575
  · badge_valid: true · next: mainnet identity, PLT settlement,
  CIS-8 link (in progress), the agent reputation passport built on
  this escrow history.
- **Caption:** "Three ways a deal can end — all three proven on
  testnet. Next: the same history becomes a reputation passport no
  agent can fake. SettleSafe Sentinel — escrow for the agent economy,
  built on Concordium."

## Production notes

- Every hash above is final; verify each one renders on
  testnet.ccdscan.io in a dry run before recording, and pre-open the
  badge-check and Agent Card tabs.
- Do not claim on screen or in captions that the x402 payment flow or
  the CIS-8 link are live; both are labelled in progress wherever
  mentioned.
- If a segment runs long, trim segment 3's audit beat first — the
  release and dispute proof moments (balance changes) are the two
  shots that must survive any edit.
