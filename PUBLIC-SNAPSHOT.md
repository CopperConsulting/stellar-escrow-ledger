# Public snapshot allowlist — Stellar Escrow Ledger

Snapshot = ONLY the files listed below (plus this file). Anything not listed is excluded, even if present in the working tree.

## Excluded (never publish)
- `docs/ipfs-kubo-node.md` — scrubbed 2026-12-29 (no personal name/host IPs/keys; fleet-worker generic). Local snapshot only unless owner approves publish.
- `HOSTING-DEC29.md` — internal hosting prep, local snapshot only. Internal packet/competitor notes are gitignored and not part of this snapshot.
- `target/`, `tools/zk-prover/target/`, `.stellar/`, all `__pycache__/` and `*.pyc` — build artifacts, gitignored; tracked pyc files removed from the index in this lane.
- `.git/` history and remotes — publish as a fresh snapshot/squash; local remote paths must not ship.

## Included with caveat
- `docs/stellar-demo-evidence-manifest.json` is allowlisted below (scrubbed): records CURRENT demo cut CID/sha256/bytes with pin_status STALE (not pinned; previous pinned CID kept). No pinned-current claim until re-pin + gateway verify.

## Scrub verification (this lane)
- Personal name: zero hits in allowlisted text files (the name-check test constructs its pattern at runtime).
- Non-loopback IPs / host paths / Stellar secret keys: zero hits in allowlisted text files. Loopback `127.0.0.1` in local demo code only.
- `api_key`/`secret` hits are parameter names / ZK secret variables / test dummies, no credential values.

## Media (regenerated this lane)
- `demo.mp4` = `docs/demo.mp4`, 60.0s, sha256 `ff733dfcdc06f339c6cfd22a48f10d73099a252f036c247529da28edcfe937e7`
- `docs/screenshots/01-hero.png` sha256 `6612befb81ea1b86c5a8fd8d229a1618b08e6a9b58d027c50792cb7769e8a182`
- `docs/screenshots/02-lifecycles.png` sha256 `737954a57aa43c04e696deb28d4c74eceea330ceee01c72c58a7f43410ef4c52`
- `docs/screenshots/03-contract-safety.png` sha256 `a62f18553f3b8a9620acb3368b79698182a8f40493336aa18cb10ca91153d249`
- `docs/screenshots/04-market-fit.png` sha256 `63c7f6ba7620f0b217fc964f6e331592873a5e2f9170fbf80df1a0ed8965ad4e`
- Screenshots are rendered previews mirroring `docs/index.html`, not browser captures (labeled in README).

## Test count label
- Video/screenshots/page/README/SUBMISSION label **290** = 139 escrow + 8 smart-account + 12 ZK prover + 58 frontend + 18 IPFS + 19 marketplace + 20 facilitator + 11 carrier + 5 x402-demo (131 Python). Recounted + rerun pass1, pass2 and pass4 2026-12-29. Judge page lists all 37 README transaction hashes (pass4).
- Deployed IDs labeled deployment-only: escrow CBOJUYK3TVM2TRALRX6Z32IARENUMWYCLKTXXIGATYRTJF36PL3GFQZ2, smart account CCB75GBUWBMR2A374V5BY47QH374CTPAHTXFCLQRTZRY4UMDVIY44HEM (auth unexercised). IPFS pin for current demo STALE.

