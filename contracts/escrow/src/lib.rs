#![no_std]
//! Stellar Escrow Ledger — fixed-price service escrow on Soroban.
//!
//! A client funds an escrow in a Stellar token (testnet XLM via its SAC).
//! The freelancer submits a deliverable hash as evidence per milestone.
//! Funds release milestone by milestone on client approval, or after a
//! timelock + optimistic challenge window once evidence is submitted, so a
//! silent client can't strand the freelancer. If no evidence arrives before
//! the refund deadline, the client can reclaim what is still locked.
//! Either party may raise a dispute, which locks the remaining balance
//! until a named arbitrator rules a basis-point split. Every state change
//! emits an event, so the full lifecycle is traceable by transaction hash —
//! an auditable evidence ledger, not a handshake.
//!
//! Design patterns (fresh implementation, no external protocol integrated):
//! - Milestone / partial release: the staged-payment pattern used by
//!   freelance marketplaces, implemented here as an on-chain milestone list.
//! - Dispute lock + named arbitrator: inspired by arbitrated-escrow designs
//!   such as Kleros Escrow, but this contract has a single named arbitrator
//!   address chosen at creation — there is no Kleros court, juror staking,
//!   or PNK integration.
//! - Optimistic challenge window: inspired by UMA's optimistic oracle
//!   pattern (assert, wait out a challenge window, settle if unchallenged),
//!   but there is no UMA integration, bond, or token-holder vote; a
//!   challenge here is the dispute path above.
//!
//! The original single-payment API (`create` / `deliver` / `approve` /
//! `claim` / `refund`) is preserved: `create` is a one-milestone escrow
//! with no arbitrator and a zero challenge window, and the legacy calls act
//! on the earliest actionable milestone.
//!
//! ZK acceptance-code release (buyer-seller delivery escrow): the buyer
//! (client) may enable a Groth16/BN254 acceptance gate on an escrow by
//! storing a verifying key plus one MiMC-7 commitment per milestone. On
//! delivery the buyer hands the seller (freelancer) a high-entropy
//! acceptance code off-chain; the seller releases the milestone by
//! proving in zero knowledge that they know the secret behind that
//! milestone's commitment (bound to escrow id + milestone index). The
//! code itself never appears on-chain, so it cannot be copied from the
//! chain and replayed the way a hashlock preimage can. Verification runs
//! on-chain via Soroban's BN254 host functions (`g1_msm`,
//! `pairing_check`); the off-chain prover is `tools/zk-prover`.
//!
//! Signed delivery attestation (carrier/oracle): plain `deliver` is the
//! freelancer's own assertion. When the buyer enables attestation before
//! any delivery, that path is closed for the escrow and a milestone can
//! only be marked delivered by an Ed25519 signature from the registered
//! carrier/oracle key over a payload binding this contract, escrow id,
//! milestone, the registered tracking hash, the oracle's delivery
//! timestamp, and a strictly increasing nonce (replay protection).
//! Anyone may relay the signed attestation; the signature is the
//! authorization. Attestation records a delivery claim — it does not
//! pay: buyer approval, the timelock + challenge window, dispute, and
//! the ZK path keep governing release. Trust model and limits:
//! `docs/delivery-attestation.md`.

use soroban_sdk::{
    contract, contracterror, contractevent, contractimpl, contracttype,
    crypto::bn254::{Bn254Fr, Bn254G1Affine, Bn254G2Affine},
    token, vec, Address, Bytes, BytesN, Env, Vec, U256,
};

#[contracterror]
#[derive(Copy, Clone, Debug, Eq, PartialEq, PartialOrd, Ord)]
#[repr(u32)]
pub enum Error {
    NotFound = 1,
    InvalidAmount = 2,
    InvalidState = 3,
    TimelockNotReached = 4,
    RefundNotAvailable = 5,
    SameParty = 6,
    InvalidMilestones = 7,
    NoArbitrator = 8,
    NotArbitrator = 9,
    InvalidSplit = 10,
    ChallengeWindowOpen = 11,
    NotParty = 12,
    ZkNotEnabled = 13,
    InvalidProof = 14,
    ZkAlreadyEnabled = 15,
    InvalidVerifyingKey = 16,
    AttestationNotEnabled = 17,
    AttestationAlreadyEnabled = 18,
    /// Zero oracle key / tracking hash, out-of-range validity window, or
    /// a tracking hash that does not match the registered one.
    InvalidAttestation = 19,
    /// Nonce not strictly greater than the last consumed nonce.
    AttestationReplayed = 20,
    /// Oracle timestamp too old for the validity window, or too far in
    /// the future for the allowed clock skew.
    AttestationStale = 21,
    /// Self-asserted `deliver` on an attestation-enabled escrow.
    AttestationRequired = 22,
}

#[contracttype]
#[derive(Clone, Debug, Eq, PartialEq)]
pub enum Status {
    Funded,
    Delivered,
    Released,
    Refunded,
    /// Locked by a dispute; only the arbitrator's ruling can move funds.
    Disputed,
    /// Closed by an arbitrator ruling that split the remaining balance.
    Settled,
}

#[contracttype]
#[derive(Clone, Debug, Eq, PartialEq)]
pub enum MilestoneStatus {
    Pending,
    Delivered,
    Paid,
}

#[contracttype]
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Milestone {
    pub amount: i128,
    pub status: MilestoneStatus,
    pub deliverable_hash: Option<BytesN<32>>,
    pub delivered_at: Option<u64>,
}

