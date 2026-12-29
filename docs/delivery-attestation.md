# Signed delivery attestation (carrier/oracle)

## The gap this closes

Plain `deliver` / `deliver_milestone` is the freelancer's own assertion:
any hash, no third party. For buyer–seller delivery escrow that proves
nothing about a shipment arriving.

## What is implemented (in `contracts/escrow` source; exercised on testnet 2026-12-29)

Honest label: attestation logic is unit-tested locally AND exercised
live on Stellar testnet 2026-12-29 (lane3 run, `scripts/attestation_demo.py`,
evidence `docs/attestation-testnet-evidence.json`). Fresh current-source
escrow `CD4LP4METAL7NY2IUVHL24MYLNKBCLBF7F3DW6WMUMFCMXYXEESBPOVB`
(wasm sha256 `2167df8ed6d53af6bdea62d4f8e469718c53f9c2eac623c7b200d18b1a144264`),
escrow id 0, 0.6 + 0.4 XLM milestones. The oracle key was a demo Ed25519
key generated in-process (seed never printed/stored; pubkey
`96c1459b734819981f579511abe5747b13bdf25e53d855c84cbcbf758359a824`) --
NOT a carrier key, no carrier integration claimed. The registered
`tracking_hash` was `ff733dfcdc06f339c6cfd22a48f10d73099a252f036c247529da28edcfe937e7`
= SHA-256 of the current `demo.mp4`, the identical digest inside its IPFS
CID `bafkreih7om67zxag6m44nt6sfjepcdltbgncklydnqshkko2fdw472jx44`, so the
on-chain config/record bind that CID's content; in this demo the hash is
the evidence digest, not a real carrier tracking identifier.

Horizon-successful testnet txs (verify at
`https://stellar.expert/explorer/testnet/tx/<hash>`):
deploy `31848956390584db9bb985a0fc8311a3836dbecb89ecf7b6d02cd17817dc8fd7`,
create `ec90145de335ef34695143bd558876316a555ca32f8c89af9afbcc2cca8dfee4`,
enable attestation `58e9a1e3870a5db15f6294ba5920c79755ae903eb3bea016ef498315545a0205`,
attest milestone 0 (nonce 1) `912b2e4757475dbdf50d782749913fb0864caaea9a142a69cdb60e419ac019b4`,
attest milestone 1 (nonce 2) `e2b2e3089832a2155058c97938375b875cbc49dddc9f772946a6aaa289130054`,
approve milestone 0 (pays seller) `17a09aa2ed5259b894c95b6e91fe5a1c5fb3cb7eccc36cd4a7e030b2e9035887`.
Config/record read back on-chain: `last_nonce=2`, records for both
milestones with the tracking hash above; milestone 0 `Paid`.

Negative controls against the live contract (stellar CLI `--send=yes`;
the CLI aborts on RPC simulation failure before submitting, so these are
live-simulation rejections against current ledger state, NOT failed-tx
hashes -- none is claimed): forged signature (wrong oracle key) ->
`Error(Crypto, InvalidInput)` failed ED25519 verification; stale
attestation (genuine key, `attested_at` older than `max_age_secs=3600`)
-> `Error(Contract, #21)` `AttestationStale`; exact replay on milestone 0
-> `Error(Contract, #3)` `InvalidState`; nonce-1 attestation on
milestone 1 after nonce 1 consumed -> `Error(Contract, #20)`
`AttestationReplayed`. Genuine attestations still landed after each
rejection (no nonce/state consumed).

1. **Register (buyer, one-shot, before any delivery):**
   `enable_delivery_attestation(id, oracle_pubkey, tracking_hash, max_age_secs)`
   - `oracle_pubkey`: carrier/oracle Ed25519 public key (32 bytes).
   - `tracking_hash`: hash of the carrier tracking identifier — the
     identifier itself never goes on-chain.
   - `max_age_secs`: how old the oracle's signed timestamp may be at
     submission (1s .. 30 days).
   - Only while the escrow is `Funded`; key/tracking can never be
     swapped mid-escrow. Once enabled, self-asserted `deliver` reverts
     with `AttestationRequired`.
