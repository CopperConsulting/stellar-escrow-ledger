#![cfg(test)]
//! Tests drive `__check_auth` directly via
//! `env.try_invoke_contract_check_auth` (the soroban-sdk custom-account
//! test path), with real ed25519 signatures over a fixed payload. No
//! `mock_all_auths` is used for the auth checks themselves, so a pass
//! means the account's own policy accepted the signature; the only mock
//! is in the rotation test, for the management call's `require_auth`.
use super::*;
use ed25519_dalek::{Signer, SigningKey};
use soroban_sdk::{
    auth::{ContractContext, CreateContractHostFnContext},
    testutils::{Address as _, Ledger},
    vec, ContractExecutable, IntoVal,
};

struct Fixture {
    env: Env,
    account: Address,
    escrow: Address,
    owner: SigningKey,
    session: SigningKey,
    attacker: SigningKey,
}

const EXPIRES_AT: u64 = 1_000;
const MAX_USES: u32 = 2;

fn setup() -> Fixture {
    let env = Env::default();
    env.ledger().with_mut(|l| l.timestamp = 100);
    let owner = SigningKey::from_bytes(&[1u8; 32]);
    let session = SigningKey::from_bytes(&[2u8; 32]);
    let attacker = SigningKey::from_bytes(&[3u8; 32]);
    let escrow = Address::generate(&env);
    let account = env.register(
        SmartAccount,
        (
            BytesN::from_array(&env, &owner.verifying_key().to_bytes()),
            BytesN::from_array(&env, &session.verifying_key().to_bytes()),
            EXPIRES_AT,
            MAX_USES,
            escrow.clone(),
        ),
    );
    Fixture {
        env,
        account,
        escrow,
        owner,
        session,
        attacker,
    }
}

fn payload(f: &Fixture) -> BytesN<32> {
    BytesN::from_array(&f.env, &[9u8; 32])
}

fn sign(f: &Fixture, key: &SigningKey) -> BytesN<64> {
    BytesN::from_array(&f.env, &key.sign(&payload(f).to_array()).to_bytes())
}

fn ctx(f: &Fixture, contract: &Address, fn_name: &str) -> Context {
    Context::Contract(ContractContext {
        contract: contract.clone(),
        fn_name: Symbol::new(&f.env, fn_name),
        args: vec![&f.env, 0u64.into_val(&f.env)],
    })
}

fn check(
    f: &Fixture,
    sig: AccountSignature,
    contexts: Vec<Context>,
) -> Result<(), Result<Error, soroban_sdk::InvokeError>> {
    f.env.try_invoke_contract_check_auth::<Error>(
        &f.account,
        &payload(f),
        sig.into_val(&f.env),
        &contexts,
    )
}

#[test]
fn owner_authorizes_any_contract_call() {
    let f = setup();
    let other = Address::generate(&f.env);
    // Even a call the session signer could never make: refund elsewhere.
    let contexts = vec![&f.env, ctx(&f, &other, "refund")];
    assert_eq!(
        check(&f, AccountSignature::Owner(sign(&f, &f.owner)), contexts),
        Ok(())
    );
}

#[test]
fn session_authorizes_scoped_approve_and_counts_uses() {
    let f = setup();
    for expected_uses in 1..=MAX_USES {
        let contexts = vec![&f.env, ctx(&f, &f.escrow, "approve_milestone")];
        assert_eq!(
            check(
                &f,
                AccountSignature::Session(sign(&f, &f.session)),
                contexts
            ),
            Ok(())
        );
        let client = SmartAccountClient::new(&f.env, &f.account);
        assert_eq!(client.policy().session_uses, expected_uses);
    }
    // Negative control: use MAX_USES+1 is exhausted, counter unchanged.
    let contexts = vec![&f.env, ctx(&f, &f.escrow, "approve")];
    assert_eq!(
        check(
            &f,
            AccountSignature::Session(sign(&f, &f.session)),
            contexts
        ),
        Err(Ok(Error::SessionExhausted))
    );
    let client = SmartAccountClient::new(&f.env, &f.account);
    assert_eq!(client.policy().session_uses, MAX_USES);
}

