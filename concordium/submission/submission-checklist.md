# Submission checklist — SettleSafe Sentinel, Encode / Concordium Trusted Agents

Status as of the final polish (30 Nov 2026), against BUILD-LOG §6–§7.
Hard deadline: submit before 6 Dec 2026 (final deadline 9 Dec 23:59
UTC = 10 Dec 06:59 WIB).

| Encode field | Status | Notes / source |
|---|---|---|
| Project description | ✅ Ready | `project-description.md` (final). Leads with the trust problem, CIS-8004 identity (agentId 1575, `badge_valid: true`), and the three proven payout paths on escrow 13189 with full tx hashes. Paste into the Encode form. |
| Public repo | ✅ Ready | https://github.com/margarinx2000/settlesafe-sentinel — `concordium-build` was merged into `main` (merge commit `b6c29a5`); `main` now carries the contract incl. payout fix, Agent Card v3 (Pages-hosted), and these submission docs. Only the slide-deck commit (`5e548c5`) still sits on `concordium-build` alone — see item 4 below. |
| Demo video ≤ 3 min | ❌ Not recorded | Script is final (`demo-script.md`, 3:00, built only from proven 13189 transactions, with live-vs-recorded guidance). **Remaining:** record + upload. |
| CCDExplorer / testnet explorer link | ✅ Ready | Explorer base https://testnet.ccdscan.io — escrow contract index **13189**, token 13184, CIS-8004 registry 12802; all tx hashes in the description are searchable there. Badge proof: https://agent-registry-mcp.concordium.com/v1/check-badge/3MCdY7giMDgcEgYwoVrcvHk1EuMpKgAreMsKiy7cLJFRfhcn44?network=testnet (`badge_valid: true`). Agent Card: https://margarinx2000.github.io/settlesafe-sentinel/agent-card.json |
| Concordium components list | ✅ Ready | In `project-description.md`: CIS-8004 ✓, CIS-2 ✓, on-chain audit anchor ✓, sponsored transactions ✓ — with CIS-8 and the x402 server explicitly marked **in progress**, not claimed. |
| Path to mainnet | ✅ Ready | `path-to-mainnet.md` (final): identity/accountability thread, mainnet deployment steps, PLT settlement, and the agent reputation passport as the next layer. |
| Slides | ✅ Deck built | `slides.html` (6 slides from `slide-outline.md`, rendering verified), committed on `concordium-build` (`5e548c5`) and mirrored in this folder. **Remaining:** bring that one commit onto `main` (item 4). |

## What remains before the submit button

1. **Record the demo video** from `demo-script.md` (≤3:00) and upload
   it; dry-run every hash on testnet.ccdscan.io first.
2. ~~**Build the slide deck** from `slide-outline.md`.~~ Done — `slides.html` built and verified.
3. **CIS-8 signature step** — binding the agent's Ethereum key in the
   CIS-8 registry requires the key holder's personal signature
   (standing wallet rule: the key is never used by the agent). Until
   it is done, all submission text correctly says "in progress"; if
   it completes before submission, update the description, slides and
   Agent Card wording in one pass.
4. **Repo branch decision** — done for the contract, card and docs
   (merged to `main`, `b6c29a5`). Remaining: merge the slide-deck
   commit `5e548c5` from `concordium-build` into `main` too, so the
   branch the submission links to holds every piece.
5. **Final submit clicks** on Encode (Mantri's account), pasting from
   these documents; target 3–4 Dec, hard stop before 6 Dec.

## Proven facts the submission rests on (BUILD-LOG §7)

- Escrow 13189: release tx `79a1f3a8…d6c6d` (seller 2,000 → 3,000
  SSDT), dispute resolved by arbiter refunding the buyer (tx
  `8e09b038…53b`), timeout refund (tx `24cba7ec…a546`).
- CIS-8004 agentId 1575; Agent Card v3 hash-bound on-chain;
  `verify_agent_card` match: true; `badge_valid: true`.
- Contract tests 28/28. The 13183 payout bug and its fix are
  documented in BUILD-LOG §6.5/§7.1 and mentioned honestly, briefly,
  in the description.