2. **Attest (anyone may relay):**
   `attest_delivery(id, milestone, tracking_hash, attested_at, nonce, signature)`
   - The oracle signs the exact payload returned by
     `attestation_payload(...)`:
     `"stellar-escrow:delivery-attestation:v1"` ‖ contract strkey ‖
     escrow id (u64 BE) ‖ milestone (u32 BE) ‖ tracking hash ‖
     `attested_at` (u64 BE) ‖ `nonce` (u64 BE).
   - Checks, in order: attestation enabled → escrow live → milestone
     still `Pending` → tracking hash matches the registered one →
     `nonce` strictly greater than the last consumed nonce (replay
     protection) → timestamp within `[now - max_age_secs, now + 300s]`
     → Ed25519 signature verifies against the registered key.
   - On success the milestone is marked `Delivered`
     (`deliverable_hash` = SHA-256 of the signed payload,
     `delivered_at` = ledger time), the claim is stored as a
     `DeliveryAttestationRecord`, and `DeliveryAttested` is emitted
     alongside the existing delivery events.
3. **Release is unchanged.** Attestation does **not** pay. Buyer
   approval, the timelock + optimistic challenge window (counted from
   when the attestation was *recorded*, so a backdated oracle timestamp
   cannot skip it), dispute/arbitrator split, and the ZK acceptance
   path govern funds exactly as before.

## Honest trust model — recorded claim, not proof of delivery

- The chain proves only: *the holder of the registered oracle key
  signed this exact claim* (this contract, escrow, milestone, tracking
  hash, timestamp, nonce), it was fresh, and it was not a replay.
- It does **not** prove a parcel physically arrived, was undamaged, or
  contained the right goods. That rests entirely on the oracle:
  - **Carrier-direct key** (carrier signs its own delivery scan):
    trust = the carrier's scanning process and key custody.
  - **Aggregator/oracle service** (a service polls carrier APIs and
    signs): trust = that service, its API credentials, and its key
    custody. A compromised or dishonest oracle can attest a delivery
    that never happened; the buyer's protection is the challenge
    window + dispute path, not the signature.
  - **Seller-operated "oracle" key**: worthless as third-party
    evidence — equivalent to self-asserted `deliver`. Buyers must
    register a key they have independently verified belongs to the
    carrier/oracle; the contract cannot check key ownership.
- No live carrier integration exists in this repo today: no carrier
  API client, no oracle service holding a key, no key-registration
  ceremony. `demo/carrier_adapter.py` (mock/sandbox) now wires the
  seam up to the signer: webhook signature/idempotency/monotonic
  state, stage-gated minting from fresh state-advancing events only,
  `tracking_hash = sha256("<carrier>:<tracking>")`, the exact signing
  payload above, an injected Ed25519 signer callable (stdlib has no
  Ed25519; this demo holds no key), and `enable_delivery_attestation`
  / `attest_delivery` invoke templates. Tests:
  `demo/test_carrier_adapter.py` (11, incl. USPS "UNDELIVERED" never
  mapping to delivered). The operated signer service (or a carrier
  that natively signs) must still be built before production use.
  Test keys in `test.rs` are fixed seeds for tests only.
- A forged signature, or one signed for another escrow/milestone,
  traps in Soroban's Ed25519 host function (no fallible verify is
  exposed), rolling back the whole call with no state change and no
  nonce consumed. All other rejections are typed errors
  (`AttestationNotEnabled`, `InvalidAttestation`,
  `AttestationReplayed`, `AttestationStale`, `AttestationRequired`).
- Nonces must be issued in increasing order per escrow and submitted
  in that order; an out-of-order attestation is rejected as a replay.
  One tracking hash per escrow: multi-parcel orders need one escrow
  per parcel (or a future per-milestone tracking registration).

## Tests (negative controls included)

`cargo test` in `contracts/escrow` — attestation tests sign real
Ed25519 payloads (test-only `ed25519-dalek` dev-dependency) and rebuild
the payload from the documented layout independently of the contract
getter:

- `attested_delivery_marks_delivered_then_approve_pays` — happy path,
  self-deliver blocked, no auto-pay, record/config evidence, approve pays.
- `forged_attestation_signature_is_rejected` — wrong key + tampered
  signature rejected, no state change, genuine attestation still lands.
- `replayed_attestation_is_rejected` — exact replay, cross-milestone
  replay, and non-increasing nonce rejected; increasing nonce succeeds.
- `attestation_for_wrong_escrow_is_rejected` — escrow-0 signature
  rejected on escrow 1 with same oracle/tracking; each escrow accepts
  its own.
- `attestation_wrong_tracking_stale_future_and_enable_rules` —
  not-enabled, zero key/tracking, bad validity window, one-shot
  registration, wrong tracking hash, stale and future timestamps.
