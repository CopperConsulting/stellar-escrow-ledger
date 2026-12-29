//! Off-chain prover for the escrow contract's ZK acceptance-code release.
//!
//! Statement proved (Groth16 over BN254, verified on-chain by the Soroban
//! contract using the BN254 host functions):
//!
//!   "I know a secret `s` such that
//!      commitment == MiMC7(MiMC7(MiMC7(s) + escrow_id) + milestone)"
//!
//! Public inputs, in order: [commitment, escrow_id, milestone].
//! The secret itself never appears on-chain, so unlike a hashlock reveal
//! it cannot be copied from the chain and replayed.
//!
//! Hash: MiMC-7 permutation over the BN254 scalar field, 91 rounds
//! (7^91 > r), round function `x -> (x + c_i)^7`. Constants c_0 = c_90 = 0;
//! the rest are nothing-up-my-sleeve values
//! `Fr(SHA256("stellar-escrow-ledger/mimc7/bn254/v1/{i}"))`. These are NOT
//! the circomlib MiMC constants; the construction is documented here so
//! anyone can re-derive them.
//!
//! Secret derivation: `s = Fr(SHA256("stellar-escrow-ledger/acceptance-secret/v1:" || code))`.
//! The code must be high-entropy (see `gen-code`): the commitment is
//! public, so a guessable code can be brute-forced off-chain.
//!
//! Trusted setup: Groth16 needs a per-circuit setup. `setup` runs a
//! single-party setup and discards the randomness. Whoever ran it could
//! forge proofs, so in this design the client (who can already approve a
//! milestone directly) runs setup and publishes the verifying key; the
//! freelancer only receives the proving key + acceptance code after
//! accepting the work. Production use would want an MPC ceremony.
//!
//! Serialization matches Soroban's BN254 host-function format
//! (Ethereum-compatible): G1 = be(X)||be(Y); G2 = be(x.c1)||be(x.c0)||
//! be(y.c1)||be(y.c0); Fr = 32-byte big-endian.

use ark_bn254::{Bn254, Fq, Fq2, Fr, G1Affine, G2Affine};
use ark_ff::{BigInteger, Field, PrimeField, Zero};
use ark_groth16::{Groth16, Proof, ProvingKey, VerifyingKey};
use ark_r1cs_std::{
    alloc::AllocVar,
    eq::EqGadget,
    fields::{fp::FpVar, FieldVar},
};
use ark_relations::r1cs::{ConstraintSynthesizer, ConstraintSystemRef, SynthesisError};
use ark_serialize::{CanonicalDeserialize, CanonicalSerialize};
use ark_snark::SNARK;
use rand::{rngs::StdRng, RngCore, SeedableRng};
use sha2::{Digest, Sha256};
use std::process::exit;

const ROUNDS: usize = 91;

// ---------------------------------------------------------------- MiMC-7

fn round_constants() -> Vec<Fr> {
    (0..ROUNDS)
        .map(|i| {
            if i == 0 || i == ROUNDS - 1 {
                Fr::zero()
            } else {
                let digest = Sha256::digest(format!("stellar-escrow-ledger/mimc7/bn254/v1/{i}"));
                Fr::from_be_bytes_mod_order(&digest)
            }
        })
        .collect()
}

fn mimc_perm(mut x: Fr, constants: &[Fr]) -> Fr {
    for c in constants {
        x = (x + c).pow([7u64]);
    }
    x
}

fn secret_from_code(code: &str) -> Fr {
    let mut hasher = Sha256::new();
    hasher.update(b"stellar-escrow-ledger/acceptance-secret/v1:");
    hasher.update(code.as_bytes());
    Fr::from_be_bytes_mod_order(&hasher.finalize())
}

fn commitment(secret: Fr, escrow_id: u64, milestone: u32) -> Fr {
    let constants = round_constants();
    let h = mimc_perm(secret, &constants);
    let h = mimc_perm(h + Fr::from(escrow_id), &constants);
    mimc_perm(h + Fr::from(milestone as u64), &constants)
}

// ---------------------------------------------------------------- circuit

#[derive(Clone)]
struct AcceptanceCircuit {
    secret: Option<Fr>,
    commitment: Option<Fr>,
    escrow_id: Option<Fr>,
    milestone: Option<Fr>,
}

