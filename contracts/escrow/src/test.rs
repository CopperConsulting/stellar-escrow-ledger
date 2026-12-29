#![cfg(test)]
use super::*;
use soroban_sdk::{
    testutils::{Address as _, Ledger},
    token, Address, BytesN, Env,
};

struct Fixture {
    env: Env,
    client: Address,
    freelancer: Address,
    token: Address,
    contract: Address,
}

fn setup() -> Fixture {
    let env = Env::default();
    env.mock_all_auths();
    let client = Address::generate(&env);
    let freelancer = Address::generate(&env);
    let issuer = Address::generate(&env);
    let sac = env.register_stellar_asset_contract_v2(issuer.clone());
    let token = sac.address();
    token::StellarAssetClient::new(&env, &token).mint(&client, &10_000);
    let contract = env.register(EscrowLedger, ());
    Fixture {
        env,
        client,
        freelancer,
        token,
        contract,
    }
}

fn balance(f: &Fixture, who: &Address) -> i128 {
    token::Client::new(&f.env, &f.token).balance(who)
}

fn funded(f: &Fixture) -> u64 {
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    // release_after = t+100, refund_after = t+200 (ledger starts at 0)
    c.create(&f.client, &f.freelancer, &f.token, &1_000, &100, &200)
}

#[test]
fn create_funds_escrow_and_moves_tokens() {
    let f = setup();
    let id = funded(&f);
    assert_eq!(id, 0);
    assert_eq!(balance(&f, &f.client), 9_000);
    assert_eq!(balance(&f, &f.contract), 1_000);
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    assert_eq!(c.count(), 1);
    assert_eq!(c.get(&id).status, Status::Funded);
}

#[test]
fn approve_after_delivery_pays_freelancer_exactly_once() {
    let f = setup();
    let id = funded(&f);
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    c.deliver(&id, &BytesN::from_array(&f.env, &[7u8; 32]));
    c.approve(&id);
    assert_eq!(balance(&f, &f.freelancer), 1_000);
    assert_eq!(balance(&f, &f.contract), 0);
    assert_eq!(c.get(&id).status, Status::Released);
    // Negative control: a second approve must fail, not double-pay.
    assert_eq!(c.try_approve(&id), Err(Ok(Error::InvalidState)));
    assert_eq!(balance(&f, &f.freelancer), 1_000);
}

#[test]
fn approve_before_delivery_is_rejected() {
    let f = setup();
    let id = funded(&f);
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    assert_eq!(c.try_approve(&id), Err(Ok(Error::InvalidState)));
    assert_eq!(balance(&f, &f.freelancer), 0);
}

#[test]
fn claim_blocked_before_timelock_then_succeeds_after() {
    let f = setup();
    let id = funded(&f);
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    c.deliver(&id, &BytesN::from_array(&f.env, &[9u8; 32]));
    // Negative control: t=0 < release_after=100.
    assert_eq!(c.try_claim(&id), Err(Ok(Error::TimelockNotReached)));
    assert_eq!(balance(&f, &f.freelancer), 0);
    f.env.ledger().set_timestamp(100);
    c.claim(&id);
    assert_eq!(balance(&f, &f.freelancer), 1_000);
    assert_eq!(c.get(&id).status, Status::Released);
}

#[test]
fn refund_blocked_early_then_succeeds_without_delivery() {
    let f = setup();
    let id = funded(&f);
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    assert_eq!(c.try_refund(&id), Err(Ok(Error::RefundNotAvailable)));
    f.env.ledger().set_timestamp(200);
    c.refund(&id);
    assert_eq!(balance(&f, &f.client), 10_000);
    assert_eq!(c.get(&id).status, Status::Refunded);
}

#[test]
fn refund_after_delivery_is_rejected() {
    let f = setup();
    let id = funded(&f);
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    c.deliver(&id, &BytesN::from_array(&f.env, &[3u8; 32]));
    f.env.ledger().set_timestamp(10_000);
    // Evidence exists: client cannot claw back; timelock claim is the path.
    assert_eq!(c.try_refund(&id), Err(Ok(Error::InvalidState)));
    c.claim(&id);
    assert_eq!(balance(&f, &f.freelancer), 1_000);
}

#[test]
fn invalid_inputs_are_rejected() {
    let f = setup();
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    assert_eq!(
        c.try_create(&f.client, &f.freelancer, &f.token, &0, &100, &200),
        Err(Ok(Error::InvalidAmount))
    );
    assert_eq!(
        c.try_create(&f.client, &f.client, &f.token, &100, &100, &200),
        Err(Ok(Error::SameParty))
    );
    assert_eq!(c.try_get(&999), Err(Ok(Error::NotFound)));
    assert_eq!(balance(&f, &f.client), 10_000);
}

// ---- Milestones, dispute/arbitration, optimistic challenge window ----

fn milestone_escrow(
    f: &Fixture,
    arbitrator: &Address,
    amounts: &[i128],
    release_after: u64,
    refund_after: u64,
    challenge_window: u64,
) -> u64 {
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    let mut vec = soroban_sdk::Vec::new(&f.env);
    for amount in amounts {
        vec.push_back(*amount);
    }
    c.create_milestone_escrow(
        &f.client,
        &f.freelancer,
        arbitrator,
        &f.token,
        &vec,
        &release_after,
        &refund_after,
        &challenge_window,
    )
}

#[test]
fn milestone_partial_release_pays_in_stages() {
    let f = setup();
    let arbitrator = Address::generate(&f.env);
    let id = milestone_escrow(&f, &arbitrator, &[600, 400], 100, 200, 50);
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    assert_eq!(balance(&f, &f.contract), 1_000);
    // Stage 1: deliver + approve pays only milestone 0.
    c.deliver_milestone(&id, &0, &BytesN::from_array(&f.env, &[1u8; 32]));
    c.approve_milestone(&id, &0);
    assert_eq!(balance(&f, &f.freelancer), 600);
    assert_eq!(balance(&f, &f.contract), 400);
    let escrow = c.get(&id);
    assert_eq!(escrow.status, Status::Delivered);
    assert_eq!(escrow.released_amount, 600);
    assert_eq!(c.get_milestone(&id, &0).status, MilestoneStatus::Paid);
    assert_eq!(c.get_milestone(&id, &1).status, MilestoneStatus::Pending);
    // Stage 2 completes the escrow.
    c.deliver_milestone(&id, &1, &BytesN::from_array(&f.env, &[2u8; 32]));
    c.approve_milestone(&id, &1);
    assert_eq!(balance(&f, &f.freelancer), 1_000);
    assert_eq!(balance(&f, &f.contract), 0);
    assert_eq!(c.get(&id).status, Status::Released);
}

#[test]
fn double_milestone_pay_is_rejected() {
    let f = setup();
    let arbitrator = Address::generate(&f.env);
    let id = milestone_escrow(&f, &arbitrator, &[600, 400], 0, 200, 0);
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    c.deliver_milestone(&id, &0, &BytesN::from_array(&f.env, &[1u8; 32]));
    c.approve_milestone(&id, &0);
    // Negative controls: neither re-approve nor claim can pay it twice.
    assert_eq!(
        c.try_approve_milestone(&id, &0),
        Err(Ok(Error::InvalidState))
    );
    assert_eq!(c.try_claim_milestone(&id, &0), Err(Ok(Error::InvalidState)));
    assert_eq!(balance(&f, &f.freelancer), 600);
    assert_eq!(balance(&f, &f.contract), 400);
}

#[test]
fn dispute_locks_funds_and_arbitrator_split_settles() {
    let f = setup();
    let arbitrator = Address::generate(&f.env);
    let id = milestone_escrow(&f, &arbitrator, &[1_000], 0, 200, 100);
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    c.deliver_milestone(&id, &0, &BytesN::from_array(&f.env, &[5u8; 32]));
    // Client challenges inside the optimistic window.
    c.dispute(&id, &f.client);
    assert_eq!(c.get(&id).status, Status::Disputed);
    // Negative controls: every non-arbitrator exit is locked.
    f.env.ledger().set_timestamp(10_000);
    assert_eq!(
        c.try_approve_milestone(&id, &0),
        Err(Ok(Error::InvalidState))
    );
    assert_eq!(c.try_claim_milestone(&id, &0), Err(Ok(Error::InvalidState)));
    assert_eq!(c.try_refund(&id), Err(Ok(Error::InvalidState)));
    assert_eq!(
        c.try_deliver_milestone(&id, &0, &BytesN::from_array(&f.env, &[6u8; 32])),
        Err(Ok(Error::InvalidState))
    );
    assert_eq!(balance(&f, &f.contract), 1_000);
    // Arbitrator rules 70% freelancer / 30% client.
    c.rule(&id, &arbitrator, &7_000);
    assert_eq!(balance(&f, &f.freelancer), 700);
    assert_eq!(balance(&f, &f.client), 9_300);
    assert_eq!(balance(&f, &f.contract), 0);
    assert_eq!(c.get(&id).status, Status::Settled);
    // Terminal: no second ruling, no late dispute.
    assert_eq!(
        c.try_rule(&id, &arbitrator, &5_000),
        Err(Ok(Error::InvalidState))
    );
    assert_eq!(c.try_dispute(&id, &f.client), Err(Ok(Error::InvalidState)));
}

#[test]
fn dispute_split_applies_only_to_locked_balance() {
    let f = setup();
    let arbitrator = Address::generate(&f.env);
    let id = milestone_escrow(&f, &arbitrator, &[500, 500], 0, 200, 0);
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    c.deliver_milestone(&id, &0, &BytesN::from_array(&f.env, &[1u8; 32]));
    c.approve_milestone(&id, &0);
    assert_eq!(balance(&f, &f.freelancer), 500);
    // Dispute over the remaining 500 only; 50/50 ruling.
    c.dispute(&id, &f.freelancer);
    c.rule(&id, &arbitrator, &5_000);
    assert_eq!(balance(&f, &f.freelancer), 750);
    assert_eq!(balance(&f, &f.client), 9_250);
    assert_eq!(balance(&f, &f.contract), 0);
    assert_eq!(c.get(&id).status, Status::Settled);
}

#[test]
fn dispute_after_release_and_without_arbitrator_rejected() {
    let f = setup();
    let arbitrator = Address::generate(&f.env);
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    // Fully released escrow cannot be disputed after the fact.
    let id = milestone_escrow(&f, &arbitrator, &[100], 0, 200, 0);
    c.deliver_milestone(&id, &0, &BytesN::from_array(&f.env, &[1u8; 32]));
    c.approve_milestone(&id, &0);
    assert_eq!(c.get(&id).status, Status::Released);
    assert_eq!(c.try_dispute(&id, &f.client), Err(Ok(Error::InvalidState)));
    // Legacy escrows name no arbitrator: dispute path is disabled.
    let legacy = funded(&f);
    assert_eq!(
        c.try_dispute(&legacy, &f.client),
        Err(Ok(Error::NoArbitrator))
    );
    // A stranger cannot dispute someone else's escrow.
    let id2 = milestone_escrow(&f, &arbitrator, &[100], 0, 200, 0);
    let stranger = Address::generate(&f.env);
    assert_eq!(c.try_dispute(&id2, &stranger), Err(Ok(Error::NotParty)));
}

#[test]
fn non_arbitrator_ruling_is_rejected() {
    let f = setup();
    let arbitrator = Address::generate(&f.env);
    let id = milestone_escrow(&f, &arbitrator, &[1_000], 0, 200, 0);
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    c.dispute(&id, &f.client);
    // Negative controls: neither party (nor a stranger) can rule.
    assert_eq!(
        c.try_rule(&id, &f.client, &0),
        Err(Ok(Error::NotArbitrator))
    );
    assert_eq!(
        c.try_rule(&id, &f.freelancer, &10_000),
        Err(Ok(Error::NotArbitrator))
    );
    let stranger = Address::generate(&f.env);
    assert_eq!(
        c.try_rule(&id, &stranger, &5_000),
        Err(Ok(Error::NotArbitrator))
    );
    assert_eq!(balance(&f, &f.contract), 1_000);
    assert_eq!(c.get(&id).status, Status::Disputed);
}

#[test]
fn split_over_one_hundred_percent_is_rejected() {
    let f = setup();
    let arbitrator = Address::generate(&f.env);
    let id = milestone_escrow(&f, &arbitrator, &[1_000], 0, 200, 0);
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    c.dispute(&id, &f.freelancer);
    // Negative control: 10001 bps > 100% must not settle or move funds.
    assert_eq!(
        c.try_rule(&id, &arbitrator, &10_001),
        Err(Ok(Error::InvalidSplit))
    );
    assert_eq!(balance(&f, &f.contract), 1_000);
    assert_eq!(c.get(&id).status, Status::Disputed);
    // Boundary: exactly 100% is valid.
    c.rule(&id, &arbitrator, &10_000);
    assert_eq!(balance(&f, &f.freelancer), 1_000);
    assert_eq!(c.get(&id).status, Status::Settled);
}

#[test]
fn claim_during_challenge_window_rejected_then_succeeds() {
    let f = setup();
    let arbitrator = Address::generate(&f.env);
    // Timelock already passed (release_after=0); only the optimistic
    // challenge window (100s from delivery) gates the claim.
    let id = milestone_escrow(&f, &arbitrator, &[1_000], 0, 10_000, 100);
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    c.deliver_milestone(&id, &0, &BytesN::from_array(&f.env, &[8u8; 32]));
    // Negative control: claim inside the window reverts, funds stay locked.
    f.env.ledger().set_timestamp(99);
    assert_eq!(
        c.try_claim_milestone(&id, &0),
        Err(Ok(Error::ChallengeWindowOpen))
    );
    assert_eq!(balance(&f, &f.freelancer), 0);
    // Unchallenged after the window: optimistic release succeeds.
    f.env.ledger().set_timestamp(100);
    c.claim_milestone(&id, &0);
    assert_eq!(balance(&f, &f.freelancer), 1_000);
    assert_eq!(c.get(&id).status, Status::Released);
}

#[test]
fn refund_returns_only_unreleased_balance_after_partial() {
    let f = setup();
    let arbitrator = Address::generate(&f.env);
    let id = milestone_escrow(&f, &arbitrator, &[500, 500], 0, 200, 0);
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    c.deliver_milestone(&id, &0, &BytesN::from_array(&f.env, &[1u8; 32]));
    c.approve_milestone(&id, &0);
    // Milestone 1 never delivered; after the deadline the client reclaims
    // only the locked 500, the paid 500 stays with the freelancer.
    f.env.ledger().set_timestamp(200);
    c.refund(&id);
    assert_eq!(balance(&f, &f.freelancer), 500);
    assert_eq!(balance(&f, &f.client), 9_500);
    assert_eq!(balance(&f, &f.contract), 0);
    assert_eq!(c.get(&id).status, Status::Refunded);
}

