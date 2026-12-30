# Stellar Escrow Ledger

Buyer–seller delivery escrow on Stellar (Soroban), built for Stellar
Hacks: Full Orbit by Copper Consulting Agency. Testnet only; no client,
user, marketplace integration, partnership, award, or past performance
is claimed.

## Problem

Online shopping runs on trust. Buyers fear paying for goods that never
arrive or arrive wrong; sellers fear shipping into non-payment, buyer
silence, or chargebacks. Marketplace holdbacks and bank escrow are
priced for large platforms, and one all-or-nothing payment turns a
disagreement over one delivery stage (shipped / delivered / accepted)
into a hostage situation over the whole order. The usual "confirm
receipt" fix — a delivery code the seller submits — exposes that code
on-chain, where anyone can copy and replay it.

## What it does

One Soroban Rust contract for the buyer-to-seller payment leg (in the
API the buyer is `client`, the seller is `freelancer`):

1. **Buyer funds** an escrow up front, split into delivery milestones
   (e.g. shipped / delivered / accepted), in XLM or USDC — any Stellar
   Asset Contract (SAC) token — naming an arbitrator and a review
   (challenge) window.
2. **Seller delivers** each milestone with a deliverable hash recorded
   on-chain as evidence (tracking proof, delivery confirmation, photos).
3. **Milestones release independently** (partial release) by buyer
   approval, by **zero-knowledge acceptance code** (below), or
   optimistically: after the challenge window passes unchallenged, the
   seller claims without the buyer, so buyer silence cannot strand them.
4. **Either party may dispute**, locking only the unreleased balance
   until the named arbitrator rules a basis-point split (7000 = 70/30).
   Milestones already paid are never clawed back.
5. **Buyer reclaims** whatever is still locked if no delivery arrives
   by the refund deadline.

Every state change emits a typed event, so the lifecycle is auditable
by transaction hash.

### ZK acceptance code

The buyer stores a Groth16 verifying key plus one MiMC-7 commitment
per milestone on-chain (`enable_zk_release`, one-shot) and keeps a
high-entropy acceptance code secret until the delivery is accepted,
then hands it to the seller off-chain. The seller releases the
milestone by proving knowledge of the secret behind that milestone's
commitment in zero knowledge (`claim_with_zk_proof`) — Groth16 over
BN254, verified on-chain with Soroban's BN254 host functions
(`g1_msm` + `pairing_check`), bound to escrow id + milestone index so
a proof cannot replay across stages or orders. Unlike a hashlock, the
code itself never appears on-chain. Circuit, prover, and hash
construction (MiMC-7, 91 rounds, documented nothing-up-my-sleeve
constants — not circomlib constants): `tools/zk-prover`.

Honest limits: Groth16 needs a trusted setup. The demo setup is
single-party, run by the buyer — who can already approve directly, so
it adds no new trust for the seller (a forged proof by the buyer only
pays the seller early). Production would want an MPC ceremony. A
guessable code can be brute-forced against the public commitment, so
codes must be high-entropy (`gen-code` in the prover).

### Design patterns, cited honestly

Fresh implementation; patterns borrowed, protocols **not** integrated:

- **Milestone / partial release** — staged-payment pattern from
  freelance marketplaces, as an on-chain milestone list.
- **Dispute lock + named arbitrator** — inspired by arbitrated escrow
  designs such as Kleros Escrow, but the arbitrator is one address
  named at creation. No Kleros court, juror staking, or PNK.
- **Optimistic challenge window** — inspired by UMA's optimistic
  oracle pattern (assert, wait out a window, settle if unchallenged).
  No UMA integration, bond, or token-holder vote; challenging means
  using the dispute path.