#[contracttype]
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Escrow {
    pub client: Address,
    pub freelancer: Address,
    /// Named arbitrator for disputes; `None` disables the dispute path.
    pub arbitrator: Option<Address>,
    pub token: Address,
    /// Total funded amount (sum of all milestones).
    pub amount: i128,
    /// Cumulative amount already paid to the freelancer.
    pub released_amount: i128,
    pub status: Status,
    pub milestones: Vec<Milestone>,
    /// Ledger timestamp after which the freelancer may claim a delivered
    /// milestone without client approval (challenge window must also pass).
    pub release_after: u64,
    /// Ledger timestamp after which the client may refund the still-locked
    /// balance if no milestone is awaiting approval.
    pub refund_after: u64,
    /// Optimistic challenge window in seconds, counted from each
    /// milestone's delivery. During the window the client may dispute;
    /// after it (and `release_after`) the freelancer may claim.
    pub challenge_window: u64,
}

/// Groth16 verifying key + per-milestone acceptance commitments for the
/// ZK release path. Points use Soroban's BN254 serialization
/// (Ethereum-compatible): G1 = 64 bytes be(X)||be(Y), G2 = 128 bytes
/// be(x.c1)||be(x.c0)||be(y.c1)||be(y.c0). `vk_ic` holds one G1 point per
/// public input plus the constant term: public inputs are
/// [commitment, escrow_id, milestone], so `vk_ic.len()` must be 4.
/// Each commitment is a canonical BN254 scalar-field element (32-byte
/// big-endian, value < r): MiMC7(MiMC7(MiMC7(secret) + escrow_id) +
/// milestone). See `tools/zk-prover` for the circuit and prover.
#[contracttype]
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct ZkAcceptance {
    pub vk_alpha: BytesN<64>,
    pub vk_beta: BytesN<128>,
    pub vk_gamma: BytesN<128>,
    pub vk_delta: BytesN<128>,
    pub vk_ic: Vec<BytesN<64>>,
    /// One commitment per milestone, same order as `Escrow::milestones`.
    pub commitments: Vec<BytesN<32>>,
}

/// Carrier/oracle delivery-attestation gate for an escrow, registered by
/// the buyer before any delivery and one-shot (key and tracking hash can
/// never be swapped mid-escrow). `tracking_hash` is a hash of the carrier
/// tracking identifier, so the identifier itself stays off-chain.
/// `last_nonce` is the highest consumed attestation nonce; each new
/// attestation must carry a strictly greater one.
#[contracttype]
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct DeliveryAttestationConfig {
    pub oracle_pubkey: BytesN<32>,
    pub tracking_hash: BytesN<32>,
    /// Max age in seconds of the oracle timestamp at submission
    /// (1..=30 days), so a leaked signature cannot be used forever.
    pub max_age_secs: u64,
    pub last_nonce: Option<u64>,
}

/// What an accepted attestation claimed, kept per milestone as evidence.
/// `attested_at` is the oracle's signed delivery timestamp;
/// `recorded_at` is the ledger timestamp when it was submitted (the
/// milestone's challenge window counts from `recorded_at`, so a
/// backdated oracle timestamp cannot skip the window).
#[contracttype]
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct DeliveryAttestationRecord {
    pub oracle_pubkey: BytesN<32>,
    pub tracking_hash: BytesN<32>,
    pub attested_at: u64,
    pub recorded_at: u64,
    pub nonce: u64,
}

#[contracttype]
enum DataKey {
    NextId,
    Escrow(u64),
    /// ZK acceptance gate for an escrow, present only once enabled.
    Zk(u64),
    /// Delivery-attestation gate for an escrow, once enabled.
    AttestationConfig(u64),
    /// Accepted attestation evidence: (escrow id, milestone).
    AttestationRecord(u64, u32),
}

#[contractevent]
pub struct Created {
    #[topic]
    pub id: u64,
    pub client: Address,
    pub freelancer: Address,
    pub amount: i128,
}

#[contractevent]
pub struct Delivered {
    #[topic]
    pub id: u64,
    pub deliverable_hash: BytesN<32>,
}

#[contractevent]
pub struct MilestoneDelivered {
    #[topic]
    pub id: u64,
    pub milestone: u32,
    pub deliverable_hash: BytesN<32>,
}

#[contractevent]
pub struct MilestoneReleased {
    #[topic]
    pub id: u64,
    pub milestone: u32,
    pub to: Address,
    pub amount: i128,
    pub via_timelock: bool,
}

#[contractevent]
pub struct Released {
    #[topic]
    pub id: u64,
    pub to: Address,
    pub amount: i128,
    pub via_timelock: bool,
}

#[contractevent]
pub struct Refunded {
    #[topic]
    pub id: u64,
    pub to: Address,
    pub amount: i128,
}

#[contractevent]
pub struct Disputed {
    #[topic]
    pub id: u64,
    pub by: Address,
    /// Balance locked by the dispute (total minus already released).
    pub locked_amount: i128,
}

#[contractevent]
pub struct ZkEnabled {
    #[topic]
    pub id: u64,
    pub milestones: u32,
}

#[contractevent]
pub struct ZkProofVerified {
    #[topic]
    pub id: u64,
    pub milestone: u32,
}

#[contractevent]
pub struct AttestationEnabled {
    #[topic]
    pub id: u64,
    pub oracle_pubkey: BytesN<32>,
    pub tracking_hash: BytesN<32>,
}