#[test]
fn invalid_milestone_inputs_are_rejected() {
    let f = setup();
    let arbitrator = Address::generate(&f.env);
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    let empty = soroban_sdk::Vec::new(&f.env);
    assert_eq!(
        c.try_create_milestone_escrow(
            &f.client,
            &f.freelancer,
            &arbitrator,
            &f.token,
            &empty,
            &0,
            &200,
            &0
        ),
        Err(Ok(Error::InvalidMilestones))
    );
    let mut zero = soroban_sdk::Vec::new(&f.env);
    zero.push_back(500);
    zero.push_back(0);
    assert_eq!(
        c.try_create_milestone_escrow(
            &f.client,
            &f.freelancer,
            &arbitrator,
            &f.token,
            &zero,
            &0,
            &200,
            &0
        ),
        Err(Ok(Error::InvalidAmount))
    );
    // Arbitrator must be a neutral third party, not client or freelancer.
    let mut one = soroban_sdk::Vec::new(&f.env);
    one.push_back(100);
    assert_eq!(
        c.try_create_milestone_escrow(
            &f.client,
            &f.freelancer,
            &f.client,
            &f.token,
            &one,
            &0,
            &200,
            &0
        ),
        Err(Ok(Error::SameParty))
    );
    assert_eq!(
        c.try_create_milestone_escrow(
            &f.client,
            &f.freelancer,
            &f.freelancer,
            &f.token,
            &one,
            &0,
            &200,
            &0
        ),
        Err(Ok(Error::SameParty))
    );
    assert_eq!(balance(&f, &f.client), 10_000);
    assert_eq!(c.count(), 0);
}

// ---------------------------------------------------------- ZK acceptance
// Test vector generated by `tools/zk-prover gen-test-vector` (deterministic
// seed 20261228, published test-only acceptance code, escrow id 0,
// milestones 0 and 1). Regenerate with that command; do not hand-edit.

const ZK_VK_ALPHA: &str = "05aeee67221f2e701170aef0cbb828cf0a8c37d58808845ac161272bdc93fa24164d0b5474064b2146351a07a0c5e75bd456ffe6b9fa6f5dae73d5d93827371b";
const ZK_VK_BETA: &str = "27482ab9539527ce7df1b8917d4caff348bc24c8f06fe56079e3006ae9813b7b192133a692044f28598afcb3d76be1bea9f0ced999d9a547d32c3a7a08dd70c60a0e2b8e7f239df9dda5744327c2349ba0536dd10c716f0a67eb68278a25d5100df4da9437702232c26ca0d0d452a6f3714065df091fcd7b82ff7b2f5690f993";
const ZK_VK_GAMMA: &str = "04477022874430e16a7c0722e3c4428e11b83da61171934cc28bf0455ac540580fe8cfb23b1e84d563283d44facfba0601074aa2df397f9c45e96b754e59be4b30453f6b632121da7dea9cee5f3c07fb6c7884a832d510cc30c0f59b3e6badf61c5d245adf994b08cbd48c27f6cf9c90e532c8d1d5bb325fa61dcab788736184";
const ZK_VK_DELTA: &str = "176b4304cd9673de445b1e6dc3f80d5feafedbebdcdf2fc912ca0af81f519243269bf6ad2789e935d7934df35550e67b941b75a15fa4595b872b5baaca283e261eb7d28594f9a193bac7492153d1b8790f166aefb7d9c17db7a7f5dbce0d281e1d4da44def3c204233416a7b6ed02a5e56210d4cf7e808b7171b9b30612b5256";
const ZK_VK_IC0: &str = "1ee6dc720719fefd833d50961d7c15fb762c27148be979d7de311076e7255c2401044c3b34a568e229cb0885d6643edcf42a95f6334c6b890e8ff8f71e2846d3";
const ZK_VK_IC1: &str = "0da665fc2ea36f70f2ab30e7766ead9357d127d8e7c3db7cafcbf179bf055e3225ec1987bee57e055987dafaf3b373f5a1ef58d6b5eea268b7704206bd290275";
const ZK_VK_IC2: &str = "2664d4451b9c9a98b39680b3ff41c1dd3c572b461a52c1edbd616a7fdca3815711cc5513d57e75263e792cc396ac0202a0d5ea13cad7b15a9f2d4879980e8f94";
const ZK_VK_IC3: &str = "28b837e3f8343fe7a75bd79491862352e36e3f2399c86c32537b8cfe62b5aefa19f3d4098331bc678a7c3b489ca6352c84aed8e16d2a2bc2781ac480b8ac24a6";
const ZK_COMMITMENT0: &str = "1ba5a55ce5ced859ec15c9023286fe128a643805282c67fc2a3162e9fafb7b20";
const ZK_COMMITMENT1: &str = "0514cc6db1fbfdde63987a3c5956b2f9594084e0a76dc23cf92f7b8420d72cbb";
const ZK_PROOF0_A: &str = "2da846ecb9f4c802d1d8698b81513b04ea0be99cf7e3e045714499f936720e150c446d4825fe0b06f6032d85efe06088ce731e81cf4fc907fa5e59ae8eaf3a49";
const ZK_PROOF0_B: &str = "1fadb0950fb94f95670a7ca9c90493f8ad2a3482ce7e11b26beba787bb8c10df19d04bb9b01cbabd0d2a40adb167e369ea6d811301aac33b3c4d67c28f05d278097d6a4c07e0b754e1f55b55d94305dc83ba6eeb92676c69368f2871565f743c0e839ef711a4bfc2bb5f1e9e9e7c2bb941791c1d35ffbc6309c5d5cbc379e5ea";
const ZK_PROOF0_C: &str = "1f7a9f9b003f382aae375e220ed0c4546c9e24f76c44d39191b28d503c6aa97b19061893e845750eaa6b7944ecdd7a15f36b9f56c64fef24362706a011358b6b";
const ZK_PROOF1_A: &str = "10104b934d0d1b3b27d926a953e2af90449120f9f35c0d50059865122246ec33137f87d9443f46dae656dd718d72302099729289c9df8965432a48a1a14818e2";
const ZK_PROOF1_B: &str = "2ecf061f869388d976ac8705ad4c9d3e77b59cc139dac028fc0f92fa00fee64d2937517519b24b228b6c3b243fc5068dcb569d0741a2f35137d0b44a49c90ff024ebcd72c78d5165aca0d47d6bcdfb64d9a22e35129f57c9480aad7a078212ab22dfa3600a2b0c6bebc5c45908da8daf475f0e9f334e277cb220a3d789a6c1eb";
const ZK_PROOF1_C: &str = "2b182f398d430b552fc4dbee46d5e52efbc64f8803e491994a4f0e33d03ec25c1e9f370e92ec5c21d8d689c08bc6221c9db3d53be44d2e8432745f496095ee7a";
const ZK_PROOF_WRONG_SECRET_A: &str = "2db97c0db218c12f37b9b84501876ea913d3f34e115d000fcebd6a643b21aff700e961840f490433a3278909e81203b6acd7a6b6762109b2785b2f4b9bce1a7f";
const ZK_PROOF_WRONG_SECRET_B: &str = "03eb794c1235b59eeaeb9f27ff153ff24ab105b6c630e5af8a55ad1e7eae68932899bf15a327ed791364eea45541425408239fb9348a1299e25346034c34f8e12689cb06f0d717979f9769d314fefda1010a77430a1f6083bd6205844bb304050c6e3d2049f2b35faf8f83ca168e08cc0e48b922b8f042503ca0d52635ec46f3";
const ZK_PROOF_WRONG_SECRET_C: &str = "303b03ac3a0d0138571e28590221965a257ee3eb7646973415464b95bfa2ed0b10f717155b7da5b2b47f5b2ce49e21b21ed44245420c86854b360baa68960bb1";

fn hex_bytes<const N: usize>(env: &Env, hex: &str) -> BytesN<N> {
    assert_eq!(hex.len(), N * 2);
    let mut out = [0u8; N];
    for i in 0..N {
        out[i] = u8::from_str_radix(&hex[i * 2..i * 2 + 2], 16).unwrap();
    }
    BytesN::from_array(env, &out)
}

fn zk_vk_ic(env: &Env) -> soroban_sdk::Vec<BytesN<64>> {
    soroban_sdk::vec![
        env,
        hex_bytes(env, ZK_VK_IC0),
        hex_bytes(env, ZK_VK_IC1),
        hex_bytes(env, ZK_VK_IC2),
        hex_bytes(env, ZK_VK_IC3),
    ]
}

fn zk_commitments(env: &Env) -> soroban_sdk::Vec<BytesN<32>> {
    soroban_sdk::vec![
        env,
        hex_bytes(env, ZK_COMMITMENT0),
        hex_bytes(env, ZK_COMMITMENT1),
    ]
}

/// Two-milestone escrow (600 + 400) as escrow id 0, matching the vector.
fn zk_funded(f: &Fixture) -> u64 {
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    let arbitrator = Address::generate(&f.env);
    c.create_milestone_escrow(
        &f.client,
        &f.freelancer,
        &arbitrator,
        &f.token,
        &soroban_sdk::vec![&f.env, 600i128, 400],
        &100,
        &200,
        &0,
    )
}

fn zk_enable(f: &Fixture, id: u64) {
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    c.enable_zk_release(
        &id,
        &hex_bytes(&f.env, ZK_VK_ALPHA),
        &hex_bytes(&f.env, ZK_VK_BETA),
        &hex_bytes(&f.env, ZK_VK_GAMMA),
        &hex_bytes(&f.env, ZK_VK_DELTA),
        &zk_vk_ic(&f.env),
        &zk_commitments(&f.env),
    );
}

#[test]
fn zk_proof_releases_each_milestone_without_revealing_secret() {
    let f = setup();
    let id = zk_funded(&f);
    assert_eq!(id, 0);
    zk_enable(&f, id);
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    c.deliver_milestone(&id, &0, &BytesN::from_array(&f.env, &[1u8; 32]));
    c.claim_with_zk_proof(
        &id,
        &0,
        &hex_bytes(&f.env, ZK_PROOF0_A),
        &hex_bytes(&f.env, ZK_PROOF0_B),
        &hex_bytes(&f.env, ZK_PROOF0_C),
    );
    assert_eq!(balance(&f, &f.freelancer), 600);
    assert_eq!(c.get(&id).released_amount, 600);
    c.deliver_milestone(&id, &1, &BytesN::from_array(&f.env, &[2u8; 32]));
    c.claim_with_zk_proof(
        &id,
        &1,
        &hex_bytes(&f.env, ZK_PROOF1_A),
        &hex_bytes(&f.env, ZK_PROOF1_B),
        &hex_bytes(&f.env, ZK_PROOF1_C),
    );
    assert_eq!(balance(&f, &f.freelancer), 1_000);
    assert_eq!(balance(&f, &f.contract), 0);
    assert_eq!(c.get(&id).status, Status::Released);
    // Negative control: replaying the same proof after payment fails.
    assert_eq!(
        c.try_claim_with_zk_proof(
            &id,
            &1,
            &hex_bytes(&f.env, ZK_PROOF1_A),
            &hex_bytes(&f.env, ZK_PROOF1_B),
            &hex_bytes(&f.env, ZK_PROOF1_C),
        ),
        Err(Ok(Error::InvalidState))
    );
    assert_eq!(balance(&f, &f.freelancer), 1_000);
}

#[test]
fn zk_wrong_secret_and_tampered_proofs_are_rejected() {
    let f = setup();
    let id = zk_funded(&f);
    zk_enable(&f, id);
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    c.deliver_milestone(&id, &0, &BytesN::from_array(&f.env, &[1u8; 32]));
    // Proof generated from the wrong acceptance secret.
    assert_eq!(
        c.try_claim_with_zk_proof(
            &id,
            &0,
            &hex_bytes(&f.env, ZK_PROOF_WRONG_SECRET_A),
            &hex_bytes(&f.env, ZK_PROOF_WRONG_SECRET_B),
            &hex_bytes(&f.env, ZK_PROOF_WRONG_SECRET_C),
        ),
        Err(Ok(Error::InvalidProof))
    );
    // Tampered proof: valid points, but C swapped in from another proof.
    assert_eq!(
        c.try_claim_with_zk_proof(
            &id,
            &0,
            &hex_bytes(&f.env, ZK_PROOF0_A),
            &hex_bytes(&f.env, ZK_PROOF0_B),
            &hex_bytes(&f.env, ZK_PROOF1_C),
        ),
        Err(Ok(Error::InvalidProof))
    );
    assert_eq!(balance(&f, &f.freelancer), 0);
    assert_eq!(balance(&f, &f.contract), 1_000);
}

#[test]
fn zk_proof_cannot_replay_across_milestones_or_escrows() {
    let f = setup();
    let id = zk_funded(&f);
    zk_enable(&f, id);
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    // Milestone 0's proof presented for milestone 1.
    c.deliver_milestone(&id, &1, &BytesN::from_array(&f.env, &[2u8; 32]));
    assert_eq!(
        c.try_claim_with_zk_proof(
            &id,
            &1,
            &hex_bytes(&f.env, ZK_PROOF0_A),
            &hex_bytes(&f.env, ZK_PROOF0_B),
            &hex_bytes(&f.env, ZK_PROOF0_C),
        ),
        Err(Ok(Error::InvalidProof))
    );
    // Same verifying key + commitments enabled on a second escrow (id 1):
    // the escrow-id public input no longer matches the proof.
    let id2 = zk_funded(&f);
    assert_eq!(id2, 1);
    zk_enable(&f, id2);
    c.deliver_milestone(&id2, &0, &BytesN::from_array(&f.env, &[3u8; 32]));
    assert_eq!(
        c.try_claim_with_zk_proof(
            &id2,
            &0,
            &hex_bytes(&f.env, ZK_PROOF0_A),
            &hex_bytes(&f.env, ZK_PROOF0_B),
            &hex_bytes(&f.env, ZK_PROOF0_C),
        ),
        Err(Ok(Error::InvalidProof))
    );
    assert_eq!(balance(&f, &f.freelancer), 0);
}

#[test]
fn zk_claim_requires_enablement_and_delivery() {
    let f = setup();
    let id = zk_funded(&f);
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    c.deliver_milestone(&id, &0, &BytesN::from_array(&f.env, &[1u8; 32]));
    // Not enabled yet.
    assert_eq!(
        c.try_claim_with_zk_proof(
            &id,
            &0,
            &hex_bytes(&f.env, ZK_PROOF0_A),
            &hex_bytes(&f.env, ZK_PROOF0_B),
            &hex_bytes(&f.env, ZK_PROOF0_C),
        ),
        Err(Ok(Error::ZkNotEnabled))
    );
    zk_enable(&f, id);
    // Milestone 1 not delivered yet: even its valid proof cannot pay.
    assert_eq!(
        c.try_claim_with_zk_proof(
            &id,
            &1,
            &hex_bytes(&f.env, ZK_PROOF1_A),
            &hex_bytes(&f.env, ZK_PROOF1_B),
            &hex_bytes(&f.env, ZK_PROOF1_C),
        ),
        Err(Ok(Error::InvalidState))
    );
    assert_eq!(balance(&f, &f.freelancer), 0);
}