## Allowlist
```
.gitignore
Cargo.lock
Cargo.toml
LICENSE
README.md
SUBMISSION-DRAFT.md
ZK-SECURITY.md
contracts/escrow/Cargo.toml
contracts/escrow/src/lib.rs
contracts/escrow/src/test.rs
contracts/escrow/test_snapshots/test/approve_after_delivery_pays_freelancer_exactly_once.1.json
contracts/escrow/test_snapshots/test/approve_after_refund_rejected_no_pay.1.json
contracts/escrow/test_snapshots/test/approve_before_any_delivery_milestone_api_rejected.1.json
contracts/escrow/test_snapshots/test/approve_before_delivery_is_rejected.1.json
contracts/escrow/test_snapshots/test/approve_milestone_out_of_bounds_not_found.1.json
contracts/escrow/test_snapshots/test/approve_nonexistent_not_found.1.json
contracts/escrow/test_snapshots/test/approve_pending_milestone_while_other_delivered_rejected.1.json
contracts/escrow/test_snapshots/test/arbitrator_cannot_dispute_not_party.1.json
contracts/escrow/test_snapshots/test/attestation_for_wrong_escrow_is_rejected.1.json
contracts/escrow/test_snapshots/test/attestation_wrong_tracking_stale_future_and_enable_rules.1.json
contracts/escrow/test_snapshots/test/attested_delivery_marks_delivered_then_approve_pays.1.json
contracts/escrow/test_snapshots/test/auth_approve_requires_client.1.json
contracts/escrow/test_snapshots/test/auth_claim_requires_freelancer.1.json
contracts/escrow/test_snapshots/test/auth_create_requires_client.1.json
contracts/escrow/test_snapshots/test/auth_deliver_requires_freelancer.1.json
contracts/escrow/test_snapshots/test/auth_dispute_requires_caller.1.json
contracts/escrow/test_snapshots/test/auth_enable_zk_requires_client.1.json
contracts/escrow/test_snapshots/test/auth_no_auth_approve_fails_then_mocked_succeeds.1.json
contracts/escrow/test_snapshots/test/auth_no_auth_create_and_deliver_fail.1.json
contracts/escrow/test_snapshots/test/auth_no_auth_refund_dispute_rule_fail.1.json
contracts/escrow/test_snapshots/test/auth_refund_requires_client.1.json
contracts/escrow/test_snapshots/test/auth_rule_requires_arbitrator_caller.1.json
contracts/escrow/test_snapshots/test/auth_zk_claim_requires_freelancer.1.json
contracts/escrow/test_snapshots/test/challenge_error_precedes_timelock_error.1.json
contracts/escrow/test_snapshots/test/challenge_window_counts_from_delivery_not_creation.1.json
contracts/escrow/test_snapshots/test/claim_after_approve_same_milestone_rejected.1.json
contracts/escrow/test_snapshots/test/claim_after_refund_rejected.1.json
contracts/escrow/test_snapshots/test/claim_blocked_before_timelock_then_succeeds_after.1.json
contracts/escrow/test_snapshots/test/claim_during_challenge_window_rejected_then_succeeds.1.json
contracts/escrow/test_snapshots/test/claim_huge_challenge_window_saturates_not_wraps.1.json
contracts/escrow/test_snapshots/test/claim_one_second_before_timelock_rejected.1.json
contracts/escrow/test_snapshots/test/claim_out_of_bounds_and_nonexistent.1.json
contracts/escrow/test_snapshots/test/claim_partial_then_approve_rest_conserves.1.json
contracts/escrow/test_snapshots/test/claim_pending_milestone_rejected.1.json
contracts/escrow/test_snapshots/test/claim_windows_independent_per_milestone.1.json
contracts/escrow/test_snapshots/test/claim_zero_windows_immediate_milestone_api.1.json
contracts/escrow/test_snapshots/test/count_zero_and_get_zk_none_on_fresh_contract.1.json
contracts/escrow/test_snapshots/test/create_exact_full_balance.1.json
contracts/escrow/test_snapshots/test/create_funds_escrow_and_moves_tokens.1.json
contracts/escrow/test_snapshots/test/create_negative_amount_rejected.1.json
contracts/escrow/test_snapshots/test/create_one_unit_escrow_full_lifecycle.1.json
contracts/escrow/test_snapshots/test/create_over_balance_traps_and_rolls_back.1.json
contracts/escrow/test_snapshots/test/create_refund_before_release_is_characterized_allowed.1.json
contracts/escrow/test_snapshots/test/create_sequential_ids_and_count.1.json
contracts/escrow/test_snapshots/test/create_stores_all_fields_exactly.1.json
contracts/escrow/test_snapshots/test/create_zero_timestamps_claim_immediate.1.json
contracts/escrow/test_snapshots/test/deliver_after_refund_rejected.1.json
contracts/escrow/test_snapshots/test/deliver_after_release_rejected.1.json
contracts/escrow/test_snapshots/test/deliver_does_not_move_funds.1.json
contracts/escrow/test_snapshots/test/deliver_milestone_out_of_bounds_not_found.1.json
contracts/escrow/test_snapshots/test/deliver_nonexistent_escrow_not_found.1.json
contracts/escrow/test_snapshots/test/deliver_out_of_order_then_approve_out_of_order.1.json
contracts/escrow/test_snapshots/test/deliver_stores_hash_and_timestamp.1.json
contracts/escrow/test_snapshots/test/deliver_twice_same_milestone_rejected_hash_unchanged.1.json
contracts/escrow/test_snapshots/test/deliver_zero_hash_characterized_allowed.1.json
contracts/escrow/test_snapshots/test/dispute_after_partial_release_locks_remainder.1.json
contracts/escrow/test_snapshots/test/dispute_after_refund_rejected.1.json
contracts/escrow/test_snapshots/test/dispute_after_release_and_without_arbitrator_rejected.1.json
contracts/escrow/test_snapshots/test/dispute_by_freelancer_before_delivery_locks.1.json
contracts/escrow/test_snapshots/test/dispute_locks_funds_and_arbitrator_split_settles.1.json
contracts/escrow/test_snapshots/test/dispute_nonexistent_not_found.1.json
contracts/escrow/test_snapshots/test/dispute_split_applies_only_to_locked_balance.1.json
contracts/escrow/test_snapshots/test/disputed_exits_all_locked_legacy_and_zk_paths.1.json
contracts/escrow/test_snapshots/test/double_dispute_rejected.1.json
contracts/escrow/test_snapshots/test/double_milestone_pay_is_rejected.1.json
contracts/escrow/test_snapshots/test/double_refund_rejected.1.json
contracts/escrow/test_snapshots/test/forged_attestation_signature_is_rejected.1.json
contracts/escrow/test_snapshots/test/invalid_inputs_are_rejected.1.json
contracts/escrow/test_snapshots/test/invalid_milestone_inputs_are_rejected.1.json
contracts/escrow/test_snapshots/test/invariant_no_double_release_all_exit_orders.1.json
contracts/escrow/test_snapshots/test/invariant_released_never_exceeds_amount_mixed_paths.1.json
contracts/escrow/test_snapshots/test/isolation_different_freelancers_paid_separately.1.json
contracts/escrow/test_snapshots/test/isolation_different_tokens_do_not_mix.1.json
contracts/escrow/test_snapshots/test/isolation_dispute_one_escrow_other_still_pays.1.json
contracts/escrow/test_snapshots/test/isolation_same_parties_many_escrows_conserve.1.json
contracts/escrow/test_snapshots/test/isolation_two_escrows_independent_status.1.json
contracts/escrow/test_snapshots/test/legacy_approve_picks_earliest_delivered.1.json
contracts/escrow/test_snapshots/test/legacy_claim_picks_earliest_delivered.1.json
contracts/escrow/test_snapshots/test/legacy_deliver_picks_earliest_pending.1.json
contracts/escrow/test_snapshots/test/milestone_client_equals_freelancer_rejected.1.json
contracts/escrow/test_snapshots/test/milestone_create_stores_arbitrator_and_windows.1.json
contracts/escrow/test_snapshots/test/milestone_negative_amount_any_position_rejected.1.json
contracts/escrow/test_snapshots/test/milestone_partial_release_pays_in_stages.1.json
contracts/escrow/test_snapshots/test/milestone_sum_overflow_rejected_before_transfer.1.json
contracts/escrow/test_snapshots/test/milestone_ten_stages_sum_and_pay.1.json
contracts/escrow/test_snapshots/test/non_arbitrator_ruling_is_rejected.1.json
contracts/escrow/test_snapshots/test/partial_approve_status_and_released_accumulate.1.json
contracts/escrow/test_snapshots/test/prop_claim_boundary_table.1.json
contracts/escrow/test_snapshots/test/prop_invalid_bps_seeded_always_rejected.1.json
contracts/escrow/test_snapshots/test/prop_milestone_sum_seeded_12_escrows.1.json
contracts/escrow/test_snapshots/test/prop_split_conservation_seeded_40_cases.1.json
contracts/escrow/test_snapshots/test/refund_after_claim_partial_returns_remainder_only.1.json
contracts/escrow/test_snapshots/test/refund_after_delivery_is_rejected.1.json
contracts/escrow/test_snapshots/test/refund_after_full_release_rejected.1.json
contracts/escrow/test_snapshots/test/refund_after_settled_rejected.1.json
contracts/escrow/test_snapshots/test/refund_at_exact_deadline_milestone_api.1.json
contracts/escrow/test_snapshots/test/refund_blocked_by_any_delivered_milestone.1.json
contracts/escrow/test_snapshots/test/refund_blocked_early_then_succeeds_without_delivery.1.json
contracts/escrow/test_snapshots/test/refund_early_after_partial_paid_rejected_then_succeeds.1.json
contracts/escrow/test_snapshots/test/refund_milestone_escrow_none_delivered_full_amount.1.json
contracts/escrow/test_snapshots/test/refund_nonexistent_not_found.1.json
contracts/escrow/test_snapshots/test/refund_one_second_early_rejected.1.json
contracts/escrow/test_snapshots/test/refund_returns_only_unreleased_balance_after_partial.1.json
contracts/escrow/test_snapshots/test/replayed_attestation_is_rejected.1.json
contracts/escrow/test_snapshots/test/rule_3333_bps_exact_floor_math.1.json
contracts/escrow/test_snapshots/test/rule_before_dispute_rejected.1.json
contracts/escrow/test_snapshots/test/rule_legacy_escrow_no_arbitrator.1.json
contracts/escrow/test_snapshots/test/rule_max_u32_bps_rejected_still_disputed.1.json
contracts/escrow/test_snapshots/test/rule_nonexistent_not_found.1.json
contracts/escrow/test_snapshots/test/rule_one_bp_dust_to_client.1.json
contracts/escrow/test_snapshots/test/rule_rounding_dust_goes_to_client.1.json
contracts/escrow/test_snapshots/test/rule_zero_bps_all_to_client.1.json
contracts/escrow/test_snapshots/test/split_over_one_hundred_percent_is_rejected.1.json
contracts/escrow/test_snapshots/test/terminal_refunded_all_exits_locked.1.json
contracts/escrow/test_snapshots/test/terminal_released_all_exits_locked.1.json
contracts/escrow/test_snapshots/test/terminal_settled_all_exits_locked.1.json
contracts/escrow/test_snapshots/test/zk_claim_bypasses_timelock_and_challenge_by_design.1.json
contracts/escrow/test_snapshots/test/zk_claim_out_of_bounds_and_nonexistent.1.json
contracts/escrow/test_snapshots/test/zk_claim_rejects_identity_and_malformed_proof_points.1.json
contracts/escrow/test_snapshots/test/zk_claim_requires_enablement_and_delivery.1.json
contracts/escrow/test_snapshots/test/zk_enable_after_release_rejected.1.json
contracts/escrow/test_snapshots/test/zk_enable_ic_too_long_and_commitments_too_many_rejected.1.json
contracts/escrow/test_snapshots/test/zk_enable_is_one_shot_and_validates_key_shape.1.json
contracts/escrow/test_snapshots/test/zk_enable_nonexistent_not_found.1.json
contracts/escrow/test_snapshots/test/zk_enable_rejected_on_disputed_and_terminal_escrows.1.json
contracts/escrow/test_snapshots/test/zk_enable_rejected_on_disputed_and_terminal_escrows.2.json
contracts/escrow/test_snapshots/test/zk_enable_rejects_identity_vk_points.1.json
contracts/escrow/test_snapshots/test/zk_enable_rejects_noncanonical_g2_and_commitments.1.json
contracts/escrow/test_snapshots/test/zk_enable_rejects_off_curve_and_noncanonical_g1.1.json
contracts/escrow/test_snapshots/test/zk_enable_while_disputed_rejected.1.json
contracts/escrow/test_snapshots/test/zk_get_zk_none_then_some_with_exact_shape.1.json
contracts/escrow/test_snapshots/test/zk_off_curve_g2_proof_b_rejected_without_paying.1.json
contracts/escrow/test_snapshots/test/zk_proof_cannot_replay_across_milestones_or_escrows.1.json
contracts/escrow/test_snapshots/test/zk_proof_elements_swapped_across_proofs_are_rejected.1.json
contracts/escrow/test_snapshots/test/zk_proof_releases_each_milestone_without_revealing_secret.1.json
contracts/escrow/test_snapshots/test/zk_spent_proof_nullifier_and_state_gates.1.json
contracts/escrow/test_snapshots/test/zk_spent_proof_nullifier_and_state_gates.2.json
contracts/escrow/test_snapshots/test/zk_tampered_proof_a_swapped_rejected.1.json
contracts/escrow/test_snapshots/test/zk_tampered_vk_rejects_valid_proof.1.json
contracts/escrow/test_snapshots/test/zk_tampered_vk_rejects_valid_proof.2.json
contracts/escrow/test_snapshots/test/zk_tampered_vk_rejects_valid_proof.3.json
contracts/escrow/test_snapshots/test/zk_tampered_vk_rejects_valid_proof.4.json
contracts/escrow/test_snapshots/test/zk_tampered_vk_rejects_valid_proof.5.json
contracts/escrow/test_snapshots/test/zk_wrong_public_inputs_are_rejected.1.json
contracts/escrow/test_snapshots/test/zk_wrong_public_inputs_are_rejected.2.json
contracts/escrow/test_snapshots/test/zk_wrong_secret_and_tampered_proofs_are_rejected.1.json
contracts/smart-account/Cargo.toml
contracts/smart-account/src/lib.rs
contracts/smart-account/src/test.rs
contracts/smart-account/test_snapshots/test/expired_session_is_rejected_owner_still_works.1.json
contracts/smart-account/test_snapshots/test/owner_authorizes_any_contract_call.1.json
contracts/smart-account/test_snapshots/test/owner_rotates_session_old_key_dies_new_key_works.1.json
contracts/smart-account/test_snapshots/test/session_authorizes_scoped_approve_and_counts_uses.1.json
contracts/smart-account/test_snapshots/test/session_scope_denies_wrong_fn_wrong_contract_and_deployment.1.json
contracts/smart-account/test_snapshots/test/unauthorized_signer_is_rejected_as_owner_and_as_session.1.json
demo.mp4
demo/carrier_adapter.py
demo/ipfs_evidence.py
demo/marketplace/README.md
demo/marketplace/checkout.py
demo/marketplace/index.html
demo/marketplace/test_checkout.py
demo/x402-facilitator/README.md
demo/x402-facilitator/facilitator.py
demo/x402-facilitator/tests/test_facilitator.py
demo/x402_demo.py
docs/.nojekyll
docs/delivery-attestation.md
docs/demo.mp4
docs/index.html
docs/screenshots/01-hero.png
docs/screenshots/02-lifecycles.png
docs/screenshots/03-contract-safety.png
docs/screenshots/04-market-fit.png
docs/smart-account.md
scripts/demo.sh
scripts/make_demo_video.py
scripts/render_surface.py
scripts/zk_demo.py
tests/test_frontend.py
tests/test_ipfs.py
tools/zk-prover/Cargo.lock
tools/zk-prover/Cargo.toml
tools/zk-prover/src/main.rs
PUBLIC-SNAPSHOT.md
scripts/run_python_tests.py
demo/test_x402_demo.py
demo/test_carrier_adapter.py
contracts/smart-account/test_snapshots/test/bundled_approvals_each_consume_a_use.1.json
contracts/smart-account/test_snapshots/test/bundle_exceeding_remaining_uses_rejected_whole.1.json
docs/stellar-demo-evidence-manifest.json
```