#[contractevent]
pub struct DeliveryAttested {
    #[topic]
    pub id: u64,
    pub milestone: u32,
    pub tracking_hash: BytesN<32>,
    pub attested_at: u64,
    pub nonce: u64,
}

#[contractevent]
pub struct Ruled {
    #[topic]
    pub id: u64,
    pub arbitrator: Address,
    /// Freelancer share of the locked balance, in basis points (0..=10000).
    pub freelancer_bps: u32,
    pub freelancer_amount: i128,
    pub client_amount: i128,
}

#[contract]
pub struct EscrowLedger;

#[contractimpl]
impl EscrowLedger {
    /// Fund a single-payment escrow (original API). Transfers `amount` of
    /// `token` from client into this contract and returns the escrow id.
    /// No arbitrator, zero challenge window: the timelock governs claims.
    pub fn create(
        env: Env,
        client: Address,
        freelancer: Address,
        token: Address,
        amount: i128,
        release_after: u64,
        refund_after: u64,
    ) -> Result<u64, Error> {
        let mut amounts = Vec::new(&env);
        amounts.push_back(amount);
        Self::create_inner(
            &env,
            client,
            freelancer,
            None,
            token,
            amounts,
            release_after,
            refund_after,
            0,
        )
    }

    /// Fund a milestone escrow with a named arbitrator and an optimistic
    /// challenge window. `milestone_amounts` must be non-empty, each entry
    /// positive; the client funds their sum up front. Milestones release
    /// independently (partial release), either party may dispute the
    /// still-locked balance, and the arbitrator settles a dispute with a
    /// basis-point split.
    pub fn create_milestone_escrow(
        env: Env,
        client: Address,
        freelancer: Address,
        arbitrator: Address,
        token: Address,
        milestone_amounts: Vec<i128>,
        release_after: u64,
        refund_after: u64,
        challenge_window: u64,
    ) -> Result<u64, Error> {
        Self::create_inner(
            &env,
            client,
            freelancer,
            Some(arbitrator),
            token,
            milestone_amounts,
            release_after,
            refund_after,
            challenge_window,
        )
    }

    /// Freelancer submits evidence for the earliest pending milestone.
    pub fn deliver(env: Env, id: u64, deliverable_hash: BytesN<32>) -> Result<(), Error> {
        let escrow = Self::load(&env, id)?;
        let index =
            Self::first_index(&escrow, MilestoneStatus::Pending).ok_or(Error::InvalidState)?;
        Self::deliver_inner(&env, id, index, deliverable_hash)
    }

    /// Freelancer submits the deliverable evidence hash for one milestone.
    pub fn deliver_milestone(
        env: Env,
        id: u64,
        milestone: u32,
        deliverable_hash: BytesN<32>,
    ) -> Result<(), Error> {
        Self::deliver_inner(&env, id, milestone, deliverable_hash)
    }

    /// Client approves the earliest delivered milestone; it pays out
    /// (partial release when later milestones remain).
    pub fn approve(env: Env, id: u64) -> Result<(), Error> {
        let escrow = Self::load(&env, id)?;
        let index =
            Self::first_index(&escrow, MilestoneStatus::Delivered).ok_or(Error::InvalidState)?;
        Self::approve_inner(&env, id, index)
    }

    /// Client approves one delivered milestone.
    pub fn approve_milestone(env: Env, id: u64, milestone: u32) -> Result<(), Error> {
        Self::approve_inner(&env, id, milestone)
    }

    /// Freelancer claims the earliest delivered milestone once both the
    /// timelock and its challenge window have passed unchallenged.
    pub fn claim(env: Env, id: u64) -> Result<(), Error> {
        let escrow = Self::load(&env, id)?;
        let index =
            Self::first_index(&escrow, MilestoneStatus::Delivered).ok_or(Error::InvalidState)?;
        Self::claim_inner(&env, id, index)
    }

    /// Freelancer claims one delivered milestone after its windows pass.
    pub fn claim_milestone(env: Env, id: u64, milestone: u32) -> Result<(), Error> {
        Self::claim_inner(&env, id, milestone)
    }

    /// Either party raises a dispute, locking the still-unreleased balance.
    /// While disputed, deliver/approve/claim/refund all revert; only the
    /// named arbitrator's `rule` can move funds. Requires an arbitrator
    /// (milestone escrows); terminal escrows cannot be disputed.
    pub fn dispute(env: Env, id: u64, caller: Address) -> Result<(), Error> {
        caller.require_auth();
        let mut escrow = Self::load(&env, id)?;
        if caller != escrow.client && caller != escrow.freelancer {
            return Err(Error::NotParty);
        }
        if escrow.arbitrator.is_none() {
            return Err(Error::NoArbitrator);
        }
        if escrow.status != Status::Funded && escrow.status != Status::Delivered {
            return Err(Error::InvalidState);
        }
        let locked_amount = escrow.amount - escrow.released_amount;
        escrow.status = Status::Disputed;
        env.storage()
            .persistent()
            .set(&DataKey::Escrow(id), &escrow);
        Disputed {
            id,
            by: caller,
            locked_amount,
        }
        .publish(&env);
        Ok(())
    }