#[test]
fn zk_enable_is_one_shot_and_validates_key_shape() {
    let f = setup();
    let id = zk_funded(&f);
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    // Wrong IC length (3 instead of 4).
    let short_ic = soroban_sdk::vec![
        &f.env,
        hex_bytes(&f.env, ZK_VK_IC0),
        hex_bytes(&f.env, ZK_VK_IC1),
        hex_bytes(&f.env, ZK_VK_IC2),
    ];
    assert_eq!(
        c.try_enable_zk_release(
            &id,
            &hex_bytes(&f.env, ZK_VK_ALPHA),
            &hex_bytes(&f.env, ZK_VK_BETA),
            &hex_bytes(&f.env, ZK_VK_GAMMA),
            &hex_bytes(&f.env, ZK_VK_DELTA),
            &short_ic,
            &zk_commitments(&f.env),
        ),
        Err(Ok(Error::InvalidVerifyingKey))
    );
    // Commitment count must match milestone count.
    let short_commitments = soroban_sdk::vec![&f.env, hex_bytes(&f.env, ZK_COMMITMENT0)];
    assert_eq!(
        c.try_enable_zk_release(
            &id,
            &hex_bytes(&f.env, ZK_VK_ALPHA),
            &hex_bytes(&f.env, ZK_VK_BETA),
            &hex_bytes(&f.env, ZK_VK_GAMMA),
            &hex_bytes(&f.env, ZK_VK_DELTA),
            &zk_vk_ic(&f.env),
            &short_commitments,
        ),
        Err(Ok(Error::InvalidVerifyingKey))
    );
    zk_enable(&f, id);
    // Second enable (key replacement) is rejected.
    assert_eq!(
        c.try_enable_zk_release(
            &id,
            &hex_bytes(&f.env, ZK_VK_ALPHA),
            &hex_bytes(&f.env, ZK_VK_BETA),
            &hex_bytes(&f.env, ZK_VK_GAMMA),
            &hex_bytes(&f.env, ZK_VK_DELTA),
            &zk_vk_ic(&f.env),
            &zk_commitments(&f.env),
        ),
        Err(Ok(Error::ZkAlreadyEnabled))
    );
}

// =====================================================================
// Lane 11 test-spectrum expansion (Dec 29): state-matrix, boundary,
// auth-role, invariant and deterministic seeded property tests.
// Every test asserts exact balances / exact errors / exact state;
// negative controls assert funds did NOT move. Seeded loops are
// deterministic (fixed LCG seed), labeled prop_*.
// =====================================================================

fn cl(f: &Fixture) -> EscrowLedgerClient<'_> {
    EscrowLedgerClient::new(&f.env, &f.contract)
}
fn hh(f: &Fixture, n: u8) -> BytesN<32> {
    BytesN::from_array(&f.env, &[n; 32])
}
fn ms(f: &Fixture, amounts: &[i128], rel: u64, refd: u64, chal: u64) -> (u64, Address) {
    let a = Address::generate(&f.env);
    (milestone_escrow(f, &a, amounts, rel, refd, chal), a)
}
fn conserved(f: &Fixture) {
    // Fixture mints exactly 10_000 to client; no other holder may appear.
    assert_eq!(
        balance(f, &f.client) + balance(f, &f.freelancer) + balance(f, &f.contract),
        10_000
    );
}
fn locked_invariant(f: &Fixture, id: u64) {
    let e = cl(f).get(&id);
    assert!(e.released_amount >= 0 && e.released_amount <= e.amount);
    if e.status == Status::Funded || e.status == Status::Delivered || e.status == Status::Disputed {
        assert_eq!(balance(f, &f.contract), e.amount - e.released_amount);
    }
}

// ---- create / validation ----
#[test]
fn create_negative_amount_rejected() {
    let f = setup();
    assert_eq!(
        cl(&f).try_create(&f.client, &f.freelancer, &f.token, &-1, &100, &200),
        Err(Ok(Error::InvalidAmount))
    );
    assert_eq!(cl(&f).count(), 0);
    conserved(&f);
}
#[test]
fn create_one_unit_escrow_full_lifecycle() {
    let f = setup();
    let c = cl(&f);
    let id = c.create(&f.client, &f.freelancer, &f.token, &1, &0, &200);
    c.deliver(&id, &hh(&f, 1));
    c.approve(&id);
    assert_eq!(balance(&f, &f.freelancer), 1);
    assert_eq!(c.get(&id).status, Status::Released);
    conserved(&f);
}
#[test]
fn create_exact_full_balance() {
    let f = setup();
    let id = cl(&f).create(&f.client, &f.freelancer, &f.token, &10_000, &100, &200);
    assert_eq!(balance(&f, &f.client), 0);
    assert_eq!(balance(&f, &f.contract), 10_000);
    locked_invariant(&f, id);
}
#[test]
fn create_over_balance_traps_and_rolls_back() {
    let f = setup();
    assert!(cl(&f)
        .try_create(&f.client, &f.freelancer, &f.token, &10_001, &100, &200)
        .is_err());
    assert_eq!(cl(&f).count(), 0);
    assert_eq!(balance(&f, &f.client), 10_000);
}
#[test]
fn create_sequential_ids_and_count() {
    let f = setup();
    let c = cl(&f);
    for i in 0..5u64 {
        assert_eq!(
            c.create(&f.client, &f.freelancer, &f.token, &10, &100, &200),
            i
        );
    }
    assert_eq!(c.count(), 5);
    assert_eq!(balance(&f, &f.contract), 50);
    conserved(&f);
}
#[test]
fn create_stores_all_fields_exactly() {
    let f = setup();
    let id = funded(&f);
    let e = cl(&f).get(&id);
    assert_eq!(e.client, f.client);
    assert_eq!(e.freelancer, f.freelancer);
    assert_eq!(e.arbitrator, None);
    assert_eq!(e.token, f.token);
    assert_eq!(e.amount, 1_000);
    assert_eq!(e.released_amount, 0);
    assert_eq!(e.release_after, 100);
    assert_eq!(e.refund_after, 200);
    assert_eq!(e.challenge_window, 0);
    assert_eq!(e.milestones.len(), 1);
}
#[test]
fn milestone_create_stores_arbitrator_and_windows() {
    let f = setup();
    let (id, a) = ms(&f, &[300, 200, 500], 111, 222, 33);
    let e = cl(&f).get(&id);
    assert_eq!(e.arbitrator, Some(a));
    assert_eq!(e.amount, 1_000);
    assert_eq!(e.release_after, 111);
    assert_eq!(e.refund_after, 222);
    assert_eq!(e.challenge_window, 33);
    assert_eq!(e.milestones.len(), 3);
}
#[test]
fn milestone_ten_stages_sum_and_pay() {
    let f = setup();
    let (id, _) = ms(&f, &[100; 10], 0, 200, 0);
    let c = cl(&f);
    for i in 0..10u32 {
        c.deliver_milestone(&id, &i, &hh(&f, i as u8));
        c.approve_milestone(&id, &i);
        assert_eq!(balance(&f, &f.freelancer), 100 * (i as i128 + 1));
    }
    assert_eq!(c.get(&id).status, Status::Released);
    conserved(&f);
}
#[test]
fn milestone_negative_amount_any_position_rejected() {
    let f = setup();
    let a = Address::generate(&f.env);
    for amounts in [&[-5i128, 100][..], &[100, -5][..], &[100, 100, -1][..]] {
        let mut v = soroban_sdk::Vec::new(&f.env);
        for x in amounts {
            v.push_back(*x);
        }
        assert_eq!(
            cl(&f).try_create_milestone_escrow(
                &f.client,
                &f.freelancer,
                &a,
                &f.token,
                &v,
                &0,
                &200,
                &0
            ),
            Err(Ok(Error::InvalidAmount))
        );
    }
    assert_eq!(cl(&f).count(), 0);
    conserved(&f);
}
#[test]
fn milestone_sum_overflow_rejected_before_transfer() {
    let f = setup();
    let a = Address::generate(&f.env);
    let v = soroban_sdk::vec![&f.env, i128::MAX, 1i128];
    assert_eq!(
        cl(&f).try_create_milestone_escrow(
            &f.client,
            &f.freelancer,
            &a,
            &f.token,
            &v,
            &0,
            &200,
            &0
        ),
        Err(Ok(Error::InvalidAmount))
    );
    assert_eq!(balance(&f, &f.client), 10_000);
    assert_eq!(cl(&f).count(), 0);
}
#[test]
fn milestone_client_equals_freelancer_rejected() {
    let f = setup();
    let a = Address::generate(&f.env);
    let v = soroban_sdk::vec![&f.env, 100i128];
    assert_eq!(
        cl(&f).try_create_milestone_escrow(&f.client, &f.client, &a, &f.token, &v, &0, &200, &0),
        Err(Ok(Error::SameParty))
    );
    conserved(&f);
}
#[test]
fn create_refund_before_release_is_characterized_allowed() {
    let f = setup();
    let c = cl(&f);
    let id = c.create(&f.client, &f.freelancer, &f.token, &100, &500, &50);
    f.env.ledger().set_timestamp(50);
    c.refund(&id);
    assert_eq!(balance(&f, &f.client), 10_000);
}
#[test]
fn create_zero_timestamps_claim_immediate() {
    let f = setup();
    let c = cl(&f);
    let id = c.create(&f.client, &f.freelancer, &f.token, &100, &0, &0);
    c.deliver(&id, &hh(&f, 1));
    c.claim(&id);
    assert_eq!(balance(&f, &f.freelancer), 100);
}
#[test]
fn count_zero_and_get_zk_none_on_fresh_contract() {
    let f = setup();
    assert_eq!(cl(&f).count(), 0);
    assert_eq!(cl(&f).get_zk(&0), None);
    assert_eq!(cl(&f).try_get(&0), Err(Ok(Error::NotFound)));
}

// ---- deliver ----
#[test]
fn deliver_stores_hash_and_timestamp() {
    let f = setup();
    let id = funded(&f);
    f.env.ledger().set_timestamp(42);
    cl(&f).deliver(&id, &hh(&f, 9));
    let m = cl(&f).get_milestone(&id, &0);
    assert_eq!(m.status, MilestoneStatus::Delivered);
    assert_eq!(m.deliverable_hash, Some(hh(&f, 9)));
    assert_eq!(m.delivered_at, Some(42));
    assert_eq!(cl(&f).get(&id).status, Status::Delivered);
}
#[test]
fn deliver_twice_same_milestone_rejected_hash_unchanged() {
    let f = setup();
    let (id, _) = ms(&f, &[100, 100], 0, 200, 0);
    let c = cl(&f);
    c.deliver_milestone(&id, &0, &hh(&f, 1));
    assert_eq!(
        c.try_deliver_milestone(&id, &0, &hh(&f, 2)),
        Err(Ok(Error::InvalidState))
    );
    assert_eq!(c.get_milestone(&id, &0).deliverable_hash, Some(hh(&f, 1)));
}
#[test]
fn deliver_out_of_order_then_approve_out_of_order() {
    let f = setup();
    let (id, _) = ms(&f, &[600, 400], 0, 200, 0);
    let c = cl(&f);
    c.deliver_milestone(&id, &1, &hh(&f, 2));
    c.approve_milestone(&id, &1);
    assert_eq!(balance(&f, &f.freelancer), 400);
    assert_eq!(c.get_milestone(&id, &0).status, MilestoneStatus::Pending);
    c.deliver_milestone(&id, &0, &hh(&f, 1));
    c.approve_milestone(&id, &0);
    assert_eq!(balance(&f, &f.freelancer), 1_000);
    assert_eq!(c.get(&id).status, Status::Released);
}
#[test]
fn legacy_deliver_picks_earliest_pending() {
    let f = setup();
    let (id, _) = ms(&f, &[100, 200, 300], 0, 200, 0);
    let c = cl(&f);
    c.deliver_milestone(&id, &1, &hh(&f, 2));
    c.deliver(&id, &hh(&f, 1));
    assert_eq!(c.get_milestone(&id, &0).deliverable_hash, Some(hh(&f, 1)));
    c.deliver(&id, &hh(&f, 3));
    assert_eq!(c.get_milestone(&id, &2).deliverable_hash, Some(hh(&f, 3)));
    assert_eq!(c.try_deliver(&id, &hh(&f, 4)), Err(Ok(Error::InvalidState)));
}
#[test]
fn deliver_nonexistent_escrow_not_found() {
    let f = setup();
    assert_eq!(
        cl(&f).try_deliver(&77, &hh(&f, 1)),
        Err(Ok(Error::NotFound))
    );
    assert_eq!(
        cl(&f).try_deliver_milestone(&77, &0, &hh(&f, 1)),
        Err(Ok(Error::NotFound))
    );
}
#[test]
fn deliver_milestone_out_of_bounds_not_found() {
    let f = setup();
    let (id, _) = ms(&f, &[100], 0, 200, 0);
    assert_eq!(
        cl(&f).try_deliver_milestone(&id, &1, &hh(&f, 1)),
        Err(Ok(Error::NotFound))
    );
    assert_eq!(
        cl(&f).try_deliver_milestone(&id, &u32::MAX, &hh(&f, 1)),
        Err(Ok(Error::NotFound))
    );
    assert_eq!(cl(&f).try_get_milestone(&id, &5), Err(Ok(Error::NotFound)));
}
#[test]
fn deliver_after_refund_rejected() {
    let f = setup();
    let id = funded(&f);
    f.env.ledger().set_timestamp(200);
    cl(&f).refund(&id);
    assert_eq!(
        cl(&f).try_deliver(&id, &hh(&f, 1)),
        Err(Ok(Error::InvalidState))
    );
    conserved(&f);
}
#[test]
fn deliver_after_release_rejected() {
    let f = setup();
    let (id, _) = ms(&f, &[100, 100], 0, 200, 0);
    let c = cl(&f);
    c.deliver_milestone(&id, &0, &hh(&f, 1));
    c.approve_milestone(&id, &0);
    c.deliver_milestone(&id, &1, &hh(&f, 2));
    c.approve_milestone(&id, &1);
    assert_eq!(
        c.try_deliver_milestone(&id, &0, &hh(&f, 3)),
        Err(Ok(Error::InvalidState))
    );
}
#[test]
fn deliver_zero_hash_characterized_allowed() {
    let f = setup();
    let id = funded(&f);
    cl(&f).deliver(&id, &hh(&f, 0));
    assert_eq!(
        cl(&f).get_milestone(&id, &0).deliverable_hash,
        Some(hh(&f, 0))
    );
}
#[test]
fn deliver_does_not_move_funds() {
    let f = setup();
    let (id, _) = ms(&f, &[700, 300], 0, 200, 0);
    cl(&f).deliver_milestone(&id, &0, &hh(&f, 1));
    assert_eq!(balance(&f, &f.contract), 1_000);
    assert_eq!(balance(&f, &f.freelancer), 0);
    locked_invariant(&f, id);
}

