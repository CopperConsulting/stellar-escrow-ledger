<!-- DoraHacks submission text. Owner approval required before submit. No users, clients, partnerships, awards, or placement claims are made. -->

# Stellar Escrow Ledger

Buyer–seller delivery escrow with milestone release, a zero-knowledge
acceptance code, dispute arbitration, and an evidence trail — live on
Stellar testnet.

## Problem

Online shopping runs on a trust seam. Buyers fear paying for goods
that never arrive or arrive wrong; sellers fear shipping into
non-payment, buyer silence, or chargebacks. Marketplace holdbacks and
bank escrow are priced for large platforms, and one all-or-nothing
payment turns a disagreement over one delivery stage (shipped,
delivered, accepted) into a hostage situation over the whole order.
The usual fix for "confirm receipt" — a delivery code the seller
submits — exposes that code on-chain, where anyone can copy and
replay it.

## Solution

One Soroban Rust contract for the buyer-to-seller payment leg (API
roles: `client` = buyer, `freelancer` = seller):

1. The buyer funds an escrow split into delivery-stage milestones, in
   XLM or USDC via its Stellar Asset Contract, naming an arbitrator
   and a review (challenge) window.
2. The seller delivers each stage with a deliverable hash —
   shipment/delivery evidence, timestamped on-chain.
3. Milestones release independently on buyer approval (partial
   release), by zero-knowledge acceptance code (below), or
   optimistically after the challenge window passes unchallenged, so
   buyer silence cannot strand the seller.
4. Either party may dispute, locking only the unreleased balance until
   the named arbitrator rules a basis-point split; accepted stages are
   never clawed back.
5. The buyer reclaims what is still locked if no delivery arrives by
   the refund deadline.

Every state change emits a typed event; the full lifecycle is
auditable by transaction hash, so disputes start from a shared
verifiable record instead of screenshots.

## ZK acceptance code

The buyer stores a Groth16 verifying key plus one MiMC-7 commitment
per milestone on-chain and keeps a high-entropy acceptance code secret
until the delivery is accepted, then hands it to the seller off-chain.
The seller releases the milestone by proving knowledge of the secret
in zero knowledge — Groth16 over BN254, verified on-chain with
Soroban's BN254 pairing host functions, bound to escrow id + milestone
so proofs cannot replay across stages or orders. The code itself
never appears on-chain. Honest limits: the demo trusted setup is
single-party and run by the buyer (who can already approve directly,
so it adds no new trust for the seller); production would want an MPC
ceremony. Circuit and prover are in `tools/zk-prover` with the hash
construction documented.

## Proof (testnet, verifiable by hash)

**ZK release (v3)** — contract
`CDVFEBTDTWDVMC7YFSLJ2YVCN5XFPY4RLIBILE5EEOQAVXEGZ2SMLY45`, deploy
`d8dd537db366e591d2fd345e0c3468309beb73d4dd6079038c430fcbd0c35b7f`.
Buyer funds 0.6 + 0.4 XLM delivery milestones
`9855d89e00ee2ff84b3988ac35f19855f68b75899289c1fc95a6ee2fc4e2bbd4`,
enables the ZK gate
`c77e8166c67c389d3d634e4fb9961feaa62e771ff825c1bfca3cc3e9e6fba440`,
seller delivers milestone 0
`d08f332a0b7517b12b587ebd399c0b8bb2f120282cd82cf23759d8027b57dd00`,
a tampered proof is rejected on-chain (contract error #14
`InvalidProof`), seller claims milestone 0 with a valid Groth16 proof
`1150eab20b86b6662a62afc2ee16ebe248d37ed15590593685924be99124bba7`,
delivers milestone 1
`c680979995b06ee05fe98dfee0479329fe0f156a7a308f0064233362db2cd98b`,
ZK-claims it
`496b627cd7f89a20b23608b242039a3542724e938a7a1383343cb5412d6ff070`,
final state `Released`.