- **x402-style payment gate** (`demo/x402_demo.py`) — an endpoint
  returns `402` with x402-shaped requirements; the client pays real
  testnet USDC and the server verifies the payment on Horizon before
  releasing the escrow evidence payload, with replay protection.
  Local facilitator proof in `demo/x402-facilitator/`, plus a
  self-hosted x402 facilitator (`demo/x402-facilitator/selfhost/`)
  proven settling exact payments on testnet 2026-12-29 (tx
  `c29a9899676f5017f03d39a2de443c4e67fb415c5895a89275dcf7524f4ac01a`,
  facilitator-sponsored fee, tamper/replay rejected;
  `docs/x402-selfhost-evidence.json`). Hosted (OpenZeppelin)
  facilitator settlement NOT proven; public facilitator endpoint not
  deployed yet (owner-gated subdomain + TLS).
- Smart-account policy contract (`contracts/smart-account`, 8 tests) is deployed to testnet (`CCB75GBUWBMR2A374V5BY47QH374CTPAHTXFCLQRTZRY4UMDVIY44HEM`, bound to escrow `CBOJUYK3TVM2TRALRX6Z32IARENUMWYCLKTXXIGATYRTJF36PL3GFQZ2`) and its `__check_auth` was exercised live 2026-12-29: escrow id 6 funded with the smart account as client (`1d89b393880a52092c7c1175c05d38ee05691400da6a1237ef224d757181c4f2`), session-key approve succeeded (`0cab154cd3be0f1231d921d3178ff2f286d7bc5bdfccf84c80aa558a89690504`), and session scope/exhaustion/expiry rejections failed on-chain as designed (`d8d9415a2ce6e312844a4e4fa9751bc67c149261c716d3a33083466cb8707deb`, `d94f11312e7a828c1e9b5664c47fd17d898d547499e5d1ffe681afbbb4b1a0b1`, `2519a3efeaa7c1f4ddc79c78100e6bf224debb8d6acff521357757c089f0086c`); full 18-step record in `docs/smart-account-live-evidence.json` / `docs/smart-account.md`. Ephemeral session key, no passkey/WebAuthn, no wallet integration claimed.


## Honest scope labels (what is proven where)

- **On-chain proven (testnet): core escrow lifecycles.** The v1/v2/v3
  lifecycles below (milestones, dispute split, challenge window, USDC,
  ZK acceptance-code release, x402-style gate payment) are 37 unique
  transaction hashes in this README, Horizon-verified 37/37
  (2026-12-29 audit). Those hashes are from **earlier deployed
  contracts, which are not the current source**: current source adds
  delivery attestation and other changes. Do not read the hashes as
  proof of current code.
- **Also live on testnet 2026-12-29 (separate from the 37 core
  lifecycle hashes above):** smart-account `__check_auth` — escrow id 6
  on `CBOJUYK3TVM2TRALRX6Z32IARENUMWYCLKTXXIGATYRTJF36PL3GFQZ2` with client
  `CCB75GBUWBMR2A374V5BY47QH374CTPAHTXFCLQRTZRY4UMDVIY44HEM`, session approve
  `0cab154cd3be0f1231d921d3178ff2f286d7bc5bdfccf84c80aa558a89690504`, on-chain
  session rejections `d8d9415a2ce6e312844a4e4fa9751bc67c149261c716d3a33083466cb8707deb`
  (scope), `d94f11312e7a828c1e9b5664c47fd17d898d547499e5d1ffe681afbbb4b1a0b1`
  (exhausted), `2519a3efeaa7c1f4ddc79c78100e6bf224debb8d6acff521357757c089f0086c`
  (expired), final state Released; and delivery attestation on fresh
  current-source escrow `CD4LP4METAL7NY2IUVHL24MYLNKBCLBF7F3DW6WMUMFCMXYXEESBPOVB`
  — enable `58e9a1e3870a5db15f6294ba5920c79755ae903eb3bea016ef498315545a0205`,
  attest `912b2e4757475dbdf50d782749913fb0864caaea9a142a69cdb60e419ac019b4` and
  `e2b2e3089832a2155058c97938375b875cbc49dddc9f772946a6aaa289130054`, approve-pays
  `17a09aa2ed5259b894c95b6e91fe5a1c5fb3cb7eccc36cd4a7e030b2e9035887` (demo oracle
  key, not a carrier key; forged/stale/replay negatives were live-simulation
  rejections, no failed-tx hashes claimed — `docs/delivery-attestation.md`).