#[test]
fn unauthorized_signer_is_rejected_as_owner_and_as_session() {
    let f = setup();
    // Attacker key, valid ed25519 signature, wrong key for both slots.
    // ed25519_verify panics in the host, so this surfaces as an invoke
    // error rather than a contract error — either way, not authorized.
    let contexts = vec![&f.env, ctx(&f, &f.escrow, "approve")];
    assert!(check(
        &f,
        AccountSignature::Session(sign(&f, &f.attacker)),
        contexts.clone()
    )
    .is_err());
    assert!(check(&f, AccountSignature::Owner(sign(&f, &f.attacker)), contexts).is_err());
    // Session signature replayed in the owner slot must not escalate.
    let contexts = vec![&f.env, ctx(&f, &f.escrow, "refund")];
    assert!(check(&f, AccountSignature::Owner(sign(&f, &f.session)), contexts).is_err());
    // Failed attempts do not consume session uses.
    let client = SmartAccountClient::new(&f.env, &f.account);
    assert_eq!(client.policy().session_uses, 0);
}

#[test]
fn expired_session_is_rejected_owner_still_works() {
    let f = setup();
    f.env.ledger().with_mut(|l| l.timestamp = EXPIRES_AT); // at expiry = expired
    let contexts = vec![&f.env, ctx(&f, &f.escrow, "approve")];
    assert_eq!(
        check(
            &f,
            AccountSignature::Session(sign(&f, &f.session)),
            contexts.clone()
        ),
        Err(Ok(Error::SessionExpired))
    );
    assert_eq!(
        check(&f, AccountSignature::Owner(sign(&f, &f.owner)), contexts),
        Ok(())
    );
}

#[test]
fn session_scope_denies_wrong_fn_wrong_contract_and_deployment() {
    let f = setup();
    let other = Address::generate(&f.env);
    // Right contract, wrong function (refund/dispute/create are owner-only).
    for fn_name in ["refund", "dispute", "create", "set_session"] {
        let contexts = vec![&f.env, ctx(&f, &f.escrow, fn_name)];
        assert_eq!(
            check(
                &f,
                AccountSignature::Session(sign(&f, &f.session)),
                contexts
            ),
            Err(Ok(Error::SessionScopeDenied)),
            "fn {fn_name} must be denied"
        );
    }
    // Right function, wrong contract.
    let contexts = vec![&f.env, ctx(&f, &other, "approve")];
    assert_eq!(
        check(
            &f,
            AccountSignature::Session(sign(&f, &f.session)),
            contexts
        ),
        Err(Ok(Error::SessionScopeDenied))
    );
    // Allowed call bundled with a denied call: whole authorization denied.
    let contexts = vec![
        &f.env,
        ctx(&f, &f.escrow, "approve"),
        ctx(&f, &f.escrow, "refund"),
    ];
    assert_eq!(
        check(
            &f,
            AccountSignature::Session(sign(&f, &f.session)),
            contexts
        ),
        Err(Ok(Error::SessionScopeDenied))
    );
    // Deployment contexts denied for session AND owner.
    let deploy = vec![
        &f.env,
        Context::CreateContractHostFn(CreateContractHostFnContext {
            executable: ContractExecutable::Wasm(BytesN::from_array(&f.env, &[0u8; 32])),
            salt: BytesN::from_array(&f.env, &[0u8; 32]),
        }),
    ];
    assert_eq!(
        check(
            &f,
            AccountSignature::Session(sign(&f, &f.session)),
            deploy.clone()
        ),
        Err(Ok(Error::SessionScopeDenied))
    );
    assert_eq!(
        check(&f, AccountSignature::Owner(sign(&f, &f.owner)), deploy),
        Err(Ok(Error::UnsupportedContext))
    );
    // No denied attempt consumed a session use.
    let client = SmartAccountClient::new(&f.env, &f.account);
    assert_eq!(client.policy().session_uses, 0);
}