**Milestones / dispute / window / USDC (v2)** — contract
`CAAIMBF7JSFEWLYKRAWGWB6ORLNNMD5HHCXZJQEJ2GNNGAAQRXAYJXIB`, deploy
`abcca203e485a0cbf927dcc56d079090caf229cc18815e89c669a86b098ac702`.
Milestone partial release: approve m0
`5e9636b552a096299a9390e17dfab8b6cd940a7f805692a695954760b1a099f5`
(mid-state 6,000,000 of 10,000,000 stroops released), approve m1
`74a91042a866149561235994d3960299184635042413eb147d94b7d4497c72b4`.
Dispute split: dispute
`558c772ca0461305e207c90baa0a4e24e3a7e560a1bca9700f09b2110cd1ad46`,
approve while disputed rejected on-chain, arbitrator 70/30 ruling
`22105d6651d2550c697e7f49756748acd5847cf3d23d4605909e5544e11c0c40`,
`Settled`. Optimistic window: claim inside the 45-second window
rejected (`ChallengeWindowOpen`), claim after it
`f1c9b93eceb6c43349813c9f72ddba408d994702f7be340072aa763ed4a7e87e`,
`Released`. USDC milestones 2.5 + 2.5 via Circle's testnet USDC SAC:
create `635de0113d871fa7d2fec67453167edc060d4f20448740a47f72a3b8303f9523`,
approvals
`34b0913ce523054f731979d3c178b00a4a233f8c25811c0a560ec37b68910ae2` and
`b3b896ebe0bde6346e5891cf90cd126ce1624e086b309ab7f3ed3c436e3232cf`,
seller balance 0 → exactly 5 USDC. x402-style payment gate: evidence
endpoint returned `402`, client paid 0.10 testnet USDC
`c9284a1e511b75275d997368bc77eb0683a73d9c609a559bf6dceb93b3e7fa3f`,
server verified on Horizon and released the evidence bundle, replay
rejected.

**Original exits (v1)** — contract
`CBUYX3GWZOEY5LL2WXKWBVD6TRHX6K5SKZBKIQ5EF2HJVE6APCOTERUJ`: approve,
refund (`c9bf0571c8b4e86c91201eac1b9214bb1fb63fd819eeb704675ff8c3af9d3f8f`),
and timelock-claim
(`d7f71b7c51ea5e990a77e3e9c0ab2965bf40c3b95bd60aeac79152849de87db7`)
exits each proven on-chain; the current contract keeps the v1 API.

**Honest scope:** core escrow lifecycle proof is 37 unique testnet
transaction hashes in the README, Horizon-verified 37/37, from earlier
deployed contracts that are **not the current source**. Separately live
on testnet 2026-12-29: smart-account `__check_auth` (escrow
`CBOJUYK3TVM2TRALRX6Z32IARENUMWYCLKTXXIGATYRTJF36PL3GFQZ2` id 6, client
`CCB75GBUWBMR2A374V5BY47QH374CTPAHTXFCLQRTZRY4UMDVIY44HEM`; session approve
`0cab154cd3be0f1231d921d3178ff2f286d7bc5bdfccf84c80aa558a89690504`; on-chain
scope/exhausted/expired session rejections
`d8d9415a2ce6e312844a4e4fa9751bc67c149261c716d3a33083466cb8707deb`,
`d94f11312e7a828c1e9b5664c47fd17d898d547499e5d1ffe681afbbb4b1a0b1`,
`2519a3efeaa7c1f4ddc79c78100e6bf224debb8d6acff521357757c089f0086c`; ephemeral
session key, no passkey/wallet) and delivery attestation (fresh
current-source escrow `CD4LP4METAL7NY2IUVHL24MYLNKBCLBF7F3DW6WMUMFCMXYXEESBPOVB`;
enable `58e9a1e3870a5db15f6294ba5920c79755ae903eb3bea016ef498315545a0205`, attest
`912b2e4757475dbdf50d782749913fb0864caaea9a142a69cdb60e419ac019b4` +
`e2b2e3089832a2155058c97938375b875cbc49dddc9f772946a6aaa289130054`, approve-pays
`17a09aa2ed5259b894c95b6e91fe5a1c5fb3cb7eccc36cd4a7e030b2e9035887`; demo oracle
key, not a carrier key; forged/stale/replay negatives were live-simulation
rejections, no failed-tx hashes claimed). Self-hosted x402 facilitator settled live on testnet 2026-12-29 (tx c29a9899676f5017f03d39a2de443c4e67fb415c5895a89275dcf7524f4ac01a, facilitator-sponsored fee, tamper/replay rejected; hosted facilitator not proven, public endpoint not deployed). Local-only with zero on-chain
proof: carrier adapter
(mock, no carrier integration), marketplace checkout (local mock). IPFS
evidence: narrated demo pinned recursive on two Kubo nodes
2026-12-30 UTC (UnixFS CID `bafybeigzy7zj6bqttz4uzhsd4ymdte2h45cbwdi7wyzjxeey3nvokzmcle`, sha256 exact on both);
IPNS `k51qzi5uqu5diabexjux27opei80o2lftn614av7voojzh0zwnmcequvjpodrs` + DNSLink resolve to it.

**Tests:** 522 total (139 escrow + 8 smart-account + 12 ZK prover + 229 Python + 134 Node) including
negative controls that fail closed: wrong-secret and tampered ZK
proofs, ZK replay across milestones and escrows, double milestone
pay, dispute after release, non-arbitrator ruling, split over 100%,
claim during challenge window, every exit locked while disputed.