impl AcceptanceCircuit {
    fn empty() -> Self {
        Self {
            secret: None,
            commitment: None,
            escrow_id: None,
            milestone: None,
        }
    }
    fn new(secret: Fr, escrow_id: u64, milestone: u32) -> Self {
        Self {
            secret: Some(secret),
            commitment: Some(commitment(secret, escrow_id, milestone)),
            escrow_id: Some(Fr::from(escrow_id)),
            milestone: Some(Fr::from(milestone as u64)),
        }
    }
    fn public_inputs(&self) -> Vec<Fr> {
        vec![
            self.commitment.expect("commitment set"),
            self.escrow_id.expect("escrow_id set"),
            self.milestone.expect("milestone set"),
        ]
    }
}

fn mimc_perm_var(mut x: FpVar<Fr>, constants: &[Fr]) -> FpVar<Fr> {
    for c in constants {
        let shifted = &x + &FpVar::constant(*c);
        let s2 = &shifted * &shifted;
        let s4 = &s2 * &s2;
        let s6 = &s4 * &s2;
        x = &s6 * &shifted;
    }
    x
}

impl ConstraintSynthesizer<Fr> for AcceptanceCircuit {
    fn generate_constraints(self, cs: ConstraintSystemRef<Fr>) -> Result<(), SynthesisError> {
        let secret = FpVar::new_witness(cs.clone(), || {
            self.secret.ok_or(SynthesisError::AssignmentMissing)
        })?;
        // Public inputs, allocation order = public input order.
        let commitment_var = FpVar::new_input(cs.clone(), || {
            self.commitment.ok_or(SynthesisError::AssignmentMissing)
        })?;
        let escrow_var = FpVar::new_input(cs.clone(), || {
            self.escrow_id.ok_or(SynthesisError::AssignmentMissing)
        })?;
        let milestone_var = FpVar::new_input(cs.clone(), || {
            self.milestone.ok_or(SynthesisError::AssignmentMissing)
        })?;

        let constants = round_constants();
        let h = mimc_perm_var(secret, &constants);
        let h = mimc_perm_var(&h + &escrow_var, &constants);
        let h = mimc_perm_var(&h + &milestone_var, &constants);
        h.enforce_equal(&commitment_var)
    }
}

// ---------------------------------------------------------- serialization

fn fq_be(f: &Fq) -> [u8; 32] {
    let bytes = f.into_bigint().to_bytes_be();
    let mut out = [0u8; 32];
    out[32 - bytes.len()..].copy_from_slice(&bytes);
    out
}

fn fr_be(f: &Fr) -> [u8; 32] {
    let bytes = f.into_bigint().to_bytes_be();
    let mut out = [0u8; 32];
    out[32 - bytes.len()..].copy_from_slice(&bytes);
    out
}

fn g1_be(p: &G1Affine) -> [u8; 64] {
    let mut out = [0u8; 64];
    if !p.infinity {
        out[..32].copy_from_slice(&fq_be(&p.x));
        out[32..].copy_from_slice(&fq_be(&p.y));
    }
    out
}

fn fq2_be(f: &Fq2) -> [u8; 64] {
    // Soroban/Ethereum Fp2 order: imaginary (c1) first, then real (c0).
    let mut out = [0u8; 64];
    out[..32].copy_from_slice(&fq_be(&f.c1));
    out[32..].copy_from_slice(&fq_be(&f.c0));
    out
}