// ---- approve ----
#[test]
fn approve_milestone_out_of_bounds_not_found() {
    let f = setup();
    let (id, _) = ms(&f, &[100], 0, 200, 0);
    cl(&f).deliver_milestone(&id, &0, &hh(&f, 1));
    assert_eq!(
        cl(&f).try_approve_milestone(&id, &9),
        Err(Ok(Error::NotFound))
    );
    assert_eq!(balance(&f, &f.freelancer), 0);
}
#[test]
fn approve_pending_milestone_while_other_delivered_rejected() {
    let f = setup();
    let (id, _) = ms(&f, &[600, 400], 0, 200, 0);
    let c = cl(&f);
    c.deliver_milestone(&id, &0, &hh(&f, 1));
    assert_eq!(
        c.try_approve_milestone(&id, &1),
        Err(Ok(Error::InvalidState))
    );
    assert_eq!(balance(&f, &f.freelancer), 0);
    c.approve_milestone(&id, &0);
    assert_eq!(balance(&f, &f.freelancer), 600);
}
#[test]
fn legacy_approve_picks_earliest_delivered() {
    let f = setup();
    let (id, _) = ms(&f, &[100, 200, 300], 0, 200, 0);
    let c = cl(&f);
    c.deliver_milestone(&id, &2, &hh(&f, 3));
    c.deliver_milestone(&id, &1, &hh(&f, 2));
    c.approve(&id);
    assert_eq!(balance(&f, &f.freelancer), 200);
    c.approve(&id);
    assert_eq!(balance(&f, &f.freelancer), 500);
    assert_eq!(c.try_approve(&id), Err(Ok(Error::InvalidState)));
}
#[test]
fn approve_nonexistent_not_found() {
    let f = setup();
    assert_eq!(cl(&f).try_approve(&3), Err(Ok(Error::NotFound)));
    assert_eq!(
        cl(&f).try_approve_milestone(&3, &0),
        Err(Ok(Error::NotFound))
    );
}
#[test]
fn approve_after_refund_rejected_no_pay() {
    let f = setup();
    let id = funded(&f);
    f.env.ledger().set_timestamp(200);
    cl(&f).refund(&id);
    assert_eq!(cl(&f).try_approve(&id), Err(Ok(Error::InvalidState)));
    assert_eq!(balance(&f, &f.freelancer), 0);
    conserved(&f);
}
#[test]
fn partial_approve_status_and_released_accumulate() {
    let f = setup();
    let (id, _) = ms(&f, &[100, 200, 700], 0, 200, 0);
    let c = cl(&f);
    for (i, total) in [(0u32, 100i128), (1, 300)] {
        c.deliver_milestone(&id, &i, &hh(&f, 1));
        c.approve_milestone(&id, &i);
        assert_eq!(c.get(&id).released_amount, total);
        assert_eq!(c.get(&id).status, Status::Delivered);
        locked_invariant(&f, id);
        conserved(&f);
    }
}
#[test]
fn approve_before_any_delivery_milestone_api_rejected() {
    let f = setup();
    let (id, _) = ms(&f, &[100], 0, 200, 0);
    assert_eq!(
        cl(&f).try_approve_milestone(&id, &0),
        Err(Ok(Error::InvalidState))
    );
    assert_eq!(balance(&f, &f.contract), 100);
}

// ---- claim / timelock / challenge ----
#[test]
fn claim_pending_milestone_rejected() {
    let f = setup();
    let (id, _) = ms(&f, &[100], 0, 200, 0);
    assert_eq!(
        cl(&f).try_claim_milestone(&id, &0),
        Err(Ok(Error::InvalidState))
    );
    assert_eq!(cl(&f).try_claim(&id), Err(Ok(Error::InvalidState)));
}
#[test]
fn claim_out_of_bounds_and_nonexistent() {
    let f = setup();
    let (id, _) = ms(&f, &[100], 0, 200, 0);
    cl(&f).deliver_milestone(&id, &0, &hh(&f, 1));
    assert_eq!(
        cl(&f).try_claim_milestone(&id, &4),
        Err(Ok(Error::NotFound))
    );
    assert_eq!(cl(&f).try_claim(&99), Err(Ok(Error::NotFound)));
}
#[test]
fn claim_one_second_before_timelock_rejected() {
    let f = setup();
    let id = funded(&f);
    cl(&f).deliver(&id, &hh(&f, 1));
    f.env.ledger().set_timestamp(99);
    assert_eq!(cl(&f).try_claim(&id), Err(Ok(Error::TimelockNotReached)));
    assert_eq!(balance(&f, &f.freelancer), 0);
    f.env.ledger().set_timestamp(100);
    cl(&f).claim(&id);
    assert_eq!(balance(&f, &f.freelancer), 1_000);
}
#[test]
fn challenge_window_counts_from_delivery_not_creation() {
    let f = setup();
    let (id, _) = ms(&f, &[100], 0, 10_000, 100);
    f.env.ledger().set_timestamp(500);
    cl(&f).deliver_milestone(&id, &0, &hh(&f, 1));
    f.env.ledger().set_timestamp(599);
    assert_eq!(
        cl(&f).try_claim_milestone(&id, &0),
        Err(Ok(Error::ChallengeWindowOpen))
    );
    f.env.ledger().set_timestamp(600);
    cl(&f).claim_milestone(&id, &0);
    assert_eq!(balance(&f, &f.freelancer), 100);
}
#[test]
fn challenge_error_precedes_timelock_error() {
    let f = setup();
    let (id, _) = ms(&f, &[100], 1_000, 10_000, 100);
    cl(&f).deliver_milestone(&id, &0, &hh(&f, 1));
    assert_eq!(
        cl(&f).try_claim_milestone(&id, &0),
        Err(Ok(Error::ChallengeWindowOpen))
    );
    f.env.ledger().set_timestamp(100);
    assert_eq!(
        cl(&f).try_claim_milestone(&id, &0),
        Err(Ok(Error::TimelockNotReached))
    );
    f.env.ledger().set_timestamp(1_000);
    cl(&f).claim_milestone(&id, &0);
    assert_eq!(balance(&f, &f.freelancer), 100);
}
#[test]
fn claim_zero_windows_immediate_milestone_api() {
    let f = setup();
    let (id, _) = ms(&f, &[250], 0, 200, 0);
    cl(&f).deliver_milestone(&id, &0, &hh(&f, 1));
    cl(&f).claim_milestone(&id, &0);
    assert_eq!(balance(&f, &f.freelancer), 250);
}
#[test]
fn claim_huge_challenge_window_saturates_not_wraps() {
    let f = setup();
    let (id, _) = ms(&f, &[100], 0, 200, u64::MAX);
    f.env.ledger().set_timestamp(10);
    cl(&f).deliver_milestone(&id, &0, &hh(&f, 1));
    f.env.ledger().set_timestamp(u64::MAX - 1);
    assert_eq!(
        cl(&f).try_claim_milestone(&id, &0),
        Err(Ok(Error::ChallengeWindowOpen))
    );
    assert_eq!(balance(&f, &f.freelancer), 0);
}
#[test]
fn claim_windows_independent_per_milestone() {
    let f = setup();
    let (id, _) = ms(&f, &[100, 200], 0, 10_000, 100);
    let c = cl(&f);
    c.deliver_milestone(&id, &0, &hh(&f, 1));
    f.env.ledger().set_timestamp(50);
    c.deliver_milestone(&id, &1, &hh(&f, 2));
    f.env.ledger().set_timestamp(100);
    c.claim_milestone(&id, &0);
    assert_eq!(
        c.try_claim_milestone(&id, &1),
        Err(Ok(Error::ChallengeWindowOpen))
    );
    f.env.ledger().set_timestamp(150);
    c.claim_milestone(&id, &1);
    assert_eq!(balance(&f, &f.freelancer), 300);
}
#[test]
fn legacy_claim_picks_earliest_delivered() {
    let f = setup();
    let (id, _) = ms(&f, &[100, 200], 0, 10_000, 0);
    let c = cl(&f);
    c.deliver_milestone(&id, &1, &hh(&f, 2));
    c.deliver_milestone(&id, &0, &hh(&f, 1));
    c.claim(&id);
    assert_eq!(balance(&f, &f.freelancer), 100);
    c.claim(&id);
    assert_eq!(balance(&f, &f.freelancer), 300);
    assert_eq!(c.get(&id).status, Status::Released);
}
#[test]
fn claim_after_approve_same_milestone_rejected() {
    let f = setup();
    let id = funded(&f);
    let c = cl(&f);
    c.deliver(&id, &hh(&f, 1));
    f.env.ledger().set_timestamp(100);
    c.approve(&id);
    assert_eq!(c.try_claim(&id), Err(Ok(Error::InvalidState)));
    assert_eq!(balance(&f, &f.freelancer), 1_000);
}
#[test]
fn claim_after_refund_rejected() {
    let f = setup();
    let id = funded(&f);
    f.env.ledger().set_timestamp(200);
    cl(&f).refund(&id);
    f.env.ledger().set_timestamp(10_000);
    assert_eq!(cl(&f).try_claim(&id), Err(Ok(Error::InvalidState)));
    assert_eq!(balance(&f, &f.freelancer), 0);
}
#[test]
fn claim_partial_then_approve_rest_conserves() {
    let f = setup();
    let (id, _) = ms(&f, &[400, 600], 0, 10_000, 0);
    let c = cl(&f);
    c.deliver_milestone(&id, &0, &hh(&f, 1));
    c.claim_milestone(&id, &0);
    conserved(&f);
    locked_invariant(&f, id);
    c.deliver_milestone(&id, &1, &hh(&f, 2));
    c.approve_milestone(&id, &1);
    assert_eq!(balance(&f, &f.freelancer), 1_000);
    conserved(&f);
}

// ---- refund ----
#[test]
fn refund_one_second_early_rejected() {
    let f = setup();
    let id = funded(&f);
    f.env.ledger().set_timestamp(199);
    assert_eq!(cl(&f).try_refund(&id), Err(Ok(Error::RefundNotAvailable)));
    assert_eq!(balance(&f, &f.contract), 1_000);
}
#[test]
fn refund_nonexistent_not_found() {
    let f = setup();
    assert_eq!(cl(&f).try_refund(&8), Err(Ok(Error::NotFound)));
}
#[test]
fn double_refund_rejected() {
    let f = setup();
    let id = funded(&f);
    f.env.ledger().set_timestamp(200);
    cl(&f).refund(&id);
    assert_eq!(cl(&f).try_refund(&id), Err(Ok(Error::InvalidState)));
    assert_eq!(balance(&f, &f.client), 10_000);
}
#[test]
fn refund_after_full_release_rejected() {
    let f = setup();
    let id = funded(&f);
    cl(&f).deliver(&id, &hh(&f, 1));
    cl(&f).approve(&id);
    f.env.ledger().set_timestamp(10_000);
    assert_eq!(cl(&f).try_refund(&id), Err(Ok(Error::InvalidState)));
    assert_eq!(balance(&f, &f.freelancer), 1_000);
}
#[test]
fn refund_blocked_by_any_delivered_milestone() {
    let f = setup();
    let (id, _) = ms(&f, &[100, 200, 300], 0, 200, 0);
    cl(&f).deliver_milestone(&id, &2, &hh(&f, 3));
    f.env.ledger().set_timestamp(10_000);
    assert_eq!(cl(&f).try_refund(&id), Err(Ok(Error::InvalidState)));
    assert_eq!(balance(&f, &f.contract), 600);
}
#[test]
fn refund_milestone_escrow_none_delivered_full_amount() {
    let f = setup();
    let (id, _) = ms(&f, &[100, 200, 300], 0, 200, 0);
    f.env.ledger().set_timestamp(200);
    cl(&f).refund(&id);
    assert_eq!(balance(&f, &f.client), 10_000);
    assert_eq!(cl(&f).get(&id).status, Status::Refunded);
}
#[test]
fn refund_early_after_partial_paid_rejected_then_succeeds() {
    let f = setup();
    let (id, _) = ms(&f, &[500, 500], 0, 200, 0);
    let c = cl(&f);
    c.deliver_milestone(&id, &0, &hh(&f, 1));
    c.approve_milestone(&id, &0);
    f.env.ledger().set_timestamp(199);
    assert_eq!(c.try_refund(&id), Err(Ok(Error::RefundNotAvailable)));
    f.env.ledger().set_timestamp(200);
    c.refund(&id);
    assert_eq!(balance(&f, &f.client), 9_500);
    assert_eq!(balance(&f, &f.freelancer), 500);
    conserved(&f);
}
#[test]
fn refund_after_claim_partial_returns_remainder_only() {
    let f = setup();
    let (id, _) = ms(&f, &[300, 700], 0, 200, 0);
    let c = cl(&f);
    c.deliver_milestone(&id, &0, &hh(&f, 1));
    c.claim_milestone(&id, &0);
    f.env.ledger().set_timestamp(200);
    c.refund(&id);
    assert_eq!(balance(&f, &f.freelancer), 300);
    assert_eq!(balance(&f, &f.client), 9_700);
    conserved(&f);
}
#[test]
fn refund_at_exact_deadline_milestone_api() {
    let f = setup();
    let (id, _) = ms(&f, &[123], 0, 777, 0);
    f.env.ledger().set_timestamp(777);
    cl(&f).refund(&id);
    assert_eq!(balance(&f, &f.client), 10_000);
}