    /// Arbitrator settles a dispute: `freelancer_bps` basis points
    /// (0..=10000) of the locked balance go to the freelancer, the rest
    /// (including integer-division dust) returns to the client. Milestones
    /// already paid are untouched. Terminal: status becomes `Settled`.
    pub fn rule(env: Env, id: u64, caller: Address, freelancer_bps: u32) -> Result<(), Error> {
        caller.require_auth();
        let mut escrow = Self::load(&env, id)?;
        match &escrow.arbitrator {
            Some(arbitrator) if *arbitrator == caller => {}
            Some(_) => return Err(Error::NotArbitrator),
            None => return Err(Error::NoArbitrator),
        }
        if escrow.status != Status::Disputed {
            return Err(Error::InvalidState);
        }
        if freelancer_bps > 10_000 {
            return Err(Error::InvalidSplit);
        }
        let locked = escrow.amount - escrow.released_amount;
        let freelancer_amount = locked
            .checked_mul(freelancer_bps as i128)
            .ok_or(Error::InvalidAmount)?
            / 10_000;
        let client_amount = locked - freelancer_amount;
        escrow.released_amount += freelancer_amount;
        escrow.status = Status::Settled;
        env.storage()
            .persistent()
            .set(&DataKey::Escrow(id), &escrow);
        let token_client = token::Client::new(&env, &escrow.token);
        if freelancer_amount > 0 {
            token_client.transfer(
                &env.current_contract_address(),
                &escrow.freelancer,
                &freelancer_amount,
            );
        }
        if client_amount > 0 {
            token_client.transfer(
                &env.current_contract_address(),
                &escrow.client,
                &client_amount,
            );
        }
        Ruled {
            id,
            arbitrator: caller,
            freelancer_bps,
            freelancer_amount,
            client_amount,
        }
        .publish(&env);
        Ok(())
    }

    /// Buyer enables the ZK acceptance-code gate on an escrow: stores the
    /// Groth16 verifying key and one acceptance commitment per milestone.
    /// One-shot (cannot be replaced once set) and only while the escrow is
    /// live. The buyer generates the key material and commitments with
    /// `tools/zk-prover` and keeps the acceptance code secret until the
    /// delivery is accepted.
    pub fn enable_zk_release(
        env: Env,
        id: u64,
        vk_alpha: BytesN<64>,
        vk_beta: BytesN<128>,
        vk_gamma: BytesN<128>,
        vk_delta: BytesN<128>,
        vk_ic: Vec<BytesN<64>>,
        commitments: Vec<BytesN<32>>,
    ) -> Result<(), Error> {
        let escrow = Self::load(&env, id)?;
        escrow.client.require_auth();
        if escrow.status != Status::Funded && escrow.status != Status::Delivered {
            return Err(Error::InvalidState);
        }
        if env.storage().persistent().has(&DataKey::Zk(id)) {
            return Err(Error::ZkAlreadyEnabled);
        }
        // 3 public inputs [commitment, escrow_id, milestone] + constant term.
        if vk_ic.len() != 4 || commitments.len() != escrow.milestones.len() {
            return Err(Error::InvalidVerifyingKey);
        }
        // Reject degenerate/malformed key material at enable time. This is
        // one-shot storage: a garbage key accepted here would brick the ZK
        // path permanently (every later claim traps or fails), and an
        // all-identity key would make the pairing equation trivially true
        // for an identity proof, i.e. a forgeable gate. G1 points are
        // fully checked (canonical coordinates, non-identity, on-curve via
        // the host function). G2 points get canonical-coordinate and
        // non-identity checks only: Soroban exposes no G2 on-curve host
        // function, so an off-curve/wrong-subgroup G2 point can still be
        // stored; claims against it fail verification (see
        // ZK-SECURITY.md). Commitments must be
        // canonical, non-zero scalar-field elements; a non-canonical
        // value would alias `value mod r` as the public input.
        if !Self::valid_g1(&env, &vk_alpha)
            || !Self::valid_g2(&vk_beta)
            || !Self::valid_g2(&vk_gamma)
            || !Self::valid_g2(&vk_delta)
        {
            return Err(Error::InvalidVerifyingKey);
        }
        for ic in vk_ic.iter() {
            if !Self::valid_g1(&env, &ic) {
                return Err(Error::InvalidVerifyingKey);
            }
        }
        for commitment in commitments.iter() {
            if !Self::valid_commitment(&commitment) {
                return Err(Error::InvalidVerifyingKey);
            }
        }
        let milestones = escrow.milestones.len();
        let zk = ZkAcceptance {
            vk_alpha,
            vk_beta,
            vk_gamma,
            vk_delta,
            vk_ic,
            commitments,
        };
        env.storage().persistent().set(&DataKey::Zk(id), &zk);
        ZkEnabled { id, milestones }.publish(&env);
        Ok(())
    }