#[test]
fn owner_rotates_session_old_key_dies_new_key_works() {
    let f = setup();
    // Management call only: mock its require_auth (the real tx would carry
    // the owner auth entry checked by __check_auth, tested above).
    f.env.mock_all_auths();
    let new_session = SigningKey::from_bytes(&[4u8; 32]);
    let client = SmartAccountClient::new(&f.env, &f.account);
    client.set_session(
        &BytesN::from_array(&f.env, &new_session.verifying_key().to_bytes()),
        &EXPIRES_AT,
        &MAX_USES,
    );
    assert_eq!(client.policy().session_uses, 0);
    // Old session key no longer verifies.
    let contexts = vec![&f.env, ctx(&f, &f.escrow, "approve")];
    assert!(check(
        &f,
        AccountSignature::Session(sign(&f, &f.session)),
        contexts.clone()
    )
    .is_err());
    // New session key authorizes within scope.
    assert_eq!(
        check(
            &f,
            AccountSignature::Session(sign(&f, &new_session)),
            contexts
        ),
        Ok(())
    );
}

#[test]
fn bundled_approvals_each_consume_a_use() {
    // Regression: __check_auth runs once per auth entry, so counting 1 per
    // entry let one bundled entry approve unlimited milestones under the
    // cap. MAX_USES=2: one entry bundling 2 approves consumes both uses.
    let f = setup();
    let contexts = vec![
        &f.env,
        ctx(&f, &f.escrow, "approve"),
        ctx(&f, &f.escrow, "approve_milestone"),
    ];
    assert_eq!(
        check(
            &f,
            AccountSignature::Session(sign(&f, &f.session)),
            contexts
        ),
        Ok(())
    );
    let client = SmartAccountClient::new(&f.env, &f.account);
    assert_eq!(client.policy().session_uses, MAX_USES);
    // Negative control: cap reached via bundling, next single approve denied.
    let contexts = vec![&f.env, ctx(&f, &f.escrow, "approve")];
    assert_eq!(
        check(
            &f,
            AccountSignature::Session(sign(&f, &f.session)),
            contexts
        ),
        Err(Ok(Error::SessionExhausted))
    );
    assert_eq!(client.policy().session_uses, MAX_USES);
}

#[test]
fn bundle_exceeding_remaining_uses_rejected_whole() {
    let f = setup();
    let client = SmartAccountClient::new(&f.env, &f.account);
    // Fresh bundle of MAX_USES+1 approves: rejected, consumes none.
    let contexts = vec![
        &f.env,
        ctx(&f, &f.escrow, "approve"),
        ctx(&f, &f.escrow, "approve_milestone"),
        ctx(&f, &f.escrow, "approve"),
    ];
    assert_eq!(
        check(
            &f,
            AccountSignature::Session(sign(&f, &f.session)),
            contexts
        ),
        Err(Ok(Error::SessionExhausted))
    );
    assert_eq!(client.policy().session_uses, 0);
    // Spend 1 of 2, then a bundle of 2 exceeds the 1 remaining: rejected
    // whole, counter unchanged; a single approve still fits exactly.
    let contexts = vec![&f.env, ctx(&f, &f.escrow, "approve")];
    assert_eq!(
        check(
            &f,
            AccountSignature::Session(sign(&f, &f.session)),
            contexts
        ),
        Ok(())
    );
    let contexts = vec![
        &f.env,
        ctx(&f, &f.escrow, "approve"),
        ctx(&f, &f.escrow, "approve_milestone"),
    ];
    assert_eq!(
        check(
            &f,
            AccountSignature::Session(sign(&f, &f.session)),
            contexts
        ),
        Err(Ok(Error::SessionExhausted))
    );
    assert_eq!(client.policy().session_uses, 1);
    let contexts = vec![&f.env, ctx(&f, &f.escrow, "approve_milestone")];
    assert_eq!(
        check(
            &f,
            AccountSignature::Session(sign(&f, &f.session)),
            contexts
        ),
        Ok(())
    );
    assert_eq!(client.policy().session_uses, MAX_USES);
}