// ---- dispute / rule ----
#[test]
fn dispute_by_freelancer_before_delivery_locks() {
    let f = setup();
    let (id, a) = ms(&f, &[100], 0, 200, 0);
    cl(&f).dispute(&id, &f.freelancer);
    assert_eq!(cl(&f).get(&id).status, Status::Disputed);
    cl(&f).rule(&id, &a, &5_000);
    assert_eq!(balance(&f, &f.freelancer), 50);
    assert_eq!(balance(&f, &f.client), 9_950);
}
#[test]
fn dispute_nonexistent_not_found() {
    let f = setup();
    assert_eq!(cl(&f).try_dispute(&6, &f.client), Err(Ok(Error::NotFound)));
}
#[test]
fn arbitrator_cannot_dispute_not_party() {
    let f = setup();
    let (id, a) = ms(&f, &[100], 0, 200, 0);
    assert_eq!(cl(&f).try_dispute(&id, &a), Err(Ok(Error::NotParty)));
    assert_eq!(cl(&f).get(&id).status, Status::Funded);
}
#[test]
fn double_dispute_rejected() {
    let f = setup();
    let (id, _) = ms(&f, &[100], 0, 200, 0);
    cl(&f).dispute(&id, &f.client);
    assert_eq!(
        cl(&f).try_dispute(&id, &f.freelancer),
        Err(Ok(Error::InvalidState))
    );
    assert_eq!(balance(&f, &f.contract), 100);
}
#[test]
fn dispute_after_refund_rejected() {
    let f = setup();
    let (id, _) = ms(&f, &[100], 0, 200, 0);
    f.env.ledger().set_timestamp(200);
    cl(&f).refund(&id);
    assert_eq!(
        cl(&f).try_dispute(&id, &f.client),
        Err(Ok(Error::InvalidState))
    );
}
#[test]
fn dispute_after_partial_release_locks_remainder() {
    let f = setup();
    let (id, a) = ms(&f, &[400, 600], 0, 200, 0);
    let c = cl(&f);
    c.deliver_milestone(&id, &0, &hh(&f, 1));
    c.approve_milestone(&id, &0);
    c.dispute(&id, &f.client);
    locked_invariant(&f, id);
    c.rule(&id, &a, &10_000);
    assert_eq!(balance(&f, &f.freelancer), 1_000);
    conserved(&f);
}
#[test]
fn rule_before_dispute_rejected() {
    let f = setup();
    let (id, a) = ms(&f, &[100], 0, 200, 0);
    assert_eq!(
        cl(&f).try_rule(&id, &a, &5_000),
        Err(Ok(Error::InvalidState))
    );
    assert_eq!(balance(&f, &f.contract), 100);
}
#[test]
fn rule_nonexistent_not_found() {
    let f = setup();
    let a = Address::generate(&f.env);
    assert_eq!(cl(&f).try_rule(&6, &a, &5_000), Err(Ok(Error::NotFound)));
}
#[test]
fn rule_legacy_escrow_no_arbitrator() {
    let f = setup();
    let id = funded(&f);
    let a = Address::generate(&f.env);
    assert_eq!(
        cl(&f).try_rule(&id, &a, &5_000),
        Err(Ok(Error::NoArbitrator))
    );
}
#[test]
fn rule_zero_bps_all_to_client() {
    let f = setup();
    let (id, a) = ms(&f, &[999], 0, 200, 0);
    cl(&f).dispute(&id, &f.freelancer);
    cl(&f).rule(&id, &a, &0);
    assert_eq!(balance(&f, &f.freelancer), 0);
    assert_eq!(balance(&f, &f.client), 10_000);
    assert_eq!(cl(&f).get(&id).status, Status::Settled);
    assert_eq!(cl(&f).get(&id).released_amount, 0);
}
#[test]
fn rule_one_bp_dust_to_client() {
    let f = setup();
    let (id, a) = ms(&f, &[999], 0, 200, 0);
    cl(&f).dispute(&id, &f.client);
    cl(&f).rule(&id, &a, &1);
    assert_eq!(balance(&f, &f.freelancer), 0);
    assert_eq!(balance(&f, &f.client), 10_000);
    conserved(&f);
}
#[test]
fn rule_rounding_dust_goes_to_client() {
    let f = setup();
    let (id, a) = ms(&f, &[999], 0, 200, 0);
    cl(&f).dispute(&id, &f.client);
    cl(&f).rule(&id, &a, &5_000);
    assert_eq!(balance(&f, &f.freelancer), 499);
    assert_eq!(balance(&f, &f.client), 9_501);
    conserved(&f);
}
#[test]
fn rule_3333_bps_exact_floor_math() {
    let f = setup();
    let (id, a) = ms(&f, &[1_000], 0, 200, 0);
    cl(&f).dispute(&id, &f.client);
    cl(&f).rule(&id, &a, &3_333);
    assert_eq!(balance(&f, &f.freelancer), 333);
    assert_eq!(balance(&f, &f.client), 9_667);
}
#[test]
fn rule_max_u32_bps_rejected_still_disputed() {
    let f = setup();
    let (id, a) = ms(&f, &[100], 0, 200, 0);
    cl(&f).dispute(&id, &f.client);
    assert_eq!(
        cl(&f).try_rule(&id, &a, &u32::MAX),
        Err(Ok(Error::InvalidSplit))
    );
    assert_eq!(cl(&f).get(&id).status, Status::Disputed);
    assert_eq!(balance(&f, &f.contract), 100);
}
#[test]
fn disputed_exits_all_locked_legacy_and_zk_paths() {
    let f = setup();
    let (id, _a) = ms(&f, &[600, 400], 0, 200, 0);
    let c = cl(&f);
    zk_enable(&f, id);
    c.deliver_milestone(&id, &0, &hh(&f, 1));
    c.dispute(&id, &f.client);
    f.env.ledger().set_timestamp(10_000);
    assert_eq!(c.try_deliver(&id, &hh(&f, 2)), Err(Ok(Error::InvalidState)));
    assert_eq!(c.try_approve(&id), Err(Ok(Error::InvalidState)));
    assert_eq!(c.try_claim(&id), Err(Ok(Error::InvalidState)));
    assert!(c
        .try_claim_with_zk_proof(
            &id,
            &0,
            &hex_bytes(&f.env, ZK_PROOF0_A),
            &hex_bytes(&f.env, ZK_PROOF0_B),
            &hex_bytes(&f.env, ZK_PROOF0_C)
        )
        .is_err());
    assert_eq!(balance(&f, &f.contract), 1_000);
    assert_eq!(balance(&f, &f.freelancer), 0);
}
#[test]
fn refund_after_settled_rejected() {
    let f = setup();
    let (id, a) = ms(&f, &[100], 0, 200, 0);
    cl(&f).dispute(&id, &f.client);
    cl(&f).rule(&id, &a, &5_000);
    f.env.ledger().set_timestamp(10_000);
    assert_eq!(cl(&f).try_refund(&id), Err(Ok(Error::InvalidState)));
    conserved(&f);
}

// ---- terminal-state matrix: every exit locked, balances frozen ----
#[test]
fn terminal_released_all_exits_locked() {
    let f = setup();
    let (id, a) = ms(&f, &[100], 0, 200, 0);
    let c = cl(&f);
    c.deliver_milestone(&id, &0, &hh(&f, 1));
    c.approve_milestone(&id, &0);
    f.env.ledger().set_timestamp(10_000);
    assert!(c.try_deliver(&id, &hh(&f, 2)).is_err());
    assert!(c.try_approve(&id).is_err());
    assert!(c.try_claim(&id).is_err());
    assert!(c.try_refund(&id).is_err());
    assert!(c.try_dispute(&id, &f.client).is_err());
    assert!(c.try_rule(&id, &a, &5_000).is_err());
    assert_eq!(balance(&f, &f.freelancer), 100);
    conserved(&f);
}
#[test]
fn terminal_refunded_all_exits_locked() {
    let f = setup();
    let (id, a) = ms(&f, &[100], 0, 200, 0);
    let c = cl(&f);
    f.env.ledger().set_timestamp(200);
    c.refund(&id);
    assert!(c.try_deliver(&id, &hh(&f, 2)).is_err());
    assert!(c.try_approve(&id).is_err());
    assert!(c.try_claim(&id).is_err());
    assert!(c.try_refund(&id).is_err());
    assert!(c.try_dispute(&id, &f.freelancer).is_err());
    assert!(c.try_rule(&id, &a, &5_000).is_err());
    assert_eq!(balance(&f, &f.client), 10_000);
}
#[test]
fn terminal_settled_all_exits_locked() {
    let f = setup();
    let (id, a) = ms(&f, &[100], 0, 200, 0);
    let c = cl(&f);
    c.dispute(&id, &f.client);
    c.rule(&id, &a, &2_500);
    f.env.ledger().set_timestamp(10_000);
    assert!(c.try_deliver(&id, &hh(&f, 2)).is_err());
    assert!(c.try_approve(&id).is_err());
    assert!(c.try_claim(&id).is_err());
    assert!(c.try_refund(&id).is_err());
    assert!(c.try_dispute(&id, &f.client).is_err());
    assert!(c.try_rule(&id, &a, &5_000).is_err());
    assert_eq!(balance(&f, &f.freelancer), 25);
    assert_eq!(balance(&f, &f.client), 9_975);
}

// ---- ZK extra ----
#[test]
fn zk_get_zk_none_then_some_with_exact_shape() {
    let f = setup();
    let id = zk_funded(&f);
    assert_eq!(cl(&f).get_zk(&id), None);
    zk_enable(&f, id);
    let z = cl(&f).get_zk(&id).unwrap();
    assert_eq!(z.vk_ic.len(), 4);
    assert_eq!(z.commitments.len(), 2);
    assert_eq!(
        z.commitments.get(0).unwrap(),
        hex_bytes(&f.env, ZK_COMMITMENT0)
    );
}
#[test]
fn zk_enable_nonexistent_not_found() {
    let f = setup();
    assert_eq!(
        cl(&f).try_enable_zk_release(
            &9,
            &hex_bytes(&f.env, ZK_VK_ALPHA),
            &hex_bytes(&f.env, ZK_VK_BETA),
            &hex_bytes(&f.env, ZK_VK_GAMMA),
            &hex_bytes(&f.env, ZK_VK_DELTA),
            &zk_vk_ic(&f.env),
            &zk_commitments(&f.env)
        ),
        Err(Ok(Error::NotFound))
    );
}
#[test]
fn zk_enable_after_release_rejected() {
    let f = setup();
    let id = zk_funded(&f);
    let c = cl(&f);
    c.deliver_milestone(&id, &0, &hh(&f, 1));
    c.approve_milestone(&id, &0);
    c.deliver_milestone(&id, &1, &hh(&f, 2));
    c.approve_milestone(&id, &1);
    assert_eq!(
        c.try_enable_zk_release(
            &id,
            &hex_bytes(&f.env, ZK_VK_ALPHA),
            &hex_bytes(&f.env, ZK_VK_BETA),
            &hex_bytes(&f.env, ZK_VK_GAMMA),
            &hex_bytes(&f.env, ZK_VK_DELTA),
            &zk_vk_ic(&f.env),
            &zk_commitments(&f.env)
        ),
        Err(Ok(Error::InvalidState))
    );
}
#[test]
fn zk_enable_ic_too_long_and_commitments_too_many_rejected() {
    let f = setup();
    let id = zk_funded(&f);
    let c = cl(&f);
    let mut ic = zk_vk_ic(&f.env);
    ic.push_back(hex_bytes(&f.env, ZK_VK_IC0));
    assert_eq!(
        c.try_enable_zk_release(
            &id,
            &hex_bytes(&f.env, ZK_VK_ALPHA),
            &hex_bytes(&f.env, ZK_VK_BETA),
            &hex_bytes(&f.env, ZK_VK_GAMMA),
            &hex_bytes(&f.env, ZK_VK_DELTA),
            &ic,
            &zk_commitments(&f.env)
        ),
        Err(Ok(Error::InvalidVerifyingKey))
    );
    let mut cm = zk_commitments(&f.env);
    cm.push_back(hex_bytes(&f.env, ZK_COMMITMENT0));
    assert_eq!(
        c.try_enable_zk_release(
            &id,
            &hex_bytes(&f.env, ZK_VK_ALPHA),
            &hex_bytes(&f.env, ZK_VK_BETA),
            &hex_bytes(&f.env, ZK_VK_GAMMA),
            &hex_bytes(&f.env, ZK_VK_DELTA),
            &zk_vk_ic(&f.env),
            &cm
        ),
        Err(Ok(Error::InvalidVerifyingKey))
    );
    assert_eq!(c.get_zk(&id), None);
}
#[test]
fn zk_claim_out_of_bounds_and_nonexistent() {
    let f = setup();
    let id = zk_funded(&f);
    zk_enable(&f, id);
    cl(&f).deliver_milestone(&id, &0, &hh(&f, 1));
    assert_eq!(
        cl(&f).try_claim_with_zk_proof(
            &id,
            &7,
            &hex_bytes(&f.env, ZK_PROOF0_A),
            &hex_bytes(&f.env, ZK_PROOF0_B),
            &hex_bytes(&f.env, ZK_PROOF0_C)
        ),
        Err(Ok(Error::NotFound))
    );
    assert_eq!(
        cl(&f).try_claim_with_zk_proof(
            &42,
            &0,
            &hex_bytes(&f.env, ZK_PROOF0_A),
            &hex_bytes(&f.env, ZK_PROOF0_B),
            &hex_bytes(&f.env, ZK_PROOF0_C)
        ),
        Err(Ok(Error::NotFound))
    );
    assert_eq!(balance(&f, &f.freelancer), 0);
}
#[test]
fn zk_tampered_proof_a_swapped_rejected() {
    let f = setup();
    let id = zk_funded(&f);
    zk_enable(&f, id);
    cl(&f).deliver_milestone(&id, &0, &hh(&f, 1));
    assert_eq!(
        cl(&f).try_claim_with_zk_proof(
            &id,
            &0,
            &hex_bytes(&f.env, ZK_PROOF1_A),
            &hex_bytes(&f.env, ZK_PROOF0_B),
            &hex_bytes(&f.env, ZK_PROOF0_C)
        ),
        Err(Ok(Error::InvalidProof))
    );
    assert_eq!(balance(&f, &f.contract), 1_000);
}
#[test]
fn zk_enable_while_disputed_rejected() {
    let f = setup();
    let id = zk_funded(&f);
    cl(&f).dispute(&id, &f.client);
    assert_eq!(
        cl(&f).try_enable_zk_release(
            &id,
            &hex_bytes(&f.env, ZK_VK_ALPHA),
            &hex_bytes(&f.env, ZK_VK_BETA),
            &hex_bytes(&f.env, ZK_VK_GAMMA),
            &hex_bytes(&f.env, ZK_VK_DELTA),
            &zk_vk_ic(&f.env),
            &zk_commitments(&f.env)
        ),
        Err(Ok(Error::InvalidState))
    );
}
#[test]
fn zk_claim_bypasses_timelock_and_challenge_by_design() {
    let f = setup();
    let id = zk_funded(&f);
    zk_enable(&f, id);
    cl(&f).deliver_milestone(&id, &0, &hh(&f, 1));
    assert_eq!(
        cl(&f).try_claim_milestone(&id, &0),
        Err(Ok(Error::TimelockNotReached))
    );
    cl(&f).claim_with_zk_proof(
        &id,
        &0,
        &hex_bytes(&f.env, ZK_PROOF0_A),
        &hex_bytes(&f.env, ZK_PROOF0_B),
        &hex_bytes(&f.env, ZK_PROOF0_C),
    );
    assert_eq!(balance(&f, &f.freelancer), 600);
}