    /// Seller releases a delivered milestone by proving knowledge of the
    /// buyer's acceptance secret in zero knowledge (Groth16/BN254). The
    /// proof is bound to this escrow and milestone via the public inputs,
    /// so it cannot be replayed on another milestone or escrow, and the
    /// milestone's `Paid` status is the nullifier: a spent proof can
    /// never pay twice. A wrong or malformed proof returns
    /// `InvalidProof` (an off-curve G2 `proof_b` reaches the pairing
    /// host function and aborts the invocation — no G2 on-curve check
    /// exists). Either way
    /// no funds move. The milestone must already be delivered, keeping the
    /// evidence trail intact.
    pub fn claim_with_zk_proof(
        env: Env,
        id: u64,
        milestone: u32,
        proof_a: BytesN<64>,
        proof_b: BytesN<128>,
        proof_c: BytesN<64>,
    ) -> Result<(), Error> {
        let mut escrow = Self::load(&env, id)?;
        escrow.freelancer.require_auth();
        let zk: ZkAcceptance = env
            .storage()
            .persistent()
            .get(&DataKey::Zk(id))
            .ok_or(Error::ZkNotEnabled)?;
        let target = escrow.milestones.get(milestone).ok_or(Error::NotFound)?;
        if escrow.status != Status::Delivered || target.status != MilestoneStatus::Delivered {
            return Err(Error::InvalidState);
        }
        let commitment = zk.commitments.get(milestone).ok_or(Error::NotFound)?;
        // Malformed proof points are a clean `InvalidProof`, not a host
        // trap, wherever the host lets us check: G1 A/C are checked
        // on-curve; G2 B gets canonical/non-identity checks (an off-curve
        // B reaches `pairing_check` and aborts the invocation in the
        // observed host; no funds move either way).
        // Identity proof points are rejected outright — a real Groth16
        // proof is never the identity, and identity points are exactly
        // what a degenerate-key forgery would present.
        if !Self::valid_g1(&env, &proof_a)
            || !Self::valid_g2(&proof_b)
            || !Self::valid_g1(&env, &proof_c)
        {
            return Err(Error::InvalidProof);
        }
        if !Self::verify_groth16(
            &env, &zk, commitment, id, milestone, proof_a, proof_b, proof_c,
        ) {
            return Err(Error::InvalidProof);
        }
        ZkProofVerified { id, milestone }.publish(&env);
        Self::pay_milestone(&env, id, &mut escrow, milestone, false)
    }

    /// BN254 base-field modulus p (big-endian). A canonical Fp coordinate
    /// is strictly below this; that also forces the two flag bits in the
    /// first byte to zero, as the host serialization requires.
    const BN254_FP_MODULUS: [u8; 32] = [
        0x30, 0x64, 0x4e, 0x72, 0xe1, 0x31, 0xa0, 0x29, 0xb8, 0x50, 0x45, 0xb6, 0x81, 0x81, 0x58,
        0x5d, 0x97, 0x81, 0x6a, 0x91, 0x68, 0x71, 0xca, 0x8d, 0x3c, 0x20, 0x8c, 0x16, 0xd8, 0x7c,
        0xfd, 0x47,
    ];

    /// BN254 scalar-field modulus r (big-endian): commitments (public
    /// inputs) must be canonical, i.e. strictly below this.
    const BN254_FR_MODULUS: [u8; 32] = [
        0x30, 0x64, 0x4e, 0x72, 0xe1, 0x31, 0xa0, 0x29, 0xb8, 0x50, 0x45, 0xb6, 0x81, 0x81, 0x58,
        0x5d, 0x28, 0x33, 0xe8, 0x48, 0x79, 0xb9, 0x70, 0x91, 0x43, 0xe1, 0xf5, 0x93, 0xf0, 0x00,
        0x00, 0x01,
    ];

    /// Every 32-byte chunk of `bytes` is a canonical Fp element (< p) and
    /// the whole encoding is not the all-zero identity encoding.
    fn canonical_non_identity<const N: usize>(bytes: &BytesN<N>) -> bool {
        let array = bytes.to_array();
        if array.iter().all(|b| *b == 0) {
            return false;
        }
        array
            .chunks_exact(32)
            .all(|chunk| chunk < Self::BN254_FP_MODULUS.as_slice())
    }

    /// G1 point: canonical coordinates, non-identity, and on-curve
    /// (host-checked; G1 needs no subgroup check on BN254).
    fn valid_g1(env: &Env, bytes: &BytesN<64>) -> bool {
        Self::canonical_non_identity(bytes)
            && env
                .crypto()
                .bn254()
                .g1_is_on_curve(&Bn254G1Affine::from_bytes(bytes.clone()))
    }

    /// G2 point: canonical coordinates and non-identity only. Soroban
    /// has no G2 on-curve/subgroup host function, so off-curve G2 points
    /// pass here and abort inside `pairing_check` (documented limit).
    fn valid_g2(bytes: &BytesN<128>) -> bool {
        Self::canonical_non_identity(bytes)
    }

    /// Commitment: canonical scalar-field element, non-zero (a zero
    /// commitment cannot come from the MiMC construction in practice
    /// and would signal a malformed enable call).
    fn valid_commitment(bytes: &BytesN<32>) -> bool {
        let array = bytes.to_array();
        !array.iter().all(|b| *b == 0) && array < Self::BN254_FR_MODULUS
    }

    /// Groth16 verification: e(-A, B) * e(alpha, beta) * e(vk_x, gamma) *
    /// e(C, delta) == 1, where vk_x = IC[0] + sum(public_input_i * IC[i+1]).
    fn verify_groth16(
        env: &Env,
        zk: &ZkAcceptance,
        commitment: BytesN<32>,
        id: u64,
        milestone: u32,
        proof_a: BytesN<64>,
        proof_b: BytesN<128>,
        proof_c: BytesN<64>,
    ) -> bool {
        let bn254 = env.crypto().bn254();
        let inputs: [Bn254Fr; 3] = [
            Bn254Fr::from_bytes(commitment),
            U256::from_u128(env, id as u128).into(),
            U256::from_u32(env, milestone).into(),
        ];
        let mut points = Vec::new(env);
        let mut scalars = Vec::new(env);
        for (i, input) in inputs.iter().enumerate() {
            points.push_back(Bn254G1Affine::from_bytes(
                zk.vk_ic
                    .get(i as u32 + 1)
                    .expect("vk_ic length checked at enable"),
            ));
            scalars.push_back(input.clone());
        }
        let vk_x = bn254.g1_add(
            &Bn254G1Affine::from_bytes(zk.vk_ic.get(0).expect("vk_ic length checked at enable")),
            &bn254.g1_msm(points, scalars),
        );
        bn254.pairing_check(
            vec![
                env,
                -Bn254G1Affine::from_bytes(proof_a),
                Bn254G1Affine::from_bytes(zk.vk_alpha.clone()),
                vk_x,
                Bn254G1Affine::from_bytes(proof_c),
            ],
            vec![
                env,
                Bn254G2Affine::from_bytes(proof_b),
                Bn254G2Affine::from_bytes(zk.vk_beta.clone()),
                Bn254G2Affine::from_bytes(zk.vk_gamma.clone()),
                Bn254G2Affine::from_bytes(zk.vk_delta.clone()),
            ],
        )
    }

