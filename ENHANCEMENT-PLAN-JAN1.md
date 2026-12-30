# Stellar enhancement plan to Jan 1, 2027 11:00 CT (top-5 push)
Base: public https://github.com/CopperConsulting/stellar-escrow-ledger @ f81732c, Pages https://copperconsulting.github.io/stellar-escrow-ledger/ built 200, 290 tests, registered DoraHacks, NOT submitted.
Rule: every lane claim-audited, tests rerun, 2 verification passes, honest labels, no invented users/merchants.

## Lanes (parallel, integrate daily)
1. Hosted x402: OpenZeppelin facilitator API key (owner), auth-entry signing, settle on testnet, replay/exact-amount negative controls, receipt in README. Fallback: self-host facilitator public endpoint.
2. Smart-account onchain: exercise deployed CCB75GBU... auth live (owner + session approve-only, expiry/use-cap rejections on testnet), tx hashes, passkey/multisig scoped if feasible.
3. Attestation onchain: deploy current escrow, buyer-registered oracle attests delivery live, forged/replay/stale rejections on testnet, IPFS CID bound + re-pin current demo, gateway verify.
4. Carrier signer: signed webhook service (HMAC) -> attestation signer, mock carrier events end-to-end, UNDELIVERED/exception paths, no real carrier account claim.
5. Marketplace onchain: frontend checkout calls testnet contract (Freighter/test keys), milestone/dispute/refund live states, funds-conserved proof, mobile-first Vue polish, a11y, screenshots from real browser.
6. Frontend polish: coherent Vue app (not decorative), live contract reads, explorer links, error/loading states, 360px screenshot proof, frontend tests >58.
7. Video: regenerate with live flows above, narration, hashes/CIDs on screen, claim audit frame-by-frame.
8. Competitor gap: recheck AgentVault/OrbitGuard/PatchWork, JEV rescore exact state, README/submission rewrite vs judging (Working30/Innovation25/Market25/Code20).

## Schedule
Dec29-30: lanes 1-5 build+testnet proofs. Dec31: integrate, frontend/video, 2 audit passes, fix loop. Jan1 morning: final pass, owner submit go before 11:00 CT.
Gates: owner API key for hosted facilitator; submit only on owner go.