- **Frontend:** static judge page (`docs/index.html`, vanilla JS, live
  Horizon re-verification) plus live escrow explorer app (`docs/app/`,
  Vue 3 vendored, no CDN) reading escrow state from Soroban RPC contract
  storage in the browser; read-only, no wallet/signing, testnet only.
- **Self-hosted x402 facilitator settled live on testnet 2026-12-29**
  (`demo/x402-facilitator/selfhost/`, exact scheme via `@x402/stellar`):
  settle `c29a9899676f5017f03d39a2de443c4e67fb415c5895a89275dcf7524f4ac01a`
  + `312dcdb31d7568e2d73d880c8339427457c0f8be400686918d16fdd2462a9001`,
  0.10 testnet USDC each, facilitator-sponsored fees, tampered-amount
  and replay settles rejected; evidence `docs/x402-selfhost-evidence.json`.
  Hosted (OpenZeppelin) facilitator not proven; no public endpoint
  deployed yet.
- **Local-only, zero on-chain proof** (unit/demo tested, not settled
  on-chain): carrier adapter
  (`demo/carrier_adapter.py` — mock/sandbox, no carrier API, partnership,
  or credential), and marketplace checkout (`demo/marketplace/` — local
  mock, no merchant/order/money). IPFS: narrated demo pinned recursive
  on two self-hosted Kubo nodes 2026-12-30 UTC (chunked UnixFS CID
  `bafybeigzy7zj6bqttz4uzhsd4ymdte2h45cbwdi7wyzjxeey3nvokzmcle`, `ipfs cat` sha256 exact on both);
  IPNS `k51qzi5uqu5diabexjux27opei80o2lftn614av7voojzh0zwnmcequvjpodrs`
  (DNSLink `_dnslink.escrow.copperconsulting.xyz`) resolves to it.
  Previous bound cut sha256 is bound on-chain as the attestation
  `tracking_hash` above (manifest: `docs/stellar-demo-evidence-manifest.json`).
- **Tests: 522 total** = 139 escrow + 8 smart-account + 12 ZK prover + 229 Python + 134 Node.
  Frontend tests are static/behavioral page tests, not chain proof.

## Judge run steps

Prerequisites: Rust toolchain; for the testnet demos, the Stellar CLI
(v30+) and network access to Stellar testnet / friendbot. $0 — testnet
only.

```bash
# 1. Tests: 522 total = 139 escrow + 8 smart-account + 12 ZK prover + 229 Python + 134 Node
cargo test
cargo test --manifest-path tools/zk-prover/Cargo.toml
python3 scripts/run_python_tests.py  # 229 Python + 134 Node tests

# 2. ZK acceptance-code delivery flow on testnet: deploys a fresh
#    contract, friendbot-funds identities, prints every tx hash and
#    re-verifies each one successful on Horizon (fails loudly if not)
python3 scripts/zk_demo.py

# 3. Legacy single-payment testnet flow against the v2 contract
#    (needs funded testnet identities escrow-client / escrow-freelancer)
CONTRACT_ID=CAAIMBF7JSFEWLYKRAWGWB6ORLNNMD5HHCXZJQEJ2GNNGAAQRXAYJXIB ./scripts/demo.sh

# 4. x402-style payment-gated evidence demo (client needs testnet USDC)
python3 demo/x402_demo.py

# Build the contract wasm (soroban-sdk 30.1.0)
stellar contract build
```

Also in repo: `demo.mp4` — narrated 104.83s 720p walkthrough, frame-audited
(`docs/VIDEO-AUDIT.md`); on-slide labels predate the 522-test count. `docs/index.html` is
a static judge page, live at
https://copperconsulting.github.io/stellar-escrow-ledger/ —
it re-verifies the proven transactions live from Horizon in the browser, and `docs/app/` is the live Vue escrow explorer
(read-only, Soroban RPC reads, no CDN).