fn g2_be(p: &G2Affine) -> [u8; 128] {
    let mut out = [0u8; 128];
    if !p.infinity {
        out[..64].copy_from_slice(&fq2_be(&p.x));
        out[64..].copy_from_slice(&fq2_be(&p.y));
    }
    out
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

fn vk_json(vk: &VerifyingKey<Bn254>) -> String {
    let ic: Vec<String> = vk
        .gamma_abc_g1
        .iter()
        .map(|p| format!("\"{}\"", hex(&g1_be(p))))
        .collect();
    format!(
        "{{\"alpha\":\"{}\",\"beta\":\"{}\",\"gamma\":\"{}\",\"delta\":\"{}\",\"ic\":[{}]}}",
        hex(&g1_be(&vk.alpha_g1)),
        hex(&g2_be(&vk.beta_g2)),
        hex(&g2_be(&vk.gamma_g2)),
        hex(&g2_be(&vk.delta_g2)),
        ic.join(",")
    )
}

fn proof_json(proof: &Proof<Bn254>) -> String {
    format!(
        "{{\"a\":\"{}\",\"b\":\"{}\",\"c\":\"{}\"}}",
        hex(&g1_be(&proof.a)),
        hex(&g2_be(&proof.b)),
        hex(&g1_be(&proof.c))
    )
}

// ------------------------------------------------------------------- CLI

fn arg(args: &[String], name: &str) -> Option<String> {
    args.windows(2).find(|w| w[0] == name).map(|w| w[1].clone())
}

fn require(args: &[String], name: &str) -> String {
    arg(args, name).unwrap_or_else(|| {
        eprintln!("missing required {name}");
        exit(2);
    })
}

/// Setup/prove randomness must come from OS entropy. A seeded setup is
/// known toxic waste (anyone who knows the seed can forge proofs), and
/// seeded proving randomness is equally unsafe to publish. The only
/// deterministic path is `gen-test-vector`, whose key is test-only and
/// published. Refuse `--seed` outright rather than warn.
fn rng(args: &[String]) -> StdRng {
    if arg(args, "--seed").is_some() {
        eprintln!("refusing --seed: seeded setup/proving randomness is forgeable; use OS entropy (gen-test-vector is the test-only deterministic path)");
        exit(2);
    }
    StdRng::from_entropy()
}

/// Acceptance code from `--secret-code CODE` or, preferably,
/// `--secret-code-env VAR` so the code stays out of shell history and
/// the process list.
fn secret_code(args: &[String]) -> String {
    resolve_secret_code(arg(args, "--secret-code"), arg(args, "--secret-code-env"), |name| {
        std::env::var(name).ok()
    })
    .unwrap_or_else(|| {
        eprintln!("missing required --secret-code or --secret-code-env");
        exit(2);
    })
}

fn resolve_secret_code(
    inline: Option<String>,
    env_name: Option<String>,
    lookup: impl Fn(&str) -> Option<String>,
) -> Option<String> {
    if let Some(name) = env_name {
        return lookup(&name).filter(|v| !v.is_empty());
    }
    inline.filter(|v| !v.is_empty())
}

fn setup(args: &[String]) {
    let pk_path = require(args, "--pk-out");
    let vk_path = require(args, "--vk-out");
    let mut rng = rng(args);
    let (pk, _vk) = Groth16::<Bn254>::circuit_specific_setup(AcceptanceCircuit::empty(), &mut rng)
        .expect("setup");
    let mut pk_bytes = Vec::new();
    pk.serialize_compressed(&mut pk_bytes)
        .expect("serialize pk");
    std::fs::write(&pk_path, &pk_bytes).expect("write pk");
    std::fs::write(&vk_path, vk_json(&pk.vk)).expect("write vk");
    println!("wrote proving key to {pk_path} ({} bytes)", pk_bytes.len());
    println!("wrote verifying key to {vk_path}");
    println!("vk: {}", vk_json(&pk.vk));
}

fn load_pk(path: &str) -> ProvingKey<Bn254> {
    let bytes = std::fs::read(path).expect("read pk");
    ProvingKey::<Bn254>::deserialize_compressed(&bytes[..]).expect("deserialize pk")
}

fn prove_with(
    pk: &ProvingKey<Bn254>,
    secret: Fr,
    escrow_id: u64,
    milestone: u32,
    rng: &mut StdRng,
) -> (Proof<Bn254>, Fr) {
    let circuit = AcceptanceCircuit::new(secret, escrow_id, milestone);
    let commitment = circuit.commitment.unwrap();
    let proof = Groth16::<Bn254>::prove(pk, circuit, rng).expect("prove");
    (proof, commitment)
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let cmd = args.get(1).map(|s| s.as_str()).unwrap_or("");
    match cmd {
        "setup" => setup(&args),
        "gen-code" => {
            let mut bytes = [0u8; 32];
            rand::thread_rng().fill_bytes(&mut bytes);
            println!("{}", hex(&bytes));
        }
        "commit" => {
            let secret = secret_from_code(&secret_code(&args));
            let escrow_id: u64 = require(&args, "--escrow-id")
                .parse()
                .expect("escrow-id u64");
            let milestone: u32 = require(&args, "--milestone")
                .parse()
                .expect("milestone u32");
            println!("{}", hex(&fr_be(&commitment(secret, escrow_id, milestone))));
        }
        "prove" => {
            let pk = load_pk(&require(&args, "--pk"));
            let secret = secret_from_code(&secret_code(&args));
            let escrow_id: u64 = require(&args, "--escrow-id")
                .parse()
                .expect("escrow-id u64");
            let milestone: u32 = require(&args, "--milestone")
                .parse()
                .expect("milestone u32");
            let mut rng = rng(&args);
            let (proof, commitment) = prove_with(&pk, secret, escrow_id, milestone, &mut rng);
            println!(
                "{{\"commitment\":\"{}\",\"proof\":{}}}",
                hex(&fr_be(&commitment)),
                proof_json(&proof)
            );
        }
        // Deterministic vector embedded in the contract tests. The secret
        // code is a published test value, never used on testnet.
        "gen-test-vector" => {
            let mut rng = StdRng::seed_from_u64(20_261_228);
            let (pk, _vk) =
                Groth16::<Bn254>::circuit_specific_setup(AcceptanceCircuit::empty(), &mut rng)
                    .expect("setup");
            let secret = secret_from_code("test-vector-acceptance-code");
            let (proof0, commitment0) = prove_with(&pk, secret, 0, 0, &mut rng);
            let (proof1, commitment1) = prove_with(&pk, secret, 0, 1, &mut rng);
            // Proof made with the wrong secret: its commitment public input
            // is for the wrong secret, so against commitment0 it must fail.
            let wrong = secret_from_code("wrong-test-vector-code");
            let (proof_wrong, _) = prove_with(&pk, wrong, 0, 0, &mut rng);
            println!(
                "{{\"vk\":{},\"commitment0\":\"{}\",\"commitment1\":\"{}\",\"proof0\":{},\"proof1\":{},\"proof_wrong_secret\":{}}}",
                vk_json(&pk.vk),
                hex(&fr_be(&commitment0)),
                hex(&fr_be(&commitment1)),
                proof_json(&proof0),
                proof_json(&proof1),
                proof_json(&proof_wrong)
            );
        }
        _ => {
            eprintln!("usage: zk-prover <setup|gen-code|commit|prove|gen-test-vector> [options]");
            eprintln!("  setup --pk-out pk.bin --vk-out vk.json");
            eprintln!("  commit --secret-code CODE --escrow-id N --milestone M");
            eprintln!(
                "  prove --pk pk.bin (--secret-code CODE | --secret-code-env VAR) --escrow-id N --milestone M"
            );
            exit(2);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use ark_relations::r1cs::ConstraintSystem;

    #[test]
    fn circuit_matches_native_mimc_and_is_satisfied() {
        let secret = secret_from_code("unit-test-code");
        let circuit = AcceptanceCircuit::new(secret, 7, 2);
        let cs = ConstraintSystem::<Fr>::new_ref();
        circuit.generate_constraints(cs.clone()).unwrap();
        assert!(cs.is_satisfied().unwrap());
        assert!(
            cs.num_constraints() > 1_000,
            "real circuit, got {}",
            cs.num_constraints()
        );
    }

    #[test]
    fn wrong_secret_does_not_satisfy_commitment() {
        let secret = secret_from_code("unit-test-code");
        let mut circuit = AcceptanceCircuit::new(secret_from_code("other-code"), 7, 2);
        circuit.commitment = Some(commitment(secret, 7, 2));
        let cs = ConstraintSystem::<Fr>::new_ref();
        circuit.generate_constraints(cs.clone()).unwrap();
        assert!(!cs.is_satisfied().unwrap());
    }

    #[test]
    fn groth16_prove_verify_and_negative_controls() {
        let mut rng = StdRng::seed_from_u64(42);
        let (pk, _vk) =
            Groth16::<Bn254>::circuit_specific_setup(AcceptanceCircuit::empty(), &mut rng).unwrap();
        let secret = secret_from_code("unit-test-code");
        let circuit = AcceptanceCircuit::new(secret, 3, 1);
        let inputs = circuit.public_inputs();
        let proof = Groth16::<Bn254>::prove(&pk, circuit, &mut rng).unwrap();
        assert!(Groth16::<Bn254>::verify(&pk.vk, &inputs, &proof).unwrap());
        // Wrong milestone public input: replay across milestones fails.
        let mut replay = inputs.clone();
        replay[2] = Fr::from(2u64);
        assert!(!Groth16::<Bn254>::verify(&pk.vk, &replay, &proof).unwrap());
        // Wrong escrow id fails.
        let mut other_escrow = inputs.clone();
        other_escrow[1] = Fr::from(4u64);
        assert!(!Groth16::<Bn254>::verify(&pk.vk, &other_escrow, &proof).unwrap());
    }

    // ------------------------------------------ lane 6 negative controls

    fn setup_and_prove(seed: u64) -> (ProvingKey<Bn254>, Proof<Bn254>, Vec<Fr>, StdRng) {
        let mut rng = StdRng::seed_from_u64(seed);
        let (pk, _vk) =
            Groth16::<Bn254>::circuit_specific_setup(AcceptanceCircuit::empty(), &mut rng).unwrap();
        let secret = secret_from_code("unit-test-code");
        let circuit = AcceptanceCircuit::new(secret, 3, 1);
        let inputs = circuit.public_inputs();
        let proof = Groth16::<Bn254>::prove(&pk, circuit, &mut rng).unwrap();
        (pk, proof, inputs, rng)
    }

    #[test]
    fn tampered_proof_elements_fail_verify() {
        let (pk, proof, inputs, mut rng) = setup_and_prove(101);
        assert!(Groth16::<Bn254>::verify(&pk.vk, &inputs, &proof).unwrap());
        // A/C swapped within the proof.
        let swapped = Proof { a: proof.c, b: proof.b, c: proof.a };
        assert!(!Groth16::<Bn254>::verify(&pk.vk, &inputs, &swapped).unwrap());
        // C replaced by another honest proof's C (different milestone).
        let secret = secret_from_code("unit-test-code");
        let (other, _) = prove_with(&pk, secret, 3, 2, &mut rng);
        let mixed = Proof { a: proof.a, b: proof.b, c: other.c };
        assert!(!Groth16::<Bn254>::verify(&pk.vk, &inputs, &mixed).unwrap());
        let mixed_b = Proof { a: proof.a, b: other.b, c: proof.c };
        assert!(!Groth16::<Bn254>::verify(&pk.vk, &inputs, &mixed_b).unwrap());
        // Identity proof never verifies under an honest VK.
        let identity = Proof {
            a: G1Affine::identity(),
            b: G2Affine::identity(),
            c: G1Affine::identity(),
        };
        assert!(!Groth16::<Bn254>::verify(&pk.vk, &inputs, &identity).unwrap());
    }

    #[test]
    fn wrong_public_inputs_fail_verify() {
        let (pk, proof, inputs, _rng) = setup_and_prove(102);
        // Commitment off by one, zero commitment, and input order swapped
        // (commitment <-> escrow_id) all fail: order is part of the statement.
        let mut off_by_one = inputs.clone();
        off_by_one[0] += Fr::from(1u64);
        assert!(!Groth16::<Bn254>::verify(&pk.vk, &off_by_one, &proof).unwrap());
        let mut zero_commitment = inputs.clone();
        zero_commitment[0] = Fr::zero();
        assert!(!Groth16::<Bn254>::verify(&pk.vk, &zero_commitment, &proof).unwrap());
        let reordered = vec![inputs[1], inputs[0], inputs[2]];
        assert!(!Groth16::<Bn254>::verify(&pk.vk, &reordered, &proof).unwrap());
        // Truncated / extended public-input vectors are rejected, not ignored.
        assert!(Groth16::<Bn254>::verify(&pk.vk, &inputs[..2], &proof).is_err());
        let mut extended = inputs.clone();
        extended.push(Fr::from(9u64));
        assert!(Groth16::<Bn254>::verify(&pk.vk, &extended, &proof).is_err());
    }

    #[test]
    fn proof_fails_under_different_setup_vk() {
        // A proof is bound to its setup: under an independently generated
        // VK (same circuit) it must not verify. This is the off-chain
        // mirror of the contract's tampered-VK control.
        let (pk, proof, inputs, _rng) = setup_and_prove(103);
        let mut rng2 = StdRng::seed_from_u64(999);
        let (pk2, _vk2) =
            Groth16::<Bn254>::circuit_specific_setup(AcceptanceCircuit::empty(), &mut rng2)
                .unwrap();
        assert!(Groth16::<Bn254>::verify(&pk.vk, &inputs, &proof).unwrap());
        assert!(!Groth16::<Bn254>::verify(&pk2.vk, &inputs, &proof).unwrap());
    }

    #[test]
    fn circuit_unsatisfied_for_wrong_escrow_or_milestone_binding() {
        // Witness knows the secret, but the commitment was computed for a
        // different escrow/milestone than the public inputs claim.
        let secret = secret_from_code("unit-test-code");
        for (escrow_id, milestone) in [(8u64, 2u32), (7, 3)] {
            let mut circuit = AcceptanceCircuit::new(secret, escrow_id, milestone);
            circuit.commitment = Some(commitment(secret, 7, 2));
            let cs = ConstraintSystem::<Fr>::new_ref();
            circuit.generate_constraints(cs.clone()).unwrap();
            assert!(!cs.is_satisfied().unwrap());
        }
    }

    #[test]
    fn commitment_binds_secret_escrow_and_milestone() {
        let secret = secret_from_code("unit-test-code");
        let base = commitment(secret, 7, 2);
        assert_eq!(base, commitment(secret, 7, 2), "deterministic");
        assert_ne!(base, commitment(secret_from_code("other-code"), 7, 2));
        assert_ne!(base, commitment(secret, 8, 2));
        assert_ne!(base, commitment(secret, 7, 3));
        assert_ne!(base, Fr::zero());
        // Secret derivation is domain-separated and code-sensitive.
        assert_ne!(secret_from_code("a"), secret_from_code("b"));
        assert_ne!(secret_from_code(""), secret_from_code("a"));
    }

    #[test]
    fn mimc_constants_and_permutation_shape() {
        let constants = round_constants();
        assert_eq!(constants.len(), 91);
        assert_eq!(constants[0], Fr::zero());
        assert_eq!(constants[90], Fr::zero());
        // Interior constants are nonzero and pairwise distinct
        // (nothing-up-my-sleeve re-derivation is in the module docs).
        for i in 1..90 {
            assert_ne!(constants[i], Fr::zero());
            for j in (i + 1)..90 {
                assert_ne!(constants[i], constants[j]);
            }
        }
        // Permutation is injective on a sample (x^7 with gcd(7, r-1) = 1).
        let mut seen = std::collections::HashSet::new();
        for i in 0..64u64 {
            assert!(seen.insert(mimc_perm(Fr::from(i), &constants).to_string()));
        }
    }

    #[test]
    fn serialization_shapes_and_infinity_encoding() {
        // Identity points serialize as all-zero, matching Soroban's
        // encoding — which is why the contract rejects them explicitly.
        assert_eq!(g1_be(&G1Affine::identity()), [0u8; 64]);
        assert_eq!(g2_be(&G2Affine::identity()), [0u8; 128]);
        // fr_be is big-endian and round-trips through the integer value.
        assert_eq!(fr_be(&Fr::from(1u64))[31], 1);
        assert_eq!(fr_be(&Fr::from(256u64))[30], 1);
        assert_eq!(fr_be(&Fr::zero()), [0u8; 32]);
        // fq2_be puts c1 (imaginary) first, per Soroban/Ethereum order.
        let f = Fq2::new(Fq::from(5u64), Fq::from(7u64));
        let bytes = fq2_be(&f);
        assert_eq!(bytes[31], 7, "c1 first");
        assert_eq!(bytes[63], 5, "c0 second");
    }

    #[test]
    fn randomized_proofs_both_verify_and_differ() {
        // Groth16 proving is randomized: two proofs of the same statement
        // both verify but are not byte-identical, so a proof cannot be
        // fingerprinted to a previous claim of the same milestone.
        let (pk, proof1, inputs, mut rng) = setup_and_prove(104);
        let secret = secret_from_code("unit-test-code");
        let (proof2, _) = prove_with(&pk, secret, 3, 1, &mut rng);
        assert!(Groth16::<Bn254>::verify(&pk.vk, &inputs, &proof1).unwrap());
        assert!(Groth16::<Bn254>::verify(&pk.vk, &inputs, &proof2).unwrap());
        assert_ne!(proof_json(&proof1), proof_json(&proof2));
    }

    #[test]
    fn secret_code_resolution_prefers_env_and_rejects_empty() {
        let lookup = |name: &str| match name {
            "CODE_VAR" => Some("from-env".to_string()),
            _ => None,
        };
        assert_eq!(
            resolve_secret_code(Some("inline".into()), Some("CODE_VAR".into()), lookup),
            Some("from-env".to_string())
        );
        assert_eq!(
            resolve_secret_code(Some("inline".into()), None, lookup),
            Some("inline".to_string())
        );
        assert_eq!(resolve_secret_code(None, Some("MISSING".into()), lookup), None);
        assert_eq!(resolve_secret_code(Some(String::new()), None, lookup), None);
        assert_eq!(resolve_secret_code(None, None, lookup), None);
    }
}
