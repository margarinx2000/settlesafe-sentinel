# Submission checklist — SettleSafe Sentinel, Encode / Concordium Trusted Agents

Status as of the final polish (30 Nov 2026), against BUILD-LOG §6–§11.
Hard deadline: submit before 6 Dec 2026 (final deadline 9 Dec 23:59
UTC = 10 Dec 06:59 WIB).

| Encode field | Status | Notes / source |
|---|---|---|
| Project description | ✅ Ready | `project-description.md` (final). Leads with the trust problem, CIS-8004 identity (agentId 1575, `badge_valid: true`), and the three proven payout paths on escrow 13189 with full tx hashes. Paste into the Encode form. |
| Public repo | ✅ Ready | https://github.com/margarinx2000/settlesafe-sentinel — `concordium-build` is fully merged into `main`; `main` carries the contract incl. payout fix, the agent runtime + x402 server, Agent Card v4 (Pages-hosted, hash-bound on-chain), the slide deck, and these submission docs. |
| Demo video ≤ 3 min | ✅ Recorded | `demo-video.mp4` (2:48) sits in this folder, built from `demo-script.md` and the proven 13189 transactions. **Remaining:** upload + paste the link into Encode. Note: the video's closing card labels x402 "in progress" — it was rendered before the §8 server proof landed; decide whether to re-render that one card before upload. |
| CCDExplorer / testnet explorer link | ✅ Ready | Explorer base https://testnet.ccdscan.io — escrow contract index **13189**, token 13184, CIS-8004 registry 12802; all tx hashes in the description are searchable there. Badge proof: https://agent-registry-mcp.concordium.com/v1/check-badge/3MCdY7giMDgcEgYwoVrcvHk1EuMpKgAreMsKiy7cLJFRfhcn44?network=testnet (`badge_valid: true`). Agent Card: https://margarinx2000.github.io/settlesafe-sentinel/agent-card.json |
| Concordium components list | ✅ Ready | In `project-description.md`: CIS-8004 ✓, CIS-2 ✓, on-chain audit anchor ✓, sponsored transactions ✓, x402 server ✓ and the registry gate ✓ — the last two **proven on testnet** (job 4 + the 403 refusal, BUILD-LOG §8). CIS-8 ✓ — **proven on testnet** too: registered tx `4bdea516…ec49`, attached to agent 1575 tx `c2f7b6cd…88bc` (BUILD-LOG §11). Every component is now proven; nothing is marked in progress. |
| Path to mainnet | ✅ Ready | `path-to-mainnet.md` (final): identity/accountability thread, mainnet deployment steps, PLT settlement, and the agent reputation passport as the next layer. |
| Slides | ✅ Deck built | `slides.html` (6 slides from `slide-outline.md`, rendering verified), on `main` and mirrored in this folder; updated for Agent Card v4 and the job-4 server proof. |

## What remains before the submit button

1. **Upload the demo video** (`demo-video.mp4`, recorded) and paste
   its link into Encode; dry-run every hash on testnet.ccdscan.io
   first. Decide on the closing card's stale "x402 in progress"
   label (see the video row above) before uploading.
2. ~~**Build the slide deck** from `slide-outline.md`.~~ Done — `slides.html` built and verified.
3. ~~**CIS-8 signature step**~~ — done (BUILD-LOG §11): the key
   holder signed the prepared payload, the signature verified
   locally by public-key recovery, `registerExternalKey` finalized
   in tx `4bdea516…ec49` and `setExternalReference` in tx
   `c2f7b6cd…88bc`; `owner_of_key` returns the registration Active.
   All integrations are now proven, and the description, slides and
   README were updated in one pass. (The Agent Card carries no
   CIS-8 status claim — its only "CIS-8" strings are substrings of
   "CIS-8004" — so it needed no change.)
4. ~~**Repo branch decision**~~ — done: `concordium-build` fully
   merged into `main`, including the server code, the deck and
   Agent Card v4.
5. **Final submit clicks** on Encode (Mantri's account), pasting from
   these documents; target 3–4 Dec, hard stop before 6 Dec.

## Proven facts the submission rests on (BUILD-LOG §7–§11)

- Escrow 13189: release tx `79a1f3a8…d6c6d` (seller 2,000 → 3,000
  SSDT), dispute resolved by arbiter refunding the buyer (tx
  `8e09b038…53b`), timeout refund (tx `24cba7ec…a546`).
- Full hire flow through the Sentinel server (BUILD-LOG §8): x402
  fee settlement tx `85253b51…e89` (buyer paid 0.1 CCD), job 4
  created `376c7fc9…20f`, funded `3e3c46d7…19a`, released
  `790ef810…9d29` — seller 3,000 → 4,000 SSDT. Registry-gate
  refusal: HTTP 403 `COUNTERPARTY_UNVERIFIED` for agent id 999999,
  refusal hash `bdbee464…3b78` in the hash-chained server log —
  deliberately *not* on-chain (the escrow `audit` entrypoint rejects
  unknown job ids, and a refused hire creates none). The server
  binds localhost:4021 with an in-process, operator-sponsored
  facilitator — described exactly that way everywhere.
- CIS-8004 agentId 1575; Agent Card **v4** (SHA-256
  `919cca5c…09d`) hash-bound on-chain via setAgentURI tx
  `19b72e44…b8e3`; `verify_agent_card` match: true;
  `badge_valid: true` (zero issues).
- Contract tests 28/28. The 13183 payout bug and its fix are
  documented in BUILD-LOG §6.5/§7.1 and mentioned honestly, briefly,
  in the description.
- CIS-8 cross-chain link (BUILD-LOG §11): the key holder's Ethereum
  key (`0xdd022501…BFf0b`) is registered in the CIS-8 registry —
  `registerExternalKey` tx `4bdea516…ec49`, registration Active
  under the owner account — and attached to agent 1575 via
  `setExternalReference` tx `c2f7b6cd…88bc`; `agent_of` shows the
  external reference and `agent_by_external_reference` resolves
  back to token 1575. Every integration is now proven on testnet.