// ---- auth roles: recorded auths + no-auth negative controls ----
// mock_all_auths records who require_auth was called on; set_auths(&[])
// disables mocking so a missing require_auth would let the call through.
fn authed(f: &Fixture, who: &Address) -> bool {
    f.env.auths().iter().any(|(a, _)| a == who)
}
#[test]
fn auth_create_requires_client() {
    let f = setup();
    let _ = funded(&f);
    assert!(authed(&f, &f.client));
    assert!(!authed(&f, &f.freelancer));
}
#[test]
fn auth_deliver_requires_freelancer() {
    let f = setup();
    let id = funded(&f);
    cl(&f).deliver(&id, &hh(&f, 1));
    assert!(authed(&f, &f.freelancer));
    assert!(!authed(&f, &f.client));
}
#[test]
fn auth_approve_requires_client() {
    let f = setup();
    let id = funded(&f);
    cl(&f).deliver(&id, &hh(&f, 1));
    cl(&f).approve(&id);
    assert!(authed(&f, &f.client));
    assert!(!authed(&f, &f.freelancer));
}
#[test]
fn auth_claim_requires_freelancer() {
    let f = setup();
    let id = funded(&f);
    cl(&f).deliver(&id, &hh(&f, 1));
    f.env.ledger().set_timestamp(100);
    cl(&f).claim(&id);
    assert!(authed(&f, &f.freelancer));
}
#[test]
fn auth_refund_requires_client() {
    let f = setup();
    let id = funded(&f);
    f.env.ledger().set_timestamp(200);
    cl(&f).refund(&id);
    assert!(authed(&f, &f.client));
    assert!(!authed(&f, &f.freelancer));
}
#[test]
fn auth_dispute_requires_caller() {
    let f = setup();
    let (id, _) = ms(&f, &[100], 0, 200, 0);
    cl(&f).dispute(&id, &f.freelancer);
    assert!(authed(&f, &f.freelancer));
    assert!(!authed(&f, &f.client));
}
#[test]
fn auth_rule_requires_arbitrator_caller() {
    let f = setup();
    let (id, a) = ms(&f, &[100], 0, 200, 0);
    cl(&f).dispute(&id, &f.client);
    cl(&f).rule(&id, &a, &5_000);
    assert!(authed(&f, &a));
}
#[test]
fn auth_enable_zk_requires_client() {
    let f = setup();
    let id = zk_funded(&f);
    zk_enable(&f, id);
    assert!(authed(&f, &f.client));
    assert!(!authed(&f, &f.freelancer));
}
#[test]
fn auth_zk_claim_requires_freelancer() {
    let f = setup();
    let id = zk_funded(&f);
    zk_enable(&f, id);
    cl(&f).deliver_milestone(&id, &0, &hh(&f, 1));
    cl(&f).claim_with_zk_proof(
        &id,
        &0,
        &hex_bytes(&f.env, ZK_PROOF0_A),
        &hex_bytes(&f.env, ZK_PROOF0_B),
        &hex_bytes(&f.env, ZK_PROOF0_C),
    );
    assert!(authed(&f, &f.freelancer));
}
#[test]
fn auth_no_auth_approve_fails_then_mocked_succeeds() {
    let f = setup();
    let id = funded(&f);
    cl(&f).deliver(&id, &hh(&f, 1));
    f.env.set_auths(&[]);
    assert!(cl(&f).try_approve(&id).is_err());
    assert_eq!(balance(&f, &f.freelancer), 0);
    f.env.mock_all_auths();
    cl(&f).approve(&id);
    assert_eq!(balance(&f, &f.freelancer), 1_000);
}
#[test]
fn auth_no_auth_create_and_deliver_fail() {
    let f = setup();
    f.env.set_auths(&[]);
    assert!(cl(&f)
        .try_create(&f.client, &f.freelancer, &f.token, &100, &0, &200)
        .is_err());
    f.env.mock_all_auths();
    let id = funded(&f);
    f.env.set_auths(&[]);
    assert!(cl(&f).try_deliver(&id, &hh(&f, 1)).is_err());
    assert_eq!(balance(&f, &f.contract), 1_000);
}
#[test]
fn auth_no_auth_refund_dispute_rule_fail() {
    let f = setup();
    let (id, a) = ms(&f, &[100], 0, 200, 0);
    f.env.ledger().set_timestamp(200);
    f.env.set_auths(&[]);
    assert!(cl(&f).try_refund(&id).is_err());
    assert!(cl(&f).try_dispute(&id, &f.client).is_err());
    f.env.mock_all_auths();
    cl(&f).dispute(&id, &f.client);
    f.env.set_auths(&[]);
    assert!(cl(&f).try_rule(&id, &a, &5_000).is_err());
    assert_eq!(balance(&f, &f.contract), 100);
}

// ---- multi-escrow isolation ----
#[test]
fn isolation_two_escrows_independent_status() {
    let f = setup();
    let c = cl(&f);
    let a = c.create(&f.client, &f.freelancer, &f.token, &300, &0, &200);
    let b = c.create(&f.client, &f.freelancer, &f.token, &700, &0, &200);
    c.deliver(&a, &hh(&f, 1));
    c.approve(&a);
    assert_eq!(c.get(&a).status, Status::Released);
    assert_eq!(c.get(&b).status, Status::Funded);
    assert_eq!(balance(&f, &f.contract), 700);
    f.env.ledger().set_timestamp(200);
    c.refund(&b);
    assert_eq!(balance(&f, &f.freelancer), 300);
    assert_eq!(balance(&f, &f.client), 9_700);
    conserved(&f);
}
#[test]
fn isolation_dispute_one_escrow_other_still_pays() {
    let f = setup();
    let (a, _) = ms(&f, &[100], 0, 200, 0);
    let (b, _) = ms(&f, &[200], 0, 200, 0);
    let c = cl(&f);
    c.dispute(&a, &f.client);
    c.deliver_milestone(&b, &0, &hh(&f, 1));
    c.approve_milestone(&b, &0);
    assert_eq!(balance(&f, &f.freelancer), 200);
    assert_eq!(c.get(&a).status, Status::Disputed);
    assert_eq!(balance(&f, &f.contract), 100);
}
#[test]
fn isolation_different_freelancers_paid_separately() {
    let f = setup();
    let free2 = Address::generate(&f.env);
    let c = cl(&f);
    let a = c.create(&f.client, &f.freelancer, &f.token, &100, &0, &200);
    let b = c.create(&f.client, &free2, &f.token, &200, &0, &200);
    c.deliver(&a, &hh(&f, 1));
    c.approve(&a);
    c.deliver(&b, &hh(&f, 2));
    c.approve(&b);
    assert_eq!(balance(&f, &f.freelancer), 100);
    assert_eq!(balance(&f, &free2), 200);
    assert_eq!(balance(&f, &f.contract), 0);
}
#[test]
fn isolation_different_tokens_do_not_mix() {
    let f = setup();
    let issuer2 = Address::generate(&f.env);
    let sac2 = f.env.register_stellar_asset_contract_v2(issuer2);
    let token2 = sac2.address();
    token::StellarAssetClient::new(&f.env, &token2).mint(&f.client, &5_000);
    let c = cl(&f);
    let a = c.create(&f.client, &f.freelancer, &f.token, &100, &0, &200);
    let b = c.create(&f.client, &f.freelancer, &token2, &400, &0, &200);
    c.deliver(&b, &hh(&f, 1));
    c.approve(&b);
    assert_eq!(
        token::Client::new(&f.env, &token2).balance(&f.freelancer),
        400
    );
    assert_eq!(balance(&f, &f.freelancer), 0);
    assert_eq!(balance(&f, &f.contract), 100);
    assert_eq!(c.get(&a).status, Status::Funded);
    assert_eq!(c.get(&b).status, Status::Released);
}
#[test]
fn isolation_same_parties_many_escrows_conserve() {
    let f = setup();
    let c = cl(&f);
    for i in 0..10 {
        let id = c.create(&f.client, &f.freelancer, &f.token, &100, &0, &200);
        c.deliver(&id, &hh(&f, i));
        c.approve(&id);
        conserved(&f);
    }
    assert_eq!(balance(&f, &f.freelancer), 1_000);
    assert_eq!(c.count(), 10);
}

// ---- deterministic seeded property / invariant loops ----
fn lcg(state: &mut u64) -> u64 {
    *state = state
        .wrapping_mul(6364136223846793005)
        .wrapping_add(1442695040888963407);
    *state >> 33
}
#[test]
fn prop_split_conservation_seeded_40_cases() {
    let f = setup();
    let mut s = 0x5eed_2026u64;
    let mut free_total = 0i128;
    for _ in 0..40 {
        let amount = 1 + (lcg(&mut s) % 200) as i128;
        let bps = (lcg(&mut s) % 10_001) as u32;
        let (id, a) = ms(&f, &[amount], 0, 200, 0);
        cl(&f).dispute(&id, &f.client);
        cl(&f).rule(&id, &a, &bps);
        free_total += amount * (bps as i128) / 10_000;
        assert_eq!(balance(&f, &f.freelancer), free_total);
        assert_eq!(balance(&f, &f.contract), 0);
        conserved(&f);
    }
}
#[test]
fn prop_milestone_sum_seeded_12_escrows() {
    let f = setup();
    let mut s = 0xabcd_1234u64;
    let mut free_total = 0i128;
    for _ in 0..12 {
        let n = 1 + (lcg(&mut s) % 5) as usize;
        let mut buf = [0i128; 5];
        for slot in buf.iter_mut().take(n) {
            *slot = 1 + (lcg(&mut s) % 50) as i128;
        }
        let amounts = &buf[..n];
        let sum: i128 = amounts.iter().sum();
        let (id, _) = ms(&f, amounts, 0, 200, 0);
        for i in 0..n as u32 {
            cl(&f).deliver_milestone(&id, &i, &hh(&f, 1));
            cl(&f).approve_milestone(&id, &i);
            locked_invariant(&f, id);
        }
        free_total += sum;
        assert_eq!(balance(&f, &f.freelancer), free_total);
        assert_eq!(cl(&f).get(&id).status, Status::Released);
        conserved(&f);
    }
}
#[test]
fn prop_invalid_bps_seeded_always_rejected() {
    let f = setup();
    let mut s = 0x9999u64;
    for _ in 0..10 {
        let bps = 10_001 + (lcg(&mut s) % 1_000_000) as u32;
        let (id, a) = ms(&f, &[10], 0, 200, 0);
        cl(&f).dispute(&id, &f.client);
        assert_eq!(cl(&f).try_rule(&id, &a, &bps), Err(Ok(Error::InvalidSplit)));
        assert_eq!(cl(&f).get(&id).status, Status::Disputed);
        cl(&f).rule(&id, &a, &5_000);
        conserved(&f);
    }
}
#[test]
fn prop_claim_boundary_table() {
    let f = setup();
    for (rel, chal, deliver_at) in [
        (0u64, 0u64, 0u64),
        (100, 0, 0),
        (0, 100, 0),
        (100, 100, 50),
        (500, 10, 400),
        (10, 500, 0),
    ] {
        let (id, _) = ms(&f, &[10], rel, 100_000, chal);
        f.env.ledger().set_timestamp(deliver_at);
        cl(&f).deliver_milestone(&id, &0, &hh(&f, 1));
        let ready = core::cmp::max(rel, deliver_at + chal);
        if ready > 0 {
            f.env.ledger().set_timestamp(ready - 1);
            assert!(
                cl(&f).try_claim_milestone(&id, &0).is_err(),
                "rel={rel} chal={chal} at={deliver_at}"
            );
        }
        f.env.ledger().set_timestamp(ready);
        cl(&f).claim_milestone(&id, &0);
        assert_eq!(cl(&f).get(&id).status, Status::Released);
    }
    conserved(&f);
}
#[test]
fn invariant_no_double_release_all_exit_orders() {
    let f = setup();
    let (id, a) = ms(&f, &[100, 100], 0, 200, 0);
    let c = cl(&f);
    c.deliver_milestone(&id, &0, &hh(&f, 1));
    c.approve_milestone(&id, &0);
    for _ in 0..3 {
        assert!(c.try_approve_milestone(&id, &0).is_err());
        assert!(c.try_claim_milestone(&id, &0).is_err());
    }
    assert_eq!(balance(&f, &f.freelancer), 100);
    c.dispute(&id, &f.freelancer);
    c.rule(&id, &a, &10_000);
    assert_eq!(balance(&f, &f.freelancer), 200);
    assert!(c.try_rule(&id, &a, &10_000).is_err());
    conserved(&f);
}
#[test]
fn invariant_released_never_exceeds_amount_mixed_paths() {
    let f = setup();
    let (id, a) = ms(&f, &[100, 200, 300, 400], 0, 200, 0);
    let c = cl(&f);
    c.deliver_milestone(&id, &0, &hh(&f, 1));
    c.approve_milestone(&id, &0);
    locked_invariant(&f, id);
    c.deliver_milestone(&id, &1, &hh(&f, 2));
    c.claim_milestone(&id, &1);
    locked_invariant(&f, id);
    c.dispute(&id, &f.client);
    locked_invariant(&f, id);
    c.rule(&id, &a, &5_000);
    assert_eq!(balance(&f, &f.freelancer), 300 + 350);
    assert_eq!(balance(&f, &f.client), 10_000 - 650);
    assert_eq!(balance(&f, &f.contract), 0);
    conserved(&f);
}

fn oracle_pubkey(env: &Env, seed: [u8; 32]) -> BytesN<32> {
    BytesN::from_array(
        env,
        &SigningKey::from_bytes(&seed).verifying_key().to_bytes(),
    )
}

fn sign_attestation(
    f: &Fixture,
    seed: [u8; 32],
    id: u64,
    milestone: u32,
    tracking: [u8; 32],
    attested_at: u64,
    nonce: u64,
) -> BytesN<64> {
    let strkey = f.contract.to_string();
    let mut strkey_buf = [0u8; 56];
    strkey.copy_into_slice(&mut strkey_buf[..strkey.len() as usize]);
    let mut msg = [0u8; 256];
    let mut n = 0usize;
    let mut push = |bytes: &[u8]| {
        msg[n..n + bytes.len()].copy_from_slice(bytes);
        n += bytes.len();
    };
    push(b"stellar-escrow:delivery-attestation:v1");
    push(&strkey_buf[..strkey.len() as usize]);
    push(&id.to_be_bytes());
    push(&milestone.to_be_bytes());
    push(&tracking);
    push(&attested_at.to_be_bytes());
    push(&nonce.to_be_bytes());
    let sig = SigningKey::from_bytes(&seed).sign(&msg[..n]);
    BytesN::from_array(&f.env, &sig.to_bytes())
}

fn attestation_enable(f: &Fixture, id: u64) {
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    c.enable_delivery_attestation(
        &id,
        &oracle_pubkey(&f.env, ORACLE_SEED),
        &BytesN::from_array(&f.env, &TRACKING),
        &3_600,
    );
}

#[test]
fn attested_delivery_marks_delivered_then_approve_pays() {
    let f = setup();
    let id = funded(&f);
    attestation_enable(&f, id);
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    // Self-asserted delivery is closed once attestation is enabled.
    assert_eq!(
        c.try_deliver(&id, &BytesN::from_array(&f.env, &[1u8; 32])),
        Err(Ok(Error::AttestationRequired))
    );
    f.env.ledger().set_timestamp(1_000);
    let sig = sign_attestation(&f, ORACLE_SEED, id, 0, TRACKING, 990, 1);
    c.attest_delivery(
        &id,
        &0,
        &BytesN::from_array(&f.env, &TRACKING),
        &990,
        &1,
        &sig,
    );
    // Recorded claim, not payment: delivered, funds still locked.
    assert_eq!(c.get(&id).status, Status::Delivered);
    assert_eq!(balance(&f, &f.freelancer), 0);
    assert_eq!(balance(&f, &f.contract), 1_000);
    let record = c.get_attestation_record(&id, &0).unwrap();
    assert_eq!(record.attested_at, 990);
    assert_eq!(record.recorded_at, 1_000);
    assert_eq!(record.nonce, 1);
    assert_eq!(record.tracking_hash, BytesN::from_array(&f.env, &TRACKING));
    assert_eq!(c.get_attestation_config(&id).unwrap().last_nonce, Some(1));
    // Existing release path governs: buyer approval pays exactly once.
    c.approve(&id);
    assert_eq!(balance(&f, &f.freelancer), 1_000);
    assert_eq!(c.get(&id).status, Status::Released);
}

