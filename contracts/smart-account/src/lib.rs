#![no_std]
//! Minimal Soroban smart account (custom account) for the escrow demo.
//!
//! WHAT THIS IS: a real Soroban custom account contract. It implements
//! `CustomAccountInterface::__check_auth`, which the Stellar host invokes
//! whenever `Address::require_auth` is called for this contract's address
//! (e.g. when this account is the `client`/buyer in the escrow contract and
//! `approve`/`approve_milestone` calls `escrow.client.require_auth()`).
//! The account decides for itself what a valid authorization is:
//!
//! - **Owner signer** (ed25519): may authorize any contract-call context.
//! - **Session signer** (ed25519, delegated): may authorize ONLY
//!   `approve` / `approve_milestone` calls on ONE configured escrow
//!   contract, only before `session_expires_at` (ledger timestamp), and
//!   only `session_max_uses` approve contexts in total. The host calls
//!   `__check_auth` once per authorization entry, and one entry can bundle
//!   several approve contexts, so the counter increments by the number of
//!   contexts in the entry -- counting 1 per entry would let a bundled
//!   entry approve arbitrarily many milestones under a nominal cap. An
//!   entry that would exceed the remaining uses is rejected whole and
//!   consumes none. The limit is enforced by the account, not the client.
//! - Neither signer may authorize contract deployment
//!   (`CreateContract*` contexts are rejected).
//!
//! WHAT THIS IS NOT: not a passkey/WebAuthn account, not a multisig, no
//! account recovery, no spending-amount cap (the escrow `approve` context
//! carries only escrow id + milestone index, not an amount, so a per-call
//! amount cap cannot be read from the auth context; scope + expiry +
//! use-count are the session limits here), and not audited. It is a
//! testnet-feasible demo of the custom-account mechanism: deploying it
//! and using it as the escrow buyer needs no protocol change, only the
//! usual Soroban auth-entry signing by the owner/session key off-chain.
//! That off-chain auth-entry construction is implemented in
//! `scripts/smart_account_live.py` and was exercised live on testnet
//! (docs/smart-account.md); the unit tests additionally drive
//! `__check_auth` directly via `env.try_invoke_contract_check_auth`,
//! exactly as the soroban-sdk custom-account example does.

use soroban_sdk::{
    auth::{Context, CustomAccountInterface},
    contract, contracterror, contractimpl, contracttype,
    crypto::Hash,
    Address, BytesN, Env, Symbol, Vec,
};

#[contracterror]
#[derive(Copy, Clone, Debug, Eq, PartialEq, PartialOrd, Ord)]
#[repr(u32)]
pub enum Error {
    NotInitialized = 1,
    UnsupportedContext = 2,
    SessionExpired = 3,
    SessionExhausted = 4,
    SessionScopeDenied = 5,
}

/// Which signer produced the signature, with the ed25519 signature over
/// the host-provided signature payload. The variant selects which stored
/// public key (and which policy) the signature is checked against, so a
/// session signature can never be replayed as an owner signature.
#[contracttype]
#[derive(Clone, Debug, Eq, PartialEq)]
pub enum AccountSignature {
    Owner(BytesN<64>),
    Session(BytesN<64>),
}

/// Public view of the session policy (no key material beyond pubkeys).
#[contracttype]
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Policy {
    pub owner_pubkey: BytesN<32>,
    pub session_pubkey: BytesN<32>,
    pub session_expires_at: u64,
    pub session_max_uses: u32,
    pub session_uses: u32,
    pub allowed_contract: Address,
}

#[contracttype]
enum DataKey {
    OwnerPubkey,
    SessionPubkey,
    SessionExpiresAt,
    SessionMaxUses,
    SessionUses,
    AllowedContract,
}

#[contract]
pub struct SmartAccount;

#[contractimpl]
impl SmartAccount {
    /// `allowed_contract` is the escrow contract the session signer may
    /// approve milestones on. `session_expires_at` is a ledger timestamp
    /// (seconds); `session_max_uses` caps total session authorizations.
    pub fn __constructor(
        env: Env,
        owner_pubkey: BytesN<32>,
        session_pubkey: BytesN<32>,
        session_expires_at: u64,
        session_max_uses: u32,
        allowed_contract: Address,
    ) {
        assert!(session_max_uses > 0, "session_max_uses must be > 0");
        let s = env.storage().instance();
        s.set(&DataKey::OwnerPubkey, &owner_pubkey);
        s.set(&DataKey::SessionPubkey, &session_pubkey);
        s.set(&DataKey::SessionExpiresAt, &session_expires_at);
        s.set(&DataKey::SessionMaxUses, &session_max_uses);
        s.set(&DataKey::SessionUses, &0u32);
        s.set(&DataKey::AllowedContract, &allowed_contract);
    }