## Architecture

```mermaid
flowchart LR
  B[Buyer / client] -- fund milestones XLM/USDC --> E[(Escrow contract)]
  S[Seller / freelancer] -- deliver evidence hash --> E
  B -- approve milestone --> R[Partial release]
  S -- ZK proof of acceptance code --> R
  S -- claim after challenge window --> R
  B -- dispute --> D[Locked unreleased balance]
  S -- dispute --> D
  A[Named arbitrator] -- rule bps split --> T[Settled split]
  D --> T
  B -- refund after deadline --> F[Refunded]
  E -- typed events --> V[Auditable by tx hash]
```

State machine: `Funded -> Delivered -> Released` (all milestones
paid), `Funded/Delivered -> Disputed -> Settled` (arbitrator split),
or `-> Refunded` (deadline, nothing awaiting approval). Illegal
transitions revert with typed errors; role checks use `require_auth`.
Split dust from integer division goes to the buyer.

## Proven on testnet (transaction hashes)

Verify any hash at `https://stellar.expert/explorer/testnet/tx/<hash>`.

### v3 — ZK acceptance-code release

Contract `CDVFEBTDTWDVMC7YFSLJ2YVCN5XFPY4RLIBILE5EEOQAVXEGZ2SMLY45`,
deploy `d8dd537db366e591d2fd345e0c3468309beb73d4dd6079038c430fcbd0c35b7f`.

- Buyer funds 0.6 + 0.4 XLM delivery milestones:
  create `9855d89e00ee2ff84b3988ac35f19855f68b75899289c1fc95a6ee2fc4e2bbd4`
- Buyer enables the ZK gate (verifying key + 2 MiMC-7 commitments
  stored; acceptance code generated locally, never on-chain):
  `c77e8166c67c389d3d634e4fb9961feaa62e771ff825c1bfca3cc3e9e6fba440`
- Seller delivers milestone 0:
  `d08f332a0b7517b12b587ebd399c0b8bb2f120282cd82cf23759d8027b57dd00`
- Tampered proof (valid points, proof element swapped) **rejected
  on-chain**, contract error #14 `InvalidProof` (simulation revert, no
  funds moved)
- Seller claims milestone 0 with a valid Groth16 proof (0.6 XLM paid):
  `1150eab20b86b6662a62afc2ee16ebe248d37ed15590593685924be99124bba7`
- Deliver milestone 1
  `c680979995b06ee05fe98dfee0479329fe0f156a7a308f0064233362db2cd98b`,
  ZK claim `496b627cd7f89a20b23608b242039a3542724e938a7a1383343cb5412d6ff070`
  (0.4 XLM paid) → final state `Released`, 10,000,000 stroops released

### v2 — milestones, dispute, challenge window, USDC