    /// Buyer registers the carrier/oracle Ed25519 public key and the
    /// tracking hash for an escrow. One-shot, and only before any
    /// delivery (status `Funded`), so the trust anchor cannot be swapped
    /// after a delivery claim exists. Once enabled, the freelancer's
    /// self-asserted `deliver`/`deliver_milestone` revert with
    /// `AttestationRequired`; only `attest_delivery` marks delivery.
    pub fn enable_delivery_attestation(
        env: Env,
        id: u64,
        oracle_pubkey: BytesN<32>,
        tracking_hash: BytesN<32>,
        max_age_secs: u64,
    ) -> Result<(), Error> {
        let escrow = Self::load(&env, id)?;
        escrow.client.require_auth();
        if escrow.status != Status::Funded {
            return Err(Error::InvalidState);
        }
        if env
            .storage()
            .persistent()
            .has(&DataKey::AttestationConfig(id))
        {
            return Err(Error::AttestationAlreadyEnabled);
        }
        if Self::is_zero(&oracle_pubkey)
            || Self::is_zero(&tracking_hash)
            || max_age_secs == 0
            || max_age_secs > 30 * 24 * 60 * 60
        {
            return Err(Error::InvalidAttestation);
        }
        let config = DeliveryAttestationConfig {
            oracle_pubkey: oracle_pubkey.clone(),
            tracking_hash: tracking_hash.clone(),
            max_age_secs,
            last_nonce: None,
        };
        env.storage()
            .persistent()
            .set(&DataKey::AttestationConfig(id), &config);
        AttestationEnabled {
            id,
            oracle_pubkey,
            tracking_hash,
        }
        .publish(&env);
        Ok(())
    }

    /// The exact bytes the oracle signs, exposed so off-chain signers
    /// cannot drift from the verifier's encoding:
    /// `"stellar-escrow:delivery-attestation:v1"` || contract strkey ||
    /// escrow id (u64 BE) || milestone (u32 BE) || tracking hash (32) ||
    /// attested_at (u64 BE) || nonce (u64 BE). Binding the contract
    /// address, escrow, and milestone means a signature for one
    /// escrow/milestone/contract instance verifies nowhere else.
    pub fn attestation_payload(
        env: Env,
        id: u64,
        milestone: u32,
        tracking_hash: BytesN<32>,
        attested_at: u64,
        nonce: u64,
    ) -> Bytes {
        Self::attestation_message(&env, id, milestone, &tracking_hash, attested_at, nonce)
    }

    fn attestation_message(
        env: &Env,
        id: u64,
        milestone: u32,
        tracking_hash: &BytesN<32>,
        attested_at: u64,
        nonce: u64,
    ) -> Bytes {
        let mut msg = Bytes::from_slice(env, b"stellar-escrow:delivery-attestation:v1");
        msg.append(&env.current_contract_address().to_string().to_bytes());
        msg.extend_from_slice(&id.to_be_bytes());
        msg.extend_from_slice(&milestone.to_be_bytes());
        msg.extend_from_slice(&tracking_hash.to_array());
        msg.extend_from_slice(&attested_at.to_be_bytes());
        msg.extend_from_slice(&nonce.to_be_bytes());
        msg
    }