    pub fn policy(env: Env) -> Result<Policy, Error> {
        let s = env.storage().instance();
        Ok(Policy {
            owner_pubkey: s.get(&DataKey::OwnerPubkey).ok_or(Error::NotInitialized)?,
            session_pubkey: s
                .get(&DataKey::SessionPubkey)
                .ok_or(Error::NotInitialized)?,
            session_expires_at: s
                .get(&DataKey::SessionExpiresAt)
                .ok_or(Error::NotInitialized)?,
            session_max_uses: s
                .get(&DataKey::SessionMaxUses)
                .ok_or(Error::NotInitialized)?,
            session_uses: s.get(&DataKey::SessionUses).unwrap_or(0),
            allowed_contract: s
                .get(&DataKey::AllowedContract)
                .ok_or(Error::NotInitialized)?,
        })
    }

    /// Rotate/revoke the session signer. Guarded by this account's own
    /// `require_auth`, i.e. in a real transaction the owner signature must
    /// authorize this call through `__check_auth` (the session signer
    /// cannot: `set_session` on this contract is outside its scope).
    /// Resets the use counter for the new session key.
    pub fn set_session(
        env: Env,
        session_pubkey: BytesN<32>,
        session_expires_at: u64,
        session_max_uses: u32,
    ) {
        env.current_contract_address().require_auth();
        assert!(session_max_uses > 0, "session_max_uses must be > 0");
        let s = env.storage().instance();
        s.set(&DataKey::SessionPubkey, &session_pubkey);
        s.set(&DataKey::SessionExpiresAt, &session_expires_at);
        s.set(&DataKey::SessionMaxUses, &session_max_uses);
        s.set(&DataKey::SessionUses, &0u32);
    }
}

#[contractimpl]
impl CustomAccountInterface for SmartAccount {
    type Signature = AccountSignature;
    type Error = Error;

    fn __check_auth(
        env: Env,
        signature_payload: Hash<32>,
        signature: AccountSignature,
        auth_contexts: Vec<Context>,
    ) -> Result<(), Error> {
        let s = env.storage().instance();
        match signature {
            AccountSignature::Owner(sig) => {
                let pubkey: BytesN<32> =
                    s.get(&DataKey::OwnerPubkey).ok_or(Error::NotInitialized)?;
                // Host panics (auth fails) if the signature does not verify.
                env.crypto()
                    .ed25519_verify(&pubkey, &signature_payload.into(), &sig);
                for context in auth_contexts.iter() {
                    match context {
                        Context::Contract(_) => (),
                        Context::CreateContractHostFn(_)
                        | Context::CreateContractWithCtorHostFn(_) => {
                            return Err(Error::UnsupportedContext)
                        }
                    }
                }
                Ok(())
            }
            AccountSignature::Session(sig) => {
                let pubkey: BytesN<32> = s
                    .get(&DataKey::SessionPubkey)
                    .ok_or(Error::NotInitialized)?;
                env.crypto()
                    .ed25519_verify(&pubkey, &signature_payload.into(), &sig);

                // Session limit 1: expiry (ledger timestamp).
                let expires_at: u64 = s
                    .get(&DataKey::SessionExpiresAt)
                    .ok_or(Error::NotInitialized)?;
                if env.ledger().timestamp() >= expires_at {
                    return Err(Error::SessionExpired);
                }
                // Session limit 3: scope — only milestone approvals on the
                // one configured escrow contract. Anything else (refund,
                // dispute, another contract, deployment) is denied, even
                // bundled in the same authorization as an allowed call.
                let allowed: Address = s
                    .get(&DataKey::AllowedContract)
                    .ok_or(Error::NotInitialized)?;
                let approve = Symbol::new(&env, "approve");
                let approve_milestone = Symbol::new(&env, "approve_milestone");
                if auth_contexts.is_empty() {
                    return Err(Error::SessionScopeDenied);
                }
                for context in auth_contexts.iter() {
                    match context {
                        Context::Contract(c)
                            if c.contract == allowed
                                && (c.fn_name == approve || c.fn_name == approve_milestone) =>
                        {
                            ()
                        }
                        _ => return Err(Error::SessionScopeDenied),
                    }
                }
                // Session limit 2: total use count, charged per approve
                // context in this entry (not per entry: a bundled entry
                // must not approve more milestones than the cap allows).
                // Checked after scope so a denied entry consumes nothing;
                // an entry exceeding the remaining uses is rejected whole.
                let max_uses: u32 = s
                    .get(&DataKey::SessionMaxUses)
                    .ok_or(Error::NotInitialized)?;
                let uses: u32 = s.get(&DataKey::SessionUses).unwrap_or(0);
                let requested = auth_contexts.len();
                let new_uses = uses
                    .checked_add(requested)
                    .filter(|total| *total <= max_uses)
                    .ok_or(Error::SessionExhausted)?;
                s.set(&DataKey::SessionUses, &new_uses);
                Ok(())
            }
        }
    }
}

#[cfg(test)]
mod test;