**Judge run steps:** `cargo test` ·
`cargo test --manifest-path tools/zk-prover/Cargo.toml` ·
`python3 scripts/run_python_tests.py` (142 Python tests + 36 Node frontend tests) ·
`python3 scripts/zk_demo.py` (deploys fresh to testnet, friendbot,
Horizon-verifies every hash) · `python3 demo/x402_demo.py` (needs
testnet USDC). Static judge page (`docs/index.html`, live at
https://copperconsulting.github.io/stellar-escrow-ledger/ ) re-verifies
transactions live from Horizon in the browser, and the live escrow
explorer (`docs/app/`, Vue 3 vendored, no CDN) reads escrow state
from Soroban RPC contract storage in the browser (read-only; 36 app
tests against live-captured fixtures). 60-second video in repo
predates the smart-account-live / attestation-live runs and the
522-test count (regeneration pending); its on-slide labels are the
older ones.

## Why Stellar

Small-order escrow only works with negligible fees and fast
settlement; USDC via SAC makes milestone amounts legible to both
sides; Soroban's BN254 host functions make on-chain Groth16
verification practical. `require_auth` enforces roles — only the
buyer approves, enables the ZK gate, or refunds; only the seller
delivers or claims; only the named arbitrator rules.

## Judging map

- **Working product** — builds (soroban-sdk 30.1.0), 522 tests, the on-chain lifecycles above across three contract
  versions, runnable demos, judge page with live Horizon
  verification, 60-second current-build video.
- **Innovation** — milestone partial release plus a real Groth16/BN254
  ZK acceptance code (no code revealed on-chain, replay-bound to
  escrow + milestone), optimistic challenge window, and arbitrator
  split in one small contract, with the evidence trail behind an
  x402-style payment gate. Patterns credited honestly: Kleros-style
  arbitration and UMA-style optimistic window as inspiration, no
  integrations claimed.
- **Market fit** — first-user wedge (hypothesis, zero users today):
  independent direct sellers of made-to-order / small-batch physical
  goods selling outside a big marketplace (own link, social, DM) on
  roughly $50–$2,000 orders, willing to take USDC on Stellar,
  including cross-border sales where card fees and chargebacks bite.
  They have the buyer–seller trust seam and no platform holdback to
  solve it: buyers will not prepay a stranger for a custom item,
  sellers will not make and ship it unpaid, and made / shipped /
  accepted maps one-to-one onto milestones. Not first: large
  marketplaces (own holdbacks, long integration cycles), sub-$20
  orders (dispute/support cost beats any sane fee), high-value or
  regulated goods (licensing and arbitrator enforceability first).
  Planned fee (not implemented in the contract, not charged): 1.0%
  of the amount actually released, capped at $25 per escrow,
  seller-paid on release, no fee on refunded or locked funds —
  $200 order → $2, $1,000 → $10, $5,000 → $25 cap. Gated on mainnet,
  security review, and legal review (escrow / money-transmission
  licensing); 1% does not cover human arbitration, so production
  needs a separate dispute-cost design. Segment and fee are to be
  validated with seller interviews and a pilot; no
  willingness-to-pay evidence, client, user, marketplace
  integration, partnership, award, or past performance is claimed.
- **Code quality** — typed errors (22) and events, role auth,
  negative-control table in README, backward-compatible v1 API,
  documented circuit and trusted-setup limits.

## Honest gaps and roadmap

Testnet only; CLI demos, a static judge page and a read-only live
explorer instead of a hosted transactional web app (no wallet/signing
in the browser yet); single named arbitrator (no juror court or registry); x402
hosted facilitator not proven (self-hosted facilitator settled live
on testnet 2026-12-29, tx c29a9899676f5017f03d39a2de443c4e67fb415c5895a89275dcf7524f4ac01a,
tamper/replay rejected, docs/x402-selfhost-evidence.json; public
endpoint not deployed yet); ZK setup
single-party (buyer-run) pending an MPC ceremony; smart account
(`CCB75GBUWBMR2A374V5BY47QH374CTPAHTXFCLQRTZRY4UMDVIY44HEM`) auth proven live with an
ephemeral session key (no passkey/WebAuthn/wallet yet); attestation
proven live with a demo oracle key (no carrier integration);
marketplace/carrier are local mocks; IPFS demo pinned on two Kubo nodes, IPNS/DNSLink live. Next: public facilitator endpoint (subdomain + TLS), thin web UI, arbitrator registry, MPC setup, then
security + legal review before any mainnet use.