    /// Relay a carrier/oracle-signed delivery attestation. No caller
    /// auth: the oracle signature is the authorization, and a relayer
    /// cannot forge or alter any bound field. On success the milestone
    /// is marked delivered with `deliverable_hash` = SHA-256 of the
    /// signed payload and `delivered_at` = ledger time; funds do not
    /// move here — approval / timelock+challenge / dispute / ZK still
    /// govern release. A forged signature, or one signed for another
    /// escrow/milestone, traps in the Ed25519 host function (Soroban
    /// exposes no fallible verify) and the whole call rolls back with
    /// no state change; the typed errors below cover every check that
    /// runs before signature verification.
    pub fn attest_delivery(
        env: Env,
        id: u64,
        milestone: u32,
        tracking_hash: BytesN<32>,
        attested_at: u64,
        nonce: u64,
        signature: BytesN<64>,
    ) -> Result<(), Error> {
        let mut escrow = Self::load(&env, id)?;
        let mut config: DeliveryAttestationConfig = env
            .storage()
            .persistent()
            .get(&DataKey::AttestationConfig(id))
            .ok_or(Error::AttestationNotEnabled)?;
        if escrow.status != Status::Funded && escrow.status != Status::Delivered {
            return Err(Error::InvalidState);
        }
        let mut target = escrow.milestones.get(milestone).ok_or(Error::NotFound)?;
        if target.status != MilestoneStatus::Pending {
            // Covers replaying the same attestation on its own milestone.
            return Err(Error::InvalidState);
        }
        if tracking_hash != config.tracking_hash {
            return Err(Error::InvalidAttestation);
        }
        if let Some(last) = config.last_nonce {
            if nonce <= last {
                return Err(Error::AttestationReplayed);
            }
        }
        let now = env.ledger().timestamp();
        // 300s future skew for oracle/ledger clock drift; older than the
        // buyer's validity window is stale.
        if attested_at > now.saturating_add(300)
            || now > attested_at.saturating_add(config.max_age_secs)
        {
            return Err(Error::AttestationStale);
        }
        let payload =
            Self::attestation_message(&env, id, milestone, &tracking_hash, attested_at, nonce);
        env.crypto()
            .ed25519_verify(&config.oracle_pubkey, &payload, &signature);

        let deliverable_hash = env.crypto().sha256(&payload).to_bytes();
        config.last_nonce = Some(nonce);
        env.storage()
            .persistent()
            .set(&DataKey::AttestationConfig(id), &config);
        env.storage().persistent().set(
            &DataKey::AttestationRecord(id, milestone),
            &DeliveryAttestationRecord {
                oracle_pubkey: config.oracle_pubkey.clone(),
                tracking_hash: tracking_hash.clone(),
                attested_at,
                recorded_at: now,
                nonce,
            },
        );
        target.status = MilestoneStatus::Delivered;
        target.deliverable_hash = Some(deliverable_hash.clone());
        target.delivered_at = Some(now);
        escrow.milestones.set(milestone, target);
        escrow.status = Status::Delivered;
        env.storage()
            .persistent()
            .set(&DataKey::Escrow(id), &escrow);
        DeliveryAttested {
            id,
            milestone,
            tracking_hash,
            attested_at,
            nonce,
        }
        .publish(&env);
        MilestoneDelivered {
            id,
            milestone,
            deliverable_hash: deliverable_hash.clone(),
        }
        .publish(&env);
        Delivered {
            id,
            deliverable_hash,
        }
        .publish(&env);
        Ok(())
    }

    /// The delivery-attestation gate for an escrow, if enabled.
    pub fn get_attestation_config(env: Env, id: u64) -> Option<DeliveryAttestationConfig> {
        env.storage()
            .persistent()
            .get(&DataKey::AttestationConfig(id))
    }

    /// Accepted attestation evidence for a milestone, if attested.
    pub fn get_attestation_record(
        env: Env,
        id: u64,
        milestone: u32,
    ) -> Option<DeliveryAttestationRecord> {
        env.storage()
            .persistent()
            .get(&DataKey::AttestationRecord(id, milestone))
    }

    fn is_zero(bytes: &BytesN<32>) -> bool {
        bytes.to_array() == [0u8; 32]
    }

    /// Client reclaims the still-locked balance when the refund deadline
    /// passes and no delivered milestone is awaiting approval. Milestones
    /// already paid stay paid.
    pub fn refund(env: Env, id: u64) -> Result<(), Error> {
        let mut escrow = Self::load(&env, id)?;
        escrow.client.require_auth();
        if escrow.status != Status::Funded && escrow.status != Status::Delivered {
            return Err(Error::InvalidState);
        }
        if Self::first_index(&escrow, MilestoneStatus::Delivered).is_some() {
            // Evidence exists: client cannot claw back; approve, the
            // timelock claim, or a dispute are the paths.
            return Err(Error::InvalidState);
        }
        if env.ledger().timestamp() < escrow.refund_after {
            return Err(Error::RefundNotAvailable);
        }
        let amount = escrow.amount - escrow.released_amount;
        escrow.status = Status::Refunded;
        env.storage()
            .persistent()
            .set(&DataKey::Escrow(id), &escrow);
        token::Client::new(&env, &escrow.token).transfer(
            &env.current_contract_address(),
            &escrow.client,
            &amount,
        );
        Refunded {
            id,
            to: escrow.client.clone(),
            amount,
        }
        .publish(&env);
        Ok(())
    }

    pub fn get(env: Env, id: u64) -> Result<Escrow, Error> {
        Self::load(&env, id)
    }

    pub fn get_milestone(env: Env, id: u64, milestone: u32) -> Result<Milestone, Error> {
        let escrow = Self::load(&env, id)?;
        escrow.milestones.get(milestone).ok_or(Error::NotFound)
    }

    /// The ZK acceptance gate for an escrow, if the buyer enabled it.
    pub fn get_zk(env: Env, id: u64) -> Option<ZkAcceptance> {
        env.storage().persistent().get(&DataKey::Zk(id))
    }

    pub fn count(env: Env) -> u64 {
        env.storage().instance().get(&DataKey::NextId).unwrap_or(0)
    }