#[test]
fn forged_attestation_signature_is_rejected() {
    let f = setup();
    let id = funded(&f);
    attestation_enable(&f, id);
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    f.env.ledger().set_timestamp(1_000);
    // Attacker signs the exact correct payload with the wrong key.
    let forged = sign_attestation(&f, ATTACKER_SEED, id, 0, TRACKING, 990, 1);
    assert!(c
        .try_attest_delivery(
            &id,
            &0,
            &BytesN::from_array(&f.env, &TRACKING),
            &990,
            &1,
            &forged,
        )
        .is_err());
    // Tampered oracle signature (one flipped byte).
    let mut tampered = sign_attestation(&f, ORACLE_SEED, id, 0, TRACKING, 990, 1).to_array();
    tampered[0] ^= 1;
    assert!(c
        .try_attest_delivery(
            &id,
            &0,
            &BytesN::from_array(&f.env, &TRACKING),
            &990,
            &1,
            &BytesN::from_array(&f.env, &tampered),
        )
        .is_err());
    // No state change, nonce not consumed: the genuine one still works.
    assert_eq!(c.get(&id).status, Status::Funded);
    assert_eq!(c.get_attestation_config(&id).unwrap().last_nonce, None);
    let sig = sign_attestation(&f, ORACLE_SEED, id, 0, TRACKING, 990, 1);
    c.attest_delivery(
        &id,
        &0,
        &BytesN::from_array(&f.env, &TRACKING),
        &990,
        &1,
        &sig,
    );
    assert_eq!(c.get(&id).status, Status::Delivered);
}

#[test]
fn replayed_attestation_is_rejected() {
    let f = setup();
    let arbitrator = Address::generate(&f.env);
    let id = milestone_escrow(&f, &arbitrator, &[400, 600], 100, 200, 0);
    attestation_enable(&f, id);
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    f.env.ledger().set_timestamp(1_000);
    let sig0 = sign_attestation(&f, ORACLE_SEED, id, 0, TRACKING, 990, 5);
    c.attest_delivery(
        &id,
        &0,
        &BytesN::from_array(&f.env, &TRACKING),
        &990,
        &5,
        &sig0,
    );
    // Exact replay on its own milestone: already delivered.
    assert_eq!(
        c.try_attest_delivery(
            &id,
            &0,
            &BytesN::from_array(&f.env, &TRACKING),
            &990,
            &5,
            &sig0
        ),
        Err(Ok(Error::InvalidState))
    );
    // Same signature replayed onto milestone 1: nonce already consumed.
    assert_eq!(
        c.try_attest_delivery(
            &id,
            &1,
            &BytesN::from_array(&f.env, &TRACKING),
            &990,
            &5,
            &sig0
        ),
        Err(Ok(Error::AttestationReplayed))
    );
    // Fresh valid signature for milestone 1 but a non-increasing nonce.
    let stale_nonce = sign_attestation(&f, ORACLE_SEED, id, 1, TRACKING, 995, 5);
    assert_eq!(
        c.try_attest_delivery(
            &id,
            &1,
            &BytesN::from_array(&f.env, &TRACKING),
            &995,
            &5,
            &stale_nonce
        ),
        Err(Ok(Error::AttestationReplayed))
    );
    // Increasing nonce succeeds; only milestone 0's funds can release.
    let sig1 = sign_attestation(&f, ORACLE_SEED, id, 1, TRACKING, 995, 6);
    c.attest_delivery(
        &id,
        &1,
        &BytesN::from_array(&f.env, &TRACKING),
        &995,
        &6,
        &sig1,
    );
    assert_eq!(c.get_milestone(&id, &1).status, MilestoneStatus::Delivered);
    assert_eq!(balance(&f, &f.freelancer), 0);
}

#[test]
fn attestation_for_wrong_escrow_is_rejected() {
    let f = setup();
    let id0 = funded(&f);
    let id1 = funded(&f);
    attestation_enable(&f, id0);
    attestation_enable(&f, id1);
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    f.env.ledger().set_timestamp(1_000);
    // Signature bound to escrow 0 presented to escrow 1 (same oracle,
    // same tracking hash, fresh nonce): escrow binding must reject it.
    let sig0 = sign_attestation(&f, ORACLE_SEED, id0, 0, TRACKING, 990, 1);
    assert!(c
        .try_attest_delivery(
            &id1,
            &0,
            &BytesN::from_array(&f.env, &TRACKING),
            &990,
            &1,
            &sig0
        )
        .is_err());
    assert_eq!(c.get(&id1).status, Status::Funded);
    assert_eq!(balance(&f, &f.freelancer), 0);
    // Each escrow accepts its own correctly bound attestation.
    c.attest_delivery(
        &id0,
        &0,
        &BytesN::from_array(&f.env, &TRACKING),
        &990,
        &1,
        &sig0,
    );
    let sig1 = sign_attestation(&f, ORACLE_SEED, id1, 0, TRACKING, 990, 1);
    c.attest_delivery(
        &id1,
        &0,
        &BytesN::from_array(&f.env, &TRACKING),
        &990,
        &1,
        &sig1,
    );
    assert_eq!(c.get(&id0).status, Status::Delivered);
    assert_eq!(c.get(&id1).status, Status::Delivered);
}

#[test]
fn attestation_wrong_tracking_stale_future_and_enable_rules() {
    let f = setup();
    let id = funded(&f);
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    f.env.ledger().set_timestamp(10_000);
    let sig = sign_attestation(&f, ORACLE_SEED, id, 0, TRACKING, 9_990, 1);
    // Not enabled yet.
    assert_eq!(
        c.try_attest_delivery(
            &id,
            &0,
            &BytesN::from_array(&f.env, &TRACKING),
            &9_990,
            &1,
            &sig
        ),
        Err(Ok(Error::AttestationNotEnabled))
    );
    // Enable validation: zero key, zero tracking, zero / over-long window.
    let zero = BytesN::from_array(&f.env, &[0u8; 32]);
    let tracking = BytesN::from_array(&f.env, &TRACKING);
    assert_eq!(
        c.try_enable_delivery_attestation(&id, &zero, &tracking, &3_600),
        Err(Ok(Error::InvalidAttestation))
    );
    assert_eq!(
        c.try_enable_delivery_attestation(&id, &oracle_pubkey(&f.env, ORACLE_SEED), &zero, &3_600),
        Err(Ok(Error::InvalidAttestation))
    );
    assert_eq!(
        c.try_enable_delivery_attestation(&id, &oracle_pubkey(&f.env, ORACLE_SEED), &tracking, &0),
        Err(Ok(Error::InvalidAttestation))
    );
    attestation_enable(&f, id);
    // One-shot: key/tracking cannot be replaced.
    assert_eq!(
        c.try_enable_delivery_attestation(
            &id,
            &oracle_pubkey(&f.env, ATTACKER_SEED),
            &tracking,
            &3_600
        ),
        Err(Ok(Error::AttestationAlreadyEnabled))
    );
    // Wrong tracking hash (typed, before signature check).
    assert_eq!(
        c.try_attest_delivery(
            &id,
            &0,
            &BytesN::from_array(&f.env, &[8u8; 32]),
            &9_990,
            &1,
            &sig
        ),
        Err(Ok(Error::InvalidAttestation))
    );
    // Stale: attested 7_200s ago, validity window is 3_600s.
    let stale = sign_attestation(&f, ORACLE_SEED, id, 0, TRACKING, 2_800, 1);
    assert_eq!(
        c.try_attest_delivery(&id, &0, &tracking, &2_800, &1, &stale),
        Err(Ok(Error::AttestationStale))
    );
    // Future beyond the 300s skew allowance.
    let future = sign_attestation(&f, ORACLE_SEED, id, 0, TRACKING, 10_301, 1);
    assert_eq!(
        c.try_attest_delivery(&id, &0, &tracking, &10_301, &1, &future),
        Err(Ok(Error::AttestationStale))
    );
    assert_eq!(c.get(&id).status, Status::Funded);
    // The in-window attestation still lands.
    c.attest_delivery(&id, &0, &tracking, &9_990, &1, &sig);
    assert_eq!(c.get(&id).status, Status::Delivered);
}

fn zk_enable_params(
    f: &Fixture,
    id: u64,
    alpha: BytesN<64>,
    beta: BytesN<128>,
    gamma: BytesN<128>,
    delta: BytesN<128>,
    ic: soroban_sdk::Vec<BytesN<64>>,
    commitments: soroban_sdk::Vec<BytesN<32>>,
) -> Result<Result<(), soroban_sdk::ConversionError>, Result<Error, soroban_sdk::InvokeError>> {
    EscrowLedgerClient::new(&f.env, &f.contract).try_enable_zk_release(
        &id,
        &alpha,
        &beta,
        &gamma,
        &delta,
        &ic,
        &commitments,
    )
}

fn zk_enable_ok(f: &Fixture, id: u64) {
    assert_eq!(
        zk_enable_params(
            f,
            id,
            hex_bytes(&f.env, ZK_VK_ALPHA),
            hex_bytes(&f.env, ZK_VK_BETA),
            hex_bytes(&f.env, ZK_VK_GAMMA),
            hex_bytes(&f.env, ZK_VK_DELTA),
            zk_vk_ic(&f.env),
            zk_commitments(&f.env),
        ),
        Ok(Ok(()))
    );
}

#[test]
fn zk_enable_rejects_identity_vk_points() {
    // An all-identity VK would make the pairing equation trivially true
    // for an identity proof: the gate must refuse it at enable time.
    let f = setup();
    let id = zk_funded(&f);
    let zero64 = BytesN::from_array(&f.env, &[0u8; 64]);
    let zero128 = BytesN::from_array(&f.env, &[0u8; 128]);
    let alpha = hex_bytes(&f.env, ZK_VK_ALPHA);
    let beta = hex_bytes(&f.env, ZK_VK_BETA);
    let gamma = hex_bytes(&f.env, ZK_VK_GAMMA);
    let delta = hex_bytes(&f.env, ZK_VK_DELTA);
    for (a, b, g, d) in [
        (zero64.clone(), beta.clone(), gamma.clone(), delta.clone()),
        (alpha.clone(), zero128.clone(), gamma.clone(), delta.clone()),
        (alpha.clone(), beta.clone(), zero128.clone(), delta.clone()),
        (alpha.clone(), beta.clone(), gamma.clone(), zero128.clone()),
    ] {
        assert_eq!(
            zk_enable_params(&f, id, a, b, g, d, zk_vk_ic(&f.env), zk_commitments(&f.env)),
            Err(Ok(Error::InvalidVerifyingKey))
        );
    }
    // Identity in any IC slot is likewise rejected.
    for slot in 0..4u32 {
        let mut ic = zk_vk_ic(&f.env);
        ic.set(slot, zero64.clone());
        assert_eq!(
            zk_enable_params(
                &f,
                id,
                alpha.clone(),
                beta.clone(),
                gamma.clone(),
                delta.clone(),
                ic,
                zk_commitments(&f.env),
            ),
            Err(Ok(Error::InvalidVerifyingKey))
        );
    }
    // Failed enables stored nothing and did not consume the one shot.
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    assert!(c.get_zk(&id).is_none());
    zk_enable_ok(&f, id);
    assert!(c.get_zk(&id).is_some());
}

#[test]
fn zk_enable_rejects_off_curve_and_noncanonical_g1() {
    let f = setup();
    let id = zk_funded(&f);
    let beta = hex_bytes(&f.env, ZK_VK_BETA);
    let gamma = hex_bytes(&f.env, ZK_VK_GAMMA);
    let delta = hex_bytes(&f.env, ZK_VK_DELTA);
    // Canonical coordinates but (almost certainly) not on the curve.
    let off_curve = BytesN::from_array(&f.env, &[1u8; 64]);
    assert_eq!(
        zk_enable_params(
            &f,
            id,
            off_curve.clone(),
            beta.clone(),
            gamma.clone(),
            delta.clone(),
            zk_vk_ic(&f.env),
            zk_commitments(&f.env),
        ),
        Err(Ok(Error::InvalidVerifyingKey))
    );
    // x coordinate exactly p: non-canonical Fp element.
    let noncanonical = chunked::<64>(&f.env, BN254_FP_MODULUS);
    assert_eq!(
        zk_enable_params(
            &f,
            id,
            noncanonical,
            beta.clone(),
            gamma.clone(),
            delta.clone(),
            zk_vk_ic(&f.env),
            zk_commitments(&f.env),
        ),
        Err(Ok(Error::InvalidVerifyingKey))
    );
    // Off-curve point hidden in an IC slot.
    let mut ic = zk_vk_ic(&f.env);
    ic.set(2, off_curve);
    assert_eq!(
        zk_enable_params(
            &f,
            id,
            hex_bytes(&f.env, ZK_VK_ALPHA),
            beta,
            gamma,
            delta,
            ic,
            zk_commitments(&f.env),
        ),
        Err(Ok(Error::InvalidVerifyingKey))
    );
    zk_enable_ok(&f, id);
}

#[test]
fn zk_enable_rejects_noncanonical_g2_and_commitments() {
    let f = setup();
    let id = zk_funded(&f);
    let alpha = hex_bytes(&f.env, ZK_VK_ALPHA);
    let gamma = hex_bytes(&f.env, ZK_VK_GAMMA);
    let delta = hex_bytes(&f.env, ZK_VK_DELTA);
    // G2 beta with a coordinate chunk equal to p.
    assert_eq!(
        zk_enable_params(
            &f,
            id,
            alpha.clone(),
            chunked::<128>(&f.env, BN254_FP_MODULUS),
            gamma.clone(),
            delta.clone(),
            zk_vk_ic(&f.env),
            zk_commitments(&f.env),
        ),
        Err(Ok(Error::InvalidVerifyingKey))
    );
    let beta = hex_bytes(&f.env, ZK_VK_BETA);
    // Commitment exactly r (aliases 0 as a public input), all-ones
    // (above r), and zero are all malformed.
    for bad in [
        BytesN::from_array(&f.env, &BN254_FR_MODULUS),
        BytesN::from_array(&f.env, &[0xffu8; 32]),
        BytesN::from_array(&f.env, &[0u8; 32]),
    ] {
        let commitments = soroban_sdk::vec![&f.env, bad, hex_bytes(&f.env, ZK_COMMITMENT1)];
        assert_eq!(
            zk_enable_params(
                &f,
                id,
                alpha.clone(),
                beta.clone(),
                gamma.clone(),
                delta.clone(),
                zk_vk_ic(&f.env),
                commitments,
            ),
            Err(Ok(Error::InvalidVerifyingKey))
        );
    }
    zk_enable_ok(&f, id);
}

