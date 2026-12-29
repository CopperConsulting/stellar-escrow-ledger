# ZK acceptance-code release — security model and honest limits

Scope: the Groth16/BN254 gate in `contracts/escrow/src/lib.rs`
(`enable_zk_release` / `claim_with_zk_proof`) and the off-chain prover in
`tools/zk-prover`. Written Dec 29, 2026 (lane 6 hardening pass). This is a
self-audit, not an external audit; nothing here has been independently
reviewed.

## Statement and binding

The seller proves knowledge of a secret `s` with

```
commitment == MiMC7(MiMC7(MiMC7(s) + escrow_id) + milestone)
```

Public inputs, in order: `[commitment, escrow_id, milestone]`. The
commitment is read from contract storage (buyer-supplied at enable time),
never from the claimant, so a claimant cannot substitute their own
commitment. `escrow_id` and `milestone` come from the invocation being
paid, so a proof cannot replay across milestones or across escrows **in
the same contract instance**. The milestone's `Paid` status is the
nullifier: once paid (by ZK proof, approval, or timelock claim), the same
proof cannot pay again. Claim requires the freelancer's authorization and
pays only the freelancer, so a third party who copies a proof from the
mempool/chain cannot redirect funds. The acceptance code itself never
appears on-chain, unlike a hashlock preimage.

## What the hardening pass added

- `enable_zk_release` validates key material before the one-shot store:
  G1 points (alpha, all IC) must be canonical, non-identity, and on-curve
  (host `g1_is_on_curve`); G2 points (beta/gamma/delta) must be canonical
  and non-identity; commitments must be canonical (`< r`) and non-zero.
  Before this, an all-identity verifying key would have made the pairing
  equation trivially true for an identity proof, and a garbage key would
  have bricked the ZK path permanently (one-shot, no replacement).
- `claim_with_zk_proof` rejects identity/malformed proof points with a
  clean `InvalidProof` wherever the host allows checking (G1 A/C on-curve;
  G2 B canonical/non-identity) instead of trapping.
- The prover refuses `--seed` for setup/prove: a seeded setup is known
  toxic waste (anyone with the seed can forge proofs). The only
  deterministic path is `gen-test-vector`, whose key/code are published
  test values and must never be used with real funds. The acceptance code
  can be passed via `--secret-code-env VAR` to keep it out of shell
  history and the process list.

## Trust and setup limits (read before believing the ZK claim)

- **Single-party trusted setup.** Groth16 needs a per-circuit setup; the
  demo runs it single-party and discards the randomness. Whoever ran
  setup and kept the randomness ("toxic waste") can forge proofs for any
  commitment. In this design the buyer runs setup — and the buyer can
  already approve a milestone directly, so a forged proof by the buyer
  only pays the seller early; it does not let the buyer steal seller
  funds. But if setup is ever delegated to a third party, or the seller
  runs it, that party can release every milestone without the code.
  Production use needs an MPC ceremony (or a transparent proof system).
  There is no on-chain evidence of how setup was run; the seller must
  trust the buyer's process or verify the VK against a ceremony transcript.
- **Cross-contract / cross-network replay is not bound.** Public inputs
  contain escrow id and milestone, but not the contract address or network
  passphrase. If the same VK + commitments are enabled on a second
  contract instance (or another network) where an escrow has the same id,
  a proof made for the first instance verifies on the second. Mitigation
  today is operational: fresh setup + fresh acceptance code per contract
  instance, never reuse a VK/commitment set. Binding the contract address
  into the circuit is the proper fix and is a breaking change (new setup,
  new vectors) — not done in this pass.
- **Commitment is public: code entropy is the security.** Anyone can read
  the commitments (`get_zk`) and brute-force the acceptance code
  off-chain. `gen-code` emits 32 random bytes; a human-chosen code
  ("delivery-123") would be cracked quickly and the milestone released
  without buyer acceptance. The contract cannot enforce code entropy.
- **Custom MiMC-7 constants, unaudited circuit.** Round constants are
  nothing-up-my-sleeve SHA-256 derivations documented in the prover, not
  the circomlib constants; the construction (91 rounds, x^7,
  gcd(7, r-1) = 1) follows MiMC parameters but has had no external
  cryptanalysis or circuit audit. A circuit bug (e.g. an under-constrained
  witness) would break soundness silently. The prover tests check
  native/circuit agreement and wrong-witness unsatisfiability, which
  catches wiring errors, not deep soundness flaws.
- **BN254 security level** is roughly 100 bits (not 128) after recent
  cryptanalysis of the curve's embedding degree. Adequate for escrow
  amounts here; not a long-term high-value choice.
- **G2 points are not fully validated.** Soroban exposes no G2
  on-curve/subgroup host function. Canonical-but-off-curve G2 values in
  the VK or in `proof_b` pass our checks and reach `pairing_check`;
  observed host behavior is an invocation abort (`InvokeError::Abort`
  in tests), not a clean `InvalidProof` — the abort reverts, so no
  funds move, pinned by test so a host change is noticed. A buyer who enables an off-curve G2 VK still bricks the ZK
  path for that escrow (one-shot; approve/timelock/dispute paths still
  work) — enable-time validation cannot catch it.
- **Buyer can brick or bypass their own gate.** The buyer chooses the VK
  and commitments; a buyer who enables garbage commitments (well-formed
  field elements that no code opens) makes ZK release impossible. The
  seller's recourse is the non-ZK paths (approval, timelock claim after
  the challenge window, dispute). ZK release is an acceptance shortcut,
  not the seller's only exit — by design.
- **Proving key handling.** The pk file is unencrypted. Leaking it does
  not by itself forge proofs (the code is still needed), but pk + code
  together are full release capability for every milestone; treat the
  pair like a signing key. Setup randomness must actually be discarded;
  the tool cannot prove it was.
- **No privacy beyond the code.** Escrow amounts, parties, milestone
  timing, and the fact of ZK release are all public on-chain. The proof
  hides only the acceptance secret.

## Negative controls (all assert no funds move)

Contract (`contracts/escrow/src/test.rs`): wrong-secret proof; tampered
proof elements (swapped across proofs and within a proof); replay across
milestones, escrows, and after payment (nullifier); identity/malformed
proof points; identity/off-curve/non-canonical VK points and commitments
rejected at enable; tampered-but-well-formed VK (alpha/IC replaced,
beta/gamma swapped, IC order swapped) rejects the honest proof; swapped
or duplicated commitments (wrong public inputs) reject; ZK claim before
enable/delivery, during dispute, after approval payment, out-of-range
milestone/escrow; enable on disputed/terminal escrow; off-curve G2
`proof_b` aborts without paying (pinned host behavior). Rejected attempts are followed
by honest-path success where applicable, proving failures neither brick
nor consume the milestone.

Prover (`tools/zk-prover/src/main.rs` tests): circuit/native MiMC
agreement; wrong secret/escrow/milestone witness unsatisfiable;
prove/verify with cross-milestone/escrow replay rejection; tampered
proof elements and identity proof fail; wrong/reordered/truncated/
extended public inputs fail; proof fails under a different setup's VK;
commitment binding to secret+escrow+milestone; MiMC constant shape and
permutation injectivity sample; serialization shape/infinity encoding;
randomized proofs both verify and differ.