    fn create_inner(
        env: &Env,
        client: Address,
        freelancer: Address,
        arbitrator: Option<Address>,
        token: Address,
        milestone_amounts: Vec<i128>,
        release_after: u64,
        refund_after: u64,
        challenge_window: u64,
    ) -> Result<u64, Error> {
        client.require_auth();
        if milestone_amounts.is_empty() {
            return Err(Error::InvalidMilestones);
        }
        if client == freelancer {
            return Err(Error::SameParty);
        }
        if let Some(arbitrator) = &arbitrator {
            if *arbitrator == client || *arbitrator == freelancer {
                return Err(Error::SameParty);
            }
        }
        let mut milestones = Vec::new(env);
        let mut amount: i128 = 0;
        for milestone_amount in milestone_amounts.iter() {
            if milestone_amount <= 0 {
                return Err(Error::InvalidAmount);
            }
            amount = amount
                .checked_add(milestone_amount)
                .ok_or(Error::InvalidAmount)?;
            milestones.push_back(Milestone {
                amount: milestone_amount,
                status: MilestoneStatus::Pending,
                deliverable_hash: None,
                delivered_at: None,
            });
        }
        token::Client::new(env, &token).transfer(&client, &env.current_contract_address(), &amount);

        let id: u64 = env.storage().instance().get(&DataKey::NextId).unwrap_or(0);
        let escrow = Escrow {
            client: client.clone(),
            freelancer: freelancer.clone(),
            arbitrator,
            token,
            amount,
            released_amount: 0,
            status: Status::Funded,
            milestones,
            release_after,
            refund_after,
            challenge_window,
        };
        env.storage()
            .persistent()
            .set(&DataKey::Escrow(id), &escrow);
        env.storage().instance().set(&DataKey::NextId, &(id + 1));
        Created {
            id,
            client,
            freelancer,
            amount,
        }
        .publish(env);
        Ok(id)
    }

    fn deliver_inner(
        env: &Env,
        id: u64,
        index: u32,
        deliverable_hash: BytesN<32>,
    ) -> Result<(), Error> {
        let mut escrow = Self::load(env, id)?;
        escrow.freelancer.require_auth();
        if env
            .storage()
            .persistent()
            .has(&DataKey::AttestationConfig(id))
        {
            // Attestation-enabled: delivery is the oracle's signed claim,
            // not the freelancer's assertion.
            return Err(Error::AttestationRequired);
        }
        if escrow.status != Status::Funded && escrow.status != Status::Delivered {
            return Err(Error::InvalidState);
        }
        let mut milestone = escrow.milestones.get(index).ok_or(Error::NotFound)?;
        if milestone.status != MilestoneStatus::Pending {
            return Err(Error::InvalidState);
        }
        milestone.status = MilestoneStatus::Delivered;
        milestone.deliverable_hash = Some(deliverable_hash.clone());
        milestone.delivered_at = Some(env.ledger().timestamp());
        escrow.milestones.set(index, milestone);
        escrow.status = Status::Delivered;
        env.storage()
            .persistent()
            .set(&DataKey::Escrow(id), &escrow);
        MilestoneDelivered {
            id,
            milestone: index,
            deliverable_hash: deliverable_hash.clone(),
        }
        .publish(env);
        Delivered {
            id,
            deliverable_hash,
        }
        .publish(env);
        Ok(())
    }

    fn approve_inner(env: &Env, id: u64, index: u32) -> Result<(), Error> {
        let mut escrow = Self::load(env, id)?;
        escrow.client.require_auth();
        Self::pay_milestone(env, id, &mut escrow, index, false)
    }

    fn claim_inner(env: &Env, id: u64, index: u32) -> Result<(), Error> {
        let mut escrow = Self::load(env, id)?;
        escrow.freelancer.require_auth();
        let milestone = escrow.milestones.get(index).ok_or(Error::NotFound)?;
        if milestone.status != MilestoneStatus::Delivered {
            return Err(Error::InvalidState);
        }
        let now = env.ledger().timestamp();
        // Optimistic window first: a claim inside it is a challengeable
        // assertion, so it reverts even if the timelock already passed.
        let delivered_at = milestone.delivered_at.unwrap_or(0);
        if now < delivered_at.saturating_add(escrow.challenge_window) {
            return Err(Error::ChallengeWindowOpen);
        }
        if now < escrow.release_after {
            return Err(Error::TimelockNotReached);
        }
        Self::pay_milestone(env, id, &mut escrow, index, true)
    }

    fn pay_milestone(
        env: &Env,
        id: u64,
        escrow: &mut Escrow,
        index: u32,
        via_timelock: bool,
    ) -> Result<(), Error> {
        if escrow.status != Status::Delivered {
            return Err(Error::InvalidState);
        }
        let mut milestone = escrow.milestones.get(index).ok_or(Error::NotFound)?;
        if milestone.status != MilestoneStatus::Delivered {
            // Covers double-pay: a Paid milestone can never pay again.
            return Err(Error::InvalidState);
        }
        milestone.status = MilestoneStatus::Paid;
        let amount = milestone.amount;
        escrow.milestones.set(index, milestone);
        escrow.released_amount += amount;
        let fully_released = escrow.released_amount == escrow.amount;
        if fully_released {
            escrow.status = Status::Released;
        }
        env.storage().persistent().set(&DataKey::Escrow(id), escrow);
        token::Client::new(env, &escrow.token).transfer(
            &env.current_contract_address(),
            &escrow.freelancer,
            &amount,
        );
        MilestoneReleased {
            id,
            milestone: index,
            to: escrow.freelancer.clone(),
            amount,
            via_timelock,
        }
        .publish(env);
        if fully_released {
            Released {
                id,
                to: escrow.freelancer.clone(),
                amount: escrow.amount,
                via_timelock,
            }
            .publish(env);
        }
        Ok(())
    }

    fn first_index(escrow: &Escrow, status: MilestoneStatus) -> Option<u32> {
        for (index, milestone) in escrow.milestones.iter().enumerate() {
            if milestone.status == status {
                return Some(index as u32);
            }
        }
        None
    }

    fn load(env: &Env, id: u64) -> Result<Escrow, Error> {
        env.storage()
            .persistent()
            .get(&DataKey::Escrow(id))
            .ok_or(Error::NotFound)
    }
}

mod test;