Contract `CAAIMBF7JSFEWLYKRAWGWB6ORLNNMD5HHCXZJQEJ2GNNGAAQRXAYJXIB`
([Stellar Lab](https://lab.stellar.org/r/testnet/contract/CAAIMBF7JSFEWLYKRAWGWB6ORLNNMD5HHCXZJQEJ2GNNGAAQRXAYJXIB)),
deploy `abcca203e485a0cbf927dcc56d079090caf229cc18815e89c669a86b098ac702`
(wasm upload `48909c09dcb8d1e994c9a960b6ac238e48809ce7e0b05dfc218358fc08bee7f4`).

**Milestone partial release (escrow 0, 0.6 + 0.4 XLM):**
create `1d6fee913b2338cb6b8d6578ec941215b134ab47b2acbf57b779014d9ca37028`,
deliver m0 `1e119e03f700e9d14c247775cda4117a0b58b90d5e7358ff96a74579597375d0`,
approve m0 (partial; state read back `released_amount=6000000`, status
`Delivered`) `5e9636b552a096299a9390e17dfab8b6cd940a7f805692a695954760b1a099f5`,
deliver m1 `6456a411cd5cc75f8a0766df974c1bdf3191897eb2d30d38591af843e12b04de`,
approve m1 `74a91042a866149561235994d3960299184635042413eb147d94b7d4497c72b4`
→ `Released`, 10,000,000 stroops released.

**Dispute lock + arbitrator split (escrow 1, 1 XLM):**
create `8175efd5d327f695c8c2065a502e44e5932a43d8c8f64fd3dbd27a6747c58692`,
deliver `1299fe3f27afe6fcd76a179dcc8a6601cc1c8972fdd3418d5249e83377616ced`,
dispute `558c772ca0461305e207c90baa0a4e24e3a7e560a1bca9700f09b2110cd1ad46`,
approve while disputed **rejected on-chain** (error #3 `InvalidState`,
simulation revert, no funds moved),
arbitrator rule 7000 bps `22105d6651d2550c697e7f49756748acd5847cf3d23d4605909e5544e11c0c40`
→ `Settled`, `released_amount=7000000` (0.7 XLM seller / 0.3 XLM buyer).

**Optimistic challenge window (escrow 2, 1 XLM, 45s window):**
create `b93db3d7e2e64ee16a0fe9fd0b8601b41dfe2e621689a37d9cb366ebacf1f789`,
deliver `a745855ab77e9dc9e81a4c4ca48ffe6c099ef2b66212df2982da512ff5d336eb`,
claim inside window **rejected on-chain** (error #11
`ChallengeWindowOpen`), claim after window unchallenged
`f1c9b93eceb6c43349813c9f72ddba408d994702f7be340072aa763ed4a7e87e`
→ `Released`.

**USDC milestones (escrow 3, 2.5 + 2.5 USDC)** via Circle's testnet
USDC SAC `CBIELTK6YBZJU5UP2WWQEUCYKLPU6AUNZ2BQ4WWFEIE3USCIHMXQDAMA`
(issuer `GBBD47IF6LWK7P7MDEVSCWR7DPUWV3NY3DTQEVFL4NAT4AQH3ZLLFLA5`;
testnet USDC acquired on the testnet DEX,
`682bec80b000e8c9b4ab52e23a063053a35e7488b2a7229f5609944289cfaa8a`):
create `635de0113d871fa7d2fec67453167edc060d4f20448740a47f72a3b8303f9523`,
deliver m0 `016e6bd519b386836b1f159c9a0181354a98a3485718a2de211174048729b38e`,
approve m0 `34b0913ce523054f731979d3c178b00a4a233f8c25811c0a560ec37b68910ae2`
(seller USDC balance 0 → 25,000,000 units = 2.5 USDC),
deliver m1 `82199274fa389a09878acbf4bd7fb1a5c6b6f95e224d4380502ce05a97a4f24b`,
approve m1 `b3b896ebe0bde6346e5891cf90cd126ce1624e086b309ab7f3ed3c436e3232cf`
→ `Released`, seller 50,000,000 units (5 USDC), buyer 50,000,000
remaining of the 10 USDC acquired.

**x402-style payment gate:** evidence endpoint returned `402`, client
paid 0.10 testnet USDC
(`c9284a1e511b75275d997368bc77eb0683a73d9c609a559bf6dceb93b3e7fa3f`),
retry with `X-PAYMENT` verified on Horizon → `200` with the escrow 3
evidence bundle; replaying the same payment proof → `402` rejected.

### v1 — original single-payment flow (still live)

Contract `CBUYX3GWZOEY5LL2WXKWBVD6TRHX6K5SKZBKIQ5EF2HJVE6APCOTERUJ`,
deploy `7f4fd111b22e270a3ef3afd030a537a9b8fb8214127f56a4be3c962da420310e`.
Approve exit (escrow 0, 1 XLM): create
`b7d6475fa471a887b0f3b6eb8a78c8675559dcaad27fc65993a8b540d5dd423b`,
deliver `13221630876845e05a0412d651d7c2b7055b1af48b7e383c7a0681ea3fc19f4a`,
approve/release `d158a9f4dbe8aa4da6dc5374ad272a563457d591c83d563d93135a798e99e168`
→ `Released`. Refund exit (escrow 1): create
`f0433840bd2fee45a66cbb0edcba0d9f5f0bc04469755d454406d810570e72ad`,
refund `c9bf0571c8b4e86c91201eac1b9214bb1fb63fd819eeb704675ff8c3af9d3f8f`
→ `Refunded`. Timelock-claim exit (escrow 2): create
`928b955589337167d61972d89c1326a691f027de68164ff4ee5682533c3d5976`,
deliver `aa0ec2b6c9cfe0e39cb73939b2d8912deed1d3ec40f58356c09dea88529750e2`,
claim `d7f71b7c51ea5e990a77e3e9c0ab2965bf40c3b95bd60aeac79152849de87db7`
→ `Released` via timelock. The current contract keeps the v1 API:
`create` is a one-milestone escrow with no arbitrator and a zero
challenge window.

## Negative controls (fail closed, tested)

| Attack / mistake | Result |
|---|---|
| Double milestone pay (re-approve or claim a Paid milestone) | rejected |
| Dispute after full release | rejected |
| Non-arbitrator ruling (either party or stranger) | rejected |
| Split over 100% (10001 bps) | rejected, funds stay locked |
| Claim during challenge window | rejected (`ChallengeWindowOpen`, also on testnet) |
| Approve/claim/refund/deliver while disputed | rejected (locked; approve also on testnet) |
| Dispute with no arbitrator named / by a stranger | rejected |
| Approve before delivery | rejected |
| Timelock claim before release time | rejected |
| Refund before deadline / with delivery awaiting approval | rejected |
| Empty milestone list / zero milestone / arbitrator = a party | rejected |
| Wrong role calling approve/deliver/rule/dispute | `require_auth` + role checks reject |
| x402 payment proof replay | rejected (demo server) |
| ZK proof from the wrong acceptance secret | rejected (`InvalidProof`) |
| Tampered ZK proof (swapped proof element) | rejected (`InvalidProof`, also on testnet) |
| ZK proof replayed on another milestone or escrow | rejected (`InvalidProof`; bound to escrow + milestone) |
| ZK claim before delivery / before gate enabled | rejected (`InvalidState` / `ZkNotEnabled`) |
| Replacing the ZK verifying key after enable | rejected (`ZkAlreadyEnabled`, one-shot) |
| Malformed ZK key shape (IC/commitment count) | rejected (`InvalidVerifyingKey`) |

## Contract API

| Function | Who | Effect |
|---|---|---|
| `create(client, freelancer, token, amount, release_after, refund_after) -> id` | client | single-payment escrow (v1 API) |
| `create_milestone_escrow(client, freelancer, arbitrator, token, milestone_amounts, release_after, refund_after, challenge_window) -> id` | client | fund milestone escrow, emits `Created` |
| `deliver(id, hash)` / `deliver_milestone(id, milestone, hash)` | freelancer | record evidence, start challenge window |
| `approve(id)` / `approve_milestone(id, milestone)` | client | partial release of one milestone |
| `claim(id)` / `claim_milestone(id, milestone)` | freelancer | optimistic release after timelock + challenge window |
| `dispute(id, caller)` | client or freelancer | lock unreleased balance, emits `Disputed` |
| `rule(id, caller, freelancer_bps)` | arbitrator | split locked balance by bps, emits `Ruled`, status `Settled` |
| `refund(id)` | client | reclaim locked balance after deadline |
| `enable_zk_release(id, vk_alpha, vk_beta, vk_gamma, vk_delta, vk_ic, commitments)` | client (buyer) | one-shot: store Groth16 VK + per-milestone acceptance commitments |
| `claim_with_zk_proof(id, milestone, proof_a, proof_b, proof_c)` | freelancer (seller) | release delivered milestone by ZK proof of acceptance secret |
| `enable_delivery_attestation(id, oracle_pubkey, tracking_hash, max_age_secs)` | client | one-shot carrier/oracle key registration (**exercised live on testnet 2026-12-29, demo oracle key — `docs/delivery-attestation.md`** ) |
| `attestation_payload(id, milestone, tracking_hash, attested_at, nonce)` | anyone | exact bytes the oracle signs |
| `attest_delivery(id, milestone, tracking_hash, attested_at, nonce, signature)` | anyone (relayer) | oracle-signed delivery marks milestone delivered; does not pay |
| `get_attestation_config(id)` / `get_attestation_record(id, milestone)` | anyone | read attestation gate / evidence |
| `get_zk(id)` | anyone | read the ZK gate, if enabled |
| `get(id)` / `get_milestone(id, milestone)` / `count()` | anyone | read state |

Typed errors (22): `NotFound` (1), `InvalidAmount` (2),
`InvalidState` (3), `TimelockNotReached` (4), `RefundNotAvailable` (5),
`SameParty` (6), `InvalidMilestones` (7), `NoArbitrator` (8),
`NotArbitrator` (9), `InvalidSplit` (10), `ChallengeWindowOpen` (11),
`NotParty` (12), `ZkNotEnabled` (13), `InvalidProof` (14),
`ZkAlreadyEnabled` (15), `InvalidVerifyingKey` (16),
`AttestationNotEnabled` (17), `AttestationAlreadyEnabled` (18),
`InvalidAttestation` (19), `AttestationReplayed` (20),
`AttestationStale` (21), `AttestationRequired` (22).

## Who this is for first, what it would charge, and honest gaps

**First-user segment (a wedge hypothesis, not a user claim — there
are zero users, clients, or integrations today): independent direct
sellers of made-to-order or small-batch physical goods, selling
outside a big marketplace through their own link, social, or DM
channel, on orders roughly $50–$2,000, who already take — or are
willing to take — USDC on Stellar, including cross-border sales
where card fees and chargeback risk bite hardest.** That segment has
the exact trust seam this contract secures and no platform to solve
it for them: the buyer will not prepay a stranger for a custom item,
the seller will not make and ship it unpaid, and the natural stages
(made / shipped / accepted) map one-to-one onto milestones, so one
disputed stage never holds the whole order hostage. Bank escrow is
priced and papered for far larger transactions; a marketplace
holdback only exists inside that marketplace. Deliberately **not**
first: large marketplaces (they already run holdbacks and have long
integration cycles), sub-$20 orders (support and dispute cost would
exceed any sane fee; cards already work), and high-value or
regulated goods (arbitrator enforceability and licensing must come
first). Expansion, only if the wedge validates: checkout plugins and
seller platforms, then marketplaces and delivery brokers.

**Planned fee (not implemented, not charged): 1.0% of the amount
actually released to the seller, capped at $25 per escrow, disclosed
and fixed at escrow creation, seller-paid on release.** No fee on
refunded or still-locked funds — the fee is earned only when a
milestone pays out, which keeps the incentive on completed delivery.
Arithmetic: a $200 order pays $2, a $1,000 order pays $10, a $5,000
order pays the $25 cap (0.5% effective). The current contract
contains **no fee logic at all**; adding it is roadmap work gated on
mainnet deployment, a security review, and legal review of escrow /
money-transmission licensing and arbitrator enforceability. Honest
limit: 1% does not pay for human arbitration — today the named
arbitrator acts by the parties' own agreement, and production needs
an explicit dispute-cost design (for example a separate dispute fee
or bond) rather than pretending the release fee covers it. The fee
and segment are hypotheses to validate with seller interviews and a
pilot before anything is charged; no willingness-to-pay evidence
exists yet, and none is claimed.

Gaps, plainly: testnet only — mainnet needs a security review and
legal review of arbitrator enforceability. No hosted transactional web
app (CLI demos + static judge page + read-only live Vue explorer in
`docs/app/`, no wallet/signing in the browser; `HOSTING-DEC29.md`
judge page live on GitHub Pages:
https://copperconsulting.github.io/stellar-escrow-ledger/ ).
Single named arbitrator, no juror court or
arbitrator registry. ZK trusted setup is single-party (buyer-run)
pending an MPC ceremony. x402 demo gate is self-settled; the self-hosted
facilitator settled live on testnet (above) but no hosted facilitator
proof and no public facilitator endpoint yet. Smart account
`CCB75GBUWBMR2A374V5BY47QH374CTPAHTXFCLQRTZRY4UMDVIY44HEM` auth is proven live on
testnet with an ephemeral session key (no passkey/WebAuthn, no wallet);
attestation is proven live with a demo oracle key (no carrier
integration); carrier adapter and marketplace checkout are local mocks;
IPFS narrated demo is pinned on two Kubo nodes with IPNS/DNSLink resolving to it. Screenshots `docs/screenshots/` 01-04 are rendered previews
mirroring `docs/index.html`; 05-06 are real Chromium 360px renders of
the live app.

Roadmap: public facilitator endpoint (subdomain + TLS), thin web UI, arbitrator
registry, MPC setup ceremony, smart-account wallet, then security +
legal review before any mainnet use.

## Layout

- `contracts/escrow/src/lib.rs` — the contract
- `contracts/escrow/src/test.rs` — 139 unit tests (incl. ZK, attestation + negative controls); 522 tests total
- `tools/zk-prover/` — off-chain Groth16 prover + MiMC-7 circuit (host-only, 12 tests)
- `scripts/zk_demo.py` — ZK acceptance-code delivery demo on testnet
- `scripts/demo.sh` — testnet demo (legacy flow)
- `demo/x402_demo.py` — x402-style payment-gated evidence demo (self-settled)
- `demo/x402-facilitator/` — local facilitator proof, 20 tests; `selfhost/` — self-hosted facilitator proven settling on testnet, 40 node tests
- `demo/test_carrier_adapter.py` — 11 carrier tests; `demo/test_x402_demo.py` — 5 x402-demo tests (local-only)
- `demo/carrier_adapter.py` — carrier attestation adapter (mock/sandbox, local-only)
- `demo/marketplace/` — checkout mock + page, 19 tests (local-only)
- `demo/ipfs_evidence.py` — IPFS CID evidence, 18 tests in `tests/test_ipfs.py` (local-only)
- `contracts/smart-account/` — session-policy account, 8 tests (deployed `CCB75GBUWBMR2A374V5BY47QH374CTPAHTXFCLQRTZRY4UMDVIY44HEM`, `__check_auth` exercised live; `scripts/smart_account_live.py`, evidence `docs/smart-account-live-evidence.json`, 11 offline tests in `tests/test_smart_account_live.py`)
- `docs/delivery-attestation.md` — attestation flow exercised live on testnet (demo oracle); `docs/smart-account.md` — smart account live `__check_auth` proof with hashes
- `tests/test_frontend.py` — 58 judge-page tests; `tests/frontend/app.test.cjs` — 36 live-app tests (94 frontend total); `tests/test_smart_account_live.py` — 11 smart-account-live tests; `scripts/run_python_tests.py` — runs all 229 Python + 134 Node tests
- `docs/index.html` — judge demo page with live Horizon verification
- `docs/app/` — live escrow explorer (Vue 3 vendored, no CDN): reads escrow state from Soroban RPC contract storage in the browser, explorer links, loading/error/not-found states; read-only, testnet only
- `docs/screenshots/` — 01-04 rendered previews of the demo page (not browser screenshots); 05-06 real Chromium 360px renders of the live app (see `docs/app/README.md` for capture provenance)
- `scripts/make_demo_video.py` — regenerates the current demo video + screenshots
- `HOSTING-DEC29.md` — $0 hosting record; judge page live on GitHub Pages (see gaps above)

## License

MIT