#[test]
fn zk_claim_rejects_identity_and_malformed_proof_points() {
    let f = setup();
    let id = zk_funded(&f);
    zk_enable(&f, id);
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    c.deliver_milestone(&id, &0, &BytesN::from_array(&f.env, &[1u8; 32]));
    let a = hex_bytes(&f.env, ZK_PROOF0_A);
    let b = hex_bytes(&f.env, ZK_PROOF0_B);
    let cc = hex_bytes(&f.env, ZK_PROOF0_C);
    let zero64 = BytesN::from_array(&f.env, &[0u8; 64]);
    let zero128 = BytesN::from_array(&f.env, &[0u8; 128]);
    let off_curve = BytesN::from_array(&f.env, &[1u8; 64]);
    let noncanonical64 = chunked::<64>(&f.env, BN254_FP_MODULUS);
    let noncanonical128 = chunked::<128>(&f.env, BN254_FP_MODULUS);
    // Identity A/B/C, off-curve A/C, non-canonical A/B: all a clean
    // InvalidProof, never a trap, and no funds move.
    for (pa, pb, pc) in [
        (zero64.clone(), b.clone(), cc.clone()),
        (a.clone(), zero128, cc.clone()),
        (a.clone(), b.clone(), zero64),
        (off_curve.clone(), b.clone(), cc.clone()),
        (a.clone(), b.clone(), off_curve),
        (noncanonical64, b.clone(), cc.clone()),
        (a.clone(), noncanonical128, cc.clone()),
    ] {
        assert_eq!(
            c.try_claim_with_zk_proof(&id, &0, &pa, &pb, &pc),
            Err(Ok(Error::InvalidProof))
        );
        assert_eq!(balance(&f, &f.freelancer), 0);
        assert_eq!(balance(&f, &f.contract), 1_000);
    }
    // Rejected attempts did not consume the milestone: the honest proof
    // still pays exactly once.
    c.claim_with_zk_proof(&id, &0, &a, &b, &cc);
    assert_eq!(balance(&f, &f.freelancer), 600);
}

#[test]
fn zk_tampered_vk_rejects_valid_proof() {
    // Each variant stores well-formed points (enable succeeds) but is not
    // the VK the proof was made under: verification must fail.
    let alpha_hex = ZK_VK_ALPHA;
    for variant in 0..5 {
        let f = setup();
        let id = zk_funded(&f);
        let mut alpha = hex_bytes(&f.env, alpha_hex);
        let mut beta = hex_bytes(&f.env, ZK_VK_BETA);
        let mut gamma = hex_bytes(&f.env, ZK_VK_GAMMA);
        let mut delta = hex_bytes(&f.env, ZK_VK_DELTA);
        let mut ic = zk_vk_ic(&f.env);
        match variant {
            0 => alpha = hex_bytes(&f.env, ZK_VK_IC0), // alpha replaced
            1 => core::mem::swap(&mut beta, &mut gamma), // beta/gamma swap
            2 => delta = hex_bytes(&f.env, ZK_VK_BETA), // delta replaced
            3 => {
                // IC order swapped: public inputs bind to wrong slots.
                let ic1 = ic.get(1).unwrap();
                let ic2 = ic.get(2).unwrap();
                ic.set(1, ic2);
                ic.set(2, ic1);
            }
            _ => ic.set(0, hex_bytes(&f.env, ZK_VK_IC1)), // constant term replaced
        }
        assert_eq!(
            zk_enable_params(
                &f,
                id,
                alpha,
                beta,
                gamma,
                delta,
                ic,
                zk_commitments(&f.env)
            ),
            Ok(Ok(()))
        );
        let c = EscrowLedgerClient::new(&f.env, &f.contract);
        c.deliver_milestone(&id, &0, &BytesN::from_array(&f.env, &[1u8; 32]));
        assert_eq!(
            c.try_claim_with_zk_proof(
                &id,
                &0,
                &hex_bytes(&f.env, ZK_PROOF0_A),
                &hex_bytes(&f.env, ZK_PROOF0_B),
                &hex_bytes(&f.env, ZK_PROOF0_C),
            ),
            Err(Ok(Error::InvalidProof)),
            "tampered VK variant {variant} must reject the honest proof"
        );
        assert_eq!(balance(&f, &f.freelancer), 0);
    }
}

#[test]
fn zk_wrong_public_inputs_are_rejected() {
    // Commitments swapped between milestones: proof0's commitment public
    // input no longer matches what is stored for milestone 0.
    let f = setup();
    let id = zk_funded(&f);
    let swapped = soroban_sdk::vec![
        &f.env,
        hex_bytes(&f.env, ZK_COMMITMENT1),
        hex_bytes(&f.env, ZK_COMMITMENT0),
    ];
    assert_eq!(
        zk_enable_params(
            &f,
            id,
            hex_bytes(&f.env, ZK_VK_ALPHA),
            hex_bytes(&f.env, ZK_VK_BETA),
            hex_bytes(&f.env, ZK_VK_GAMMA),
            hex_bytes(&f.env, ZK_VK_DELTA),
            zk_vk_ic(&f.env),
            swapped,
        ),
        Ok(Ok(()))
    );
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    c.deliver_milestone(&id, &0, &BytesN::from_array(&f.env, &[1u8; 32]));
    assert_eq!(
        c.try_claim_with_zk_proof(
            &id,
            &0,
            &hex_bytes(&f.env, ZK_PROOF0_A),
            &hex_bytes(&f.env, ZK_PROOF0_B),
            &hex_bytes(&f.env, ZK_PROOF0_C),
        ),
        Err(Ok(Error::InvalidProof))
    );

    // Same commitment stored for both milestones: proof0 still cannot pay
    // milestone 1, because the milestone index is itself a public input.
    let f = setup();
    let id = zk_funded(&f);
    let duplicated = soroban_sdk::vec![
        &f.env,
        hex_bytes(&f.env, ZK_COMMITMENT0),
        hex_bytes(&f.env, ZK_COMMITMENT0),
    ];
    assert_eq!(
        zk_enable_params(
            &f,
            id,
            hex_bytes(&f.env, ZK_VK_ALPHA),
            hex_bytes(&f.env, ZK_VK_BETA),
            hex_bytes(&f.env, ZK_VK_GAMMA),
            hex_bytes(&f.env, ZK_VK_DELTA),
            zk_vk_ic(&f.env),
            duplicated,
        ),
        Ok(Ok(()))
    );
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    c.deliver_milestone(&id, &1, &BytesN::from_array(&f.env, &[2u8; 32]));
    assert_eq!(
        c.try_claim_with_zk_proof(
            &id,
            &1,
            &hex_bytes(&f.env, ZK_PROOF0_A),
            &hex_bytes(&f.env, ZK_PROOF0_B),
            &hex_bytes(&f.env, ZK_PROOF0_C),
        ),
        Err(Ok(Error::InvalidProof))
    );
    assert_eq!(balance(&f, &f.freelancer), 0);
}

#[test]
fn zk_proof_elements_swapped_across_proofs_are_rejected() {
    let f = setup();
    let id = zk_funded(&f);
    zk_enable(&f, id);
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    c.deliver_milestone(&id, &0, &BytesN::from_array(&f.env, &[1u8; 32]));
    let a0 = hex_bytes(&f.env, ZK_PROOF0_A);
    let b0 = hex_bytes(&f.env, ZK_PROOF0_B);
    let c0 = hex_bytes(&f.env, ZK_PROOF0_C);
    // A from proof1, B from proof1, and A/C swapped within proof0.
    for (pa, pb, pc) in [
        (hex_bytes(&f.env, ZK_PROOF1_A), b0.clone(), c0.clone()),
        (a0.clone(), hex_bytes(&f.env, ZK_PROOF1_B), c0.clone()),
        (c0.clone(), b0.clone(), a0.clone()),
    ] {
        assert_eq!(
            c.try_claim_with_zk_proof(&id, &0, &pa, &pb, &pc),
            Err(Ok(Error::InvalidProof))
        );
    }
    assert_eq!(balance(&f, &f.freelancer), 0);
    assert_eq!(balance(&f, &f.contract), 1_000);
}

#[test]
fn zk_spent_proof_nullifier_and_state_gates() {
    // Milestone paid via client approval: its (still valid) ZK proof is
    // spent — the Paid status is the nullifier, no double pay.
    let f = setup();
    let id = zk_funded(&f);
    zk_enable(&f, id);
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    c.deliver_milestone(&id, &0, &BytesN::from_array(&f.env, &[1u8; 32]));
    c.approve_milestone(&id, &0);
    assert_eq!(balance(&f, &f.freelancer), 600);
    assert_eq!(
        c.try_claim_with_zk_proof(
            &id,
            &0,
            &hex_bytes(&f.env, ZK_PROOF0_A),
            &hex_bytes(&f.env, ZK_PROOF0_B),
            &hex_bytes(&f.env, ZK_PROOF0_C),
        ),
        Err(Ok(Error::InvalidState))
    );
    assert_eq!(balance(&f, &f.freelancer), 600);
    // Out-of-range milestone and unknown escrow are NotFound, not a pay.
    assert_eq!(
        c.try_claim_with_zk_proof(
            &id,
            &7,
            &hex_bytes(&f.env, ZK_PROOF0_A),
            &hex_bytes(&f.env, ZK_PROOF0_B),
            &hex_bytes(&f.env, ZK_PROOF0_C),
        ),
        Err(Ok(Error::NotFound))
    );
    assert_eq!(
        c.try_claim_with_zk_proof(
            &99,
            &0,
            &hex_bytes(&f.env, ZK_PROOF0_A),
            &hex_bytes(&f.env, ZK_PROOF0_B),
            &hex_bytes(&f.env, ZK_PROOF0_C),
        ),
        Err(Ok(Error::NotFound))
    );

    // Dispute locks the escrow: even the honest proof cannot pay while
    // disputed; only the arbitrator's ruling moves funds.
    let f = setup();
    let id = zk_funded(&f);
    zk_enable(&f, id);
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    c.deliver_milestone(&id, &0, &BytesN::from_array(&f.env, &[1u8; 32]));
    c.dispute(&id, &f.client);
    assert_eq!(
        c.try_claim_with_zk_proof(
            &id,
            &0,
            &hex_bytes(&f.env, ZK_PROOF0_A),
            &hex_bytes(&f.env, ZK_PROOF0_B),
            &hex_bytes(&f.env, ZK_PROOF0_C),
        ),
        Err(Ok(Error::InvalidState))
    );
    assert_eq!(balance(&f, &f.freelancer), 0);
    assert_eq!(balance(&f, &f.contract), 1_000);
}

#[test]
fn zk_enable_rejected_on_disputed_and_terminal_escrows() {
    // Disputed escrow: gate cannot be enabled mid-dispute.
    let f = setup();
    let id = zk_funded(&f);
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    c.deliver_milestone(&id, &0, &BytesN::from_array(&f.env, &[1u8; 32]));
    c.dispute(&id, &f.client);
    assert_eq!(
        zk_enable_params(
            &f,
            id,
            hex_bytes(&f.env, ZK_VK_ALPHA),
            hex_bytes(&f.env, ZK_VK_BETA),
            hex_bytes(&f.env, ZK_VK_GAMMA),
            hex_bytes(&f.env, ZK_VK_DELTA),
            zk_vk_ic(&f.env),
            zk_commitments(&f.env),
        ),
        Err(Ok(Error::InvalidState))
    );
    assert!(c.get_zk(&id).is_none());

    // Fully released escrow: enabling afterwards is meaningless, rejected.
    let f = setup();
    let id = zk_funded(&f);
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    c.deliver_milestone(&id, &0, &BytesN::from_array(&f.env, &[1u8; 32]));
    c.approve_milestone(&id, &0);
    c.deliver_milestone(&id, &1, &BytesN::from_array(&f.env, &[2u8; 32]));
    c.approve_milestone(&id, &1);
    assert_eq!(c.get(&id).status, Status::Released);
    assert_eq!(
        zk_enable_params(
            &f,
            id,
            hex_bytes(&f.env, ZK_VK_ALPHA),
            hex_bytes(&f.env, ZK_VK_BETA),
            hex_bytes(&f.env, ZK_VK_GAMMA),
            hex_bytes(&f.env, ZK_VK_DELTA),
            zk_vk_ic(&f.env),
            zk_commitments(&f.env),
        ),
        Err(Ok(Error::InvalidState))
    );
}

#[test]
fn zk_off_curve_g2_proof_b_rejected_without_paying() {
    // Soroban has no G2 on-curve host check, so a canonical-but-off-curve
    // proof_b passes our pre-checks and reaches pairing_check. Observed
    // host behavior (pinned here): the host aborts the invocation
    // (InvokeError::Abort), not a clean InvalidProof. The abort reverts
    // everything, so no funds move; if a future host returns false
    // instead, this test fails loudly rather than the assumption
    // silently rotting.
    let f = setup();
    let id = zk_funded(&f);
    zk_enable(&f, id);
    let c = EscrowLedgerClient::new(&f.env, &f.contract);
    c.deliver_milestone(&id, &0, &BytesN::from_array(&f.env, &[1u8; 32]));
    // x = (c1=0, c0=1), y = (c1=0, c0=1): canonical, non-identity,
    // not a valid G2 point.
    let mut b = [0u8; 128];
    b[63] = 1;
    b[127] = 1;
    assert_eq!(
        c.try_claim_with_zk_proof(
            &id,
            &0,
            &hex_bytes(&f.env, ZK_PROOF0_A),
            &BytesN::from_array(&f.env, &b),
            &hex_bytes(&f.env, ZK_PROOF0_C),
        ),
        Err(Err(soroban_sdk::InvokeError::Abort))
    );
    assert_eq!(balance(&f, &f.freelancer), 0);
    assert_eq!(balance(&f, &f.contract), 1_000);
    // Honest proof still pays afterwards.
    c.claim_with_zk_proof(
        &id,
        &0,
        &hex_bytes(&f.env, ZK_PROOF0_A),
        &hex_bytes(&f.env, ZK_PROOF0_B),
        &hex_bytes(&f.env, ZK_PROOF0_C),
    );
    assert_eq!(balance(&f, &f.freelancer), 600);
}
use ed25519_dalek::{Signer, SigningKey};
const ORACLE_SEED: [u8; 32] = [42u8; 32];
const ATTACKER_SEED: [u8; 32] = [99u8; 32];
const TRACKING: [u8; 32] = [7u8; 32];
fn chunked<const N: usize>(env: &Env, chunk: [u8; 32]) -> BytesN<N> { let mut out=[0u8;N]; out[..32].copy_from_slice(&chunk); BytesN::from_array(env,&out) }
const BN254_FP_MODULUS: [u8;32]=[0x30,0x64,0x4e,0x72,0xe1,0x31,0xa0,0x29,0xb8,0x50,0x45,0xb6,0x81,0x81,0x58,0x5d,0x97,0x81,0x6a,0x91,0x68,0x71,0xca,0x8d,0x3c,0x20,0x8c,0x16,0xd8,0x7c,0xfd,0x47];
const BN254_FR_MODULUS: [u8;32]=[0x30,0x64,0x4e,0x72,0xe1,0x31,0xa0,0x29,0xb8,0x50,0x45,0xb6,0x81,0x81,0x58,0x5d,0x28,0x33,0xe8,0x48,0x79,0xb9,0x70,0x91,0x43,0xe1,0xf5,0x93,0xf0,0x00,0x00,0x01];
