#!/usr/bin/env python3
"""Exercise the deployed Soroban smart account's __check_auth on testnet.

What this proves (live, testnet only, no real funds):
  owner signer   -> set_session rotation, escrow create+fund, approve
  session signer -> approve_milestone only, within expiry + use cap
  session signer -> REJECTED (submitted tx, on-chain failure) for
                    set_session and dispute (scope), for approve past
                    the use cap (SessionExhausted), and for approve
                    after expiry (SessionExpired)

The session key is an ephemeral ed25519 keypair generated per run and
rotated in by the owner, so the session signer is distinct from the
buyer/freelancer/arbitrator demo identities. The original session
policy (pubkey/expiry/max-uses read at start) is restored in a finally
block and verified, so the deployed account ends as it was found
(session_uses reset to 0 by the restore rotation).

Auth-entry signing (the part docs/smart-account.md previously listed
as not implemented): each transaction is simulated (recording auth),
then every authorization entry is signed for its credential address --
the smart account's entry with the contract-defined signature shape
`Owner(sig)` / `Session(sig)` (ScVal vec [symbol, bytes64]) over the
host signature payload, classic G-address entries with the default
account signature. See `custom_signer` below.

Invocation:
  pip install stellar-sdk   # not a repo runtime dependency; demo tool
  python3 scripts/smart_account_live.py [--evidence PATH]

Identity mnemonics are read from ~/.config/stellar/identity/
escrow-{client,freelancer,arbitrator}.toml (override dir with
STELLAR_IDENTITY_DIR) and are never printed or written to evidence.
Exit code 0 only if every expected success succeeds, every expected
rejection fails on-chain, and the restored policy matches the original.
"""
import argparse
import json
import os
import pathlib
import re
import sys
import time

SMART_ACCOUNT = "CCB75GBUWBMR2A374V5BY47QH374CTPAHTXFCLQRTZRY4UMDVIY44HEM"
ESCROW = "CBOJUYK3TVM2TRALRX6Z32IARENUMWYCLKTXXIGATYRTJF36PL3GFQZ2"
NATIVE_SAC = "CDLZFC3SYJYDZT7K67VZ75HPJVIEUVNIXF47ZG2FB2RMQQVU2HHGCYSC"
RPC_URL = "https://soroban-testnet.stellar.org"
MILESTONE_STROOPS = 100_000  # 0.01 XLM per milestone, 4 milestones
FUND_STROOPS = 1_000_000     # 0.1 XLM top-up to the smart account

# Contract error codes from contracts/smart-account/src/lib.rs.
ERROR_NAMES = {1: "NotInitialized", 2: "UnsupportedContext",
               3: "SessionExpired", 4: "SessionExhausted",
               5: "SessionScopeDenied"}


# --- pure helpers (unit-tested without stellar_sdk / network) -------------

def parse_identity_mnemonic(toml_text):
    """Extract the seed_phrase from a stellar-cli identity TOML."""
    m = re.search(r'seed_phrase\s*=\s*"([^"]+)"', toml_text)
    if not m:
        raise ValueError("identity file has no seed_phrase")
    return m.group(1)


def classify_diagnostics(text):
    """Map diagnostic-event text to a smart-account error name, if any.

    Host diagnostics render contract errors as e.g. ``Error(Contract, #5)``
    or name the error directly; return the first known match.
    """
    for code, name in ERROR_NAMES.items():
        if name in text or f"Error(Contract, #{code})" in text:
            return name
    return None


def policy_matches(policy, original):
    """True when a read-back policy equals the original session policy."""
    return (policy["session_pubkey"] == original["session_pubkey"]
            and policy["session_expires_at"] == original["session_expires_at"]
            and policy["session_max_uses"] == original["session_max_uses"]
            and policy["session_uses"] == 0
            and policy["allowed_contract"] == original["allowed_contract"]
            and policy["owner_pubkey"] == original["owner_pubkey"])


def summarize(steps):
    """Count expected-success / expected-rejection steps that behaved."""
    ok = [s for s in steps if s["behaved"]]
    return {"steps": len(steps), "behaved": len(ok),
            "all_behaved": len(ok) == len(steps)}


# --- live driver ------------------------------------------------------------

class Live:
    def __init__(self):
        from stellar_sdk import Keypair, Network, SorobanServer
        self.Network = Network
        self.server = SorobanServer(RPC_URL)
        id_dir = pathlib.Path(os.environ.get(
            "STELLAR_IDENTITY_DIR",
            pathlib.Path.home() / ".config/stellar/identity"))
        self.kp = {}
        for name in ("client", "freelancer", "arbitrator"):
            text = (id_dir / f"escrow-{name}.toml").read_text()
            self.kp[name] = Keypair.from_mnemonic_phrase(
                parse_identity_mnemonic(text))
        self.owner = self.kp["client"]
        self.session = Keypair.random()  # ephemeral delegated session key
        self.steps = []

    # -- read helpers
    def simulate_native(self, contract, fn, args):
        from stellar_sdk import TransactionBuilder, scval, xdr
        acct = self.server.load_account(self.owner.public_key)
        tx = (TransactionBuilder(acct, self.Network.TESTNET_NETWORK_PASSPHRASE,
                                 base_fee=100)
              .append_invoke_contract_function_op(contract, fn, args)
              .set_timeout(30).build())
        sim = self.server.simulate_transaction(tx)
        if sim.error:
            raise RuntimeError(f"simulate {fn}: {sim.error}")
        return scval.to_native(xdr.SCVal.from_xdr(sim.results[0].xdr))

    def policy(self):
        p = self.simulate_native(SMART_ACCOUNT, "policy", [])
        return {"owner_pubkey": p["owner_pubkey"].hex(),
                "session_pubkey": p["session_pubkey"].hex(),
                "session_expires_at": p["session_expires_at"],
                "session_max_uses": p["session_max_uses"],
                "session_uses": p["session_uses"],
                "allowed_contract": p["allowed_contract"].address}

    def escrow_state(self, escrow_id):
        from stellar_sdk import scval
        e = self.simulate_native(ESCROW, "get", [scval.to_uint64(escrow_id)])
        return {"status": e["status"][0] if isinstance(e["status"], list)
                else str(e["status"]),
                "amount": e["amount"], "released_amount": e["released_amount"],
                "client": e["client"].address}

    # -- auth-entry signing
    def custom_signer(self, variant, keypair):
        """AuthorizationSigner returning Owner(sig)/Session(sig) ScVal."""
        from stellar_sdk import scval
        from stellar_sdk.auth import authorization_payload_hash

        def sign(preimage):
            sig = keypair.sign(authorization_payload_hash(preimage))
            return scval.to_vec([scval.to_symbol(variant),
                                 scval.to_bytes(sig)])
        return sign

    def bump_resources(self, tx):
        """Simulation records auth without running __check_auth, so its
        resource estimate omits the smart account's execution (ed25519
        verify + session-counter write). Declare headroom and make sure
        the smart account instance/code are in the footprint."""
        from stellar_sdk import Address, xdr
        data = tx.transaction.soroban_data
        res = data.resources
        res.instructions = xdr.Uint32(res.instructions.uint32 + 3_000_000)
        res.disk_read_bytes = xdr.Uint32(res.disk_read_bytes.uint32 + 100_000)
        res.write_bytes = xdr.Uint32(res.write_bytes.uint32 + 50_000)
        data.resource_fee = xdr.Int64(data.resource_fee.int64 + 1_000_000)
        tx.transaction.fee += 1_000_000
        sa = Address(SMART_ACCOUNT).to_xdr_sc_address()
        instance_key = xdr.LedgerKey(
            type=xdr.LedgerEntryType.CONTRACT_DATA,
            contract_data=xdr.LedgerKeyContractData(
                contract=sa,
                key=xdr.SCVal(
                    type=xdr.SCValType.SCV_LEDGER_KEY_CONTRACT_INSTANCE),
                durability=xdr.ContractDataDurability.PERSISTENT))
        fp = res.footprint
        rw = {k.to_xdr(): k for k in fp.read_write}
        ro = {k.to_xdr(): k for k in fp.read_only
              if k.to_xdr() != instance_key.to_xdr()}
        rw[instance_key.to_xdr()] = instance_key
        fp.read_write = list(rw.values())
        fp.read_only = list(ro.values())

    def invoke(self, label, contract, fn, args, signers, expect_success,
               expect_error=None):
        """Simulate, sign every auth entry, submit, poll, record evidence.

        signers: {credential_address: Keypair | ("Owner"|"Session", Keypair)}
        """
        from stellar_sdk import Address, TransactionBuilder, scval, xdr
        from stellar_sdk.auth import authorize_entry

        acct = self.server.load_account(self.owner.public_key)
        tx = (TransactionBuilder(acct, self.Network.TESTNET_NETWORK_PASSPHRASE,
                                 base_fee=100_000)
              .append_invoke_contract_function_op(contract, fn, args)
              .set_timeout(120).build())
        tx = self.server.prepare_transaction(tx)  # simulate + footprint/fees
        self.bump_resources(tx)
        valid_until = self.server.get_latest_ledger().sequence + 100
        op = tx.transaction.operations[0]
        signed_auth = []
        for entry in op.auth or []:
            cred = entry.credentials
            if cred.type == xdr.SorobanCredentialsType.SOROBAN_CREDENTIALS_SOURCE_ACCOUNT:
                signed_auth.append(entry)
                continue
            addr_creds = cred.address if cred.address is not None else cred.address_v2
            addr = Address.from_xdr_sc_address(addr_creds.address).address
            signer = signers.get(addr)
            if signer is None:
                raise RuntimeError(f"{label}: no signer for auth entry {addr}")
            if isinstance(signer, tuple):
                signer = self.custom_signer(signer[0], signer[1])
            signed_auth.append(authorize_entry(
                entry, signer, valid_until,
                self.Network.TESTNET_NETWORK_PASSPHRASE))
        op.auth = signed_auth
        tx.sign(self.owner)
        sent = self.server.send_transaction(tx)
        if sent.status == "ERROR":
            raise RuntimeError(f"{label}: send error {sent.error_result_xdr}")
        resp = self.server.poll_transaction(sent.hash, max_attempts=30)
        status = getattr(resp.status, "value", str(resp.status))
        retval = None
        if resp.result_meta_xdr:
            meta = xdr.TransactionMeta.from_xdr(resp.result_meta_xdr)
            versioned = getattr(meta, "v4", None) or getattr(meta, "v3", None)
            soroban_meta = getattr(versioned, "soroban_meta", None)
            if soroban_meta is not None and soroban_meta.return_value is not None:
                retval = scval.to_native(soroban_meta.return_value)
                if hasattr(retval, "address"):
                    retval = retval.address
        diag_text = ""
        error_name = None
        for d in (resp.diagnostic_events_xdr or []):
            try:
                event = xdr.DiagnosticEvent.from_xdr(d)
                diag_text += str(event) + "\n"
                for topic in event.event.body.v0.topics:
                    err = getattr(topic, "error", None)
                    if err is not None and err.type == xdr.SCErrorType.SCE_CONTRACT:
                        cc = getattr(err, "contract_code", None)
                        error_name = ERROR_NAMES.get(
                            cc.uint32 if cc is not None else err.code)
            except Exception:
                diag_text += d + "\n"
        if error_name is None and status == "FAILED":
            error_name = classify_diagnostics(diag_text)
        behaved = (status == "SUCCESS") if expect_success else (
            status == "FAILED"
            and (expect_error is None or error_name == expect_error))
        step = {"label": label, "contract": contract, "fn": fn,
                "tx_hash": sent.hash, "status": status,
                "ledger": resp.ledger, "return": retval,
                "expected": "success" if expect_success
                else f"rejection:{expect_error}",
                "error": error_name, "behaved": behaved}
        self.steps.append(step)
        print(f"{'OK ' if behaved else 'BAD'} {label}: {status} "
              f"tx={sent.hash} ledger={resp.ledger} "
              f"return={retval} error={error_name}", flush=True)
        if not behaved:
            raise RuntimeError(f"step {label} did not behave: {step}\n"
                               f"diagnostics:\n{diag_text[:2000]}")
        return step

    # -- the sequence
    def run(self):
        from stellar_sdk import scval
        now = int(time.time())
        original = self.policy()
        print("policy before:", json.dumps(original))
        assert original["owner_pubkey"] == self.owner.raw_public_key().hex(), \
            "owner identity does not match deployed owner_pubkey"
        assert original["allowed_contract"] == ESCROW
        count_before = self.simulate_native(ESCROW, "count", [])
        sa_balance_before = self.simulate_native(
            NATIVE_SAC, "balance", [scval.to_address(SMART_ACCOUNT)])
        owner_auth = {SMART_ACCOUNT: ("Owner", self.owner)}
        session_auth = {SMART_ACCOUNT: ("Session", self.session)}
        escrow_id = None
        try:
            # 1. Fund the smart account (SAC transfer, owner is source).
            self.invoke("fund smart account 0.1 XLM", NATIVE_SAC, "transfer",
                        [scval.to_address(self.owner.public_key),
                         scval.to_address(SMART_ACCOUNT),
                         scval.to_int128(FUND_STROOPS)],
                        {}, expect_success=True)
            # 2. Owner rotates in the ephemeral session key (owner auth).
            self.invoke("owner set_session(ephemeral, +1h, max 10)",
                        SMART_ACCOUNT, "set_session",
                        [scval.to_bytes(self.session.raw_public_key()),
                         scval.to_uint64(now + 3600), scval.to_uint32(10)],
                        owner_auth, expect_success=True)
            # 3. Owner creates+funds a 4-milestone escrow, client = SA.
            step = self.invoke(
                "owner create_milestone_escrow(client=smart account)",
                ESCROW, "create_milestone_escrow",
                [scval.to_address(SMART_ACCOUNT),
                 scval.to_address(self.kp["freelancer"].public_key),
                 scval.to_address(self.kp["arbitrator"].public_key),
                 scval.to_address(NATIVE_SAC),
                 scval.to_vec([scval.to_int128(MILESTONE_STROOPS)] * 4),
                 scval.to_uint64(now + 86_400),
                 scval.to_uint64(now + 172_800),
                 scval.to_uint64(0)],
                owner_auth, expect_success=True)
            escrow_id = step["return"]
            # 4. Freelancer delivers all four milestones.
            for i in range(4):
                self.invoke(f"freelancer deliver_milestone {i}", ESCROW,
                            "deliver_milestone",
                            [scval.to_uint64(escrow_id), scval.to_uint32(i),
                             scval.to_bytes(bytes([i + 1]) * 32)],
                            {self.kp["freelancer"].public_key:
                             self.kp["freelancer"]},
                            expect_success=True)
            # 5. Session approves milestone 0 (in scope, uses -> 1).
            self.invoke("session approve_milestone 0", ESCROW,
                        "approve_milestone",
                        [scval.to_uint64(escrow_id), scval.to_uint32(0)],
                        session_auth, expect_success=True)
            assert self.policy()["session_uses"] == 1
            # 6. Session scope rejections: rotate itself / dispute.
            self.invoke("session set_session REJECTED", SMART_ACCOUNT,
                        "set_session",
                        [scval.to_bytes(self.session.raw_public_key()),
                         scval.to_uint64(now + 7200), scval.to_uint32(99)],
                        session_auth, expect_success=False,
                        expect_error="SessionScopeDenied")
            self.invoke("session dispute REJECTED", ESCROW, "dispute",
                        [scval.to_uint64(escrow_id),
                         scval.to_address(SMART_ACCOUNT)],
                        session_auth, expect_success=False,
                        expect_error="SessionScopeDenied")
            assert self.policy()["session_uses"] == 1, \
                "denied session attempts must consume no uses"
            # 7. Use cap: owner re-issues session with max_uses=1.
            self.invoke("owner set_session(ephemeral, +1h, max 1)",
                        SMART_ACCOUNT, "set_session",
                        [scval.to_bytes(self.session.raw_public_key()),
                         scval.to_uint64(now + 3600), scval.to_uint32(1)],
                        owner_auth, expect_success=True)
            self.invoke("session approve_milestone 1 (cap 1/1)", ESCROW,
                        "approve_milestone",
                        [scval.to_uint64(escrow_id), scval.to_uint32(1)],
                        session_auth, expect_success=True)
            self.invoke("session approve_milestone 2 REJECTED exhausted",
                        ESCROW, "approve_milestone",
                        [scval.to_uint64(escrow_id), scval.to_uint32(2)],
                        session_auth, expect_success=False,
                        expect_error="SessionExhausted")
            # 8. Expiry: owner re-issues session already expired.
            self.invoke("owner set_session(ephemeral, expired, max 10)",
                        SMART_ACCOUNT, "set_session",
                        [scval.to_bytes(self.session.raw_public_key()),
                         scval.to_uint64(now - 60), scval.to_uint32(10)],
                        owner_auth, expect_success=True)
            self.invoke("session approve_milestone 2 REJECTED expired",
                        ESCROW, "approve_milestone",
                        [scval.to_uint64(escrow_id), scval.to_uint32(2)],
                        session_auth, expect_success=False,
                        expect_error="SessionExpired")
            # 9. Owner still approves the remaining milestones.
            for i in (2, 3):
                self.invoke(f"owner approve_milestone {i}", ESCROW,
                            "approve_milestone",
                            [scval.to_uint64(escrow_id), scval.to_uint32(i)],
                            owner_auth, expect_success=True)
        finally:
            # 10. Always restore the original session policy.
            from stellar_sdk import scval as _s
            self.invoke("owner restore original session policy",
                        SMART_ACCOUNT, "set_session",
                        [_s.to_bytes(bytes.fromhex(original["session_pubkey"])),
                         _s.to_uint64(original["session_expires_at"]),
                         _s.to_uint32(original["session_max_uses"])],
                        {SMART_ACCOUNT: ("Owner", self.owner)},
                        expect_success=True)
        final_policy = self.policy()
        restored = policy_matches(final_policy, original)
        print("policy after:", json.dumps(final_policy), "restored:", restored)
        evidence = {
            "network": "stellar-testnet",
            "smart_account": SMART_ACCOUNT, "escrow_contract": ESCROW,
            "native_sac": NATIVE_SAC,
            "owner_address": self.owner.public_key,
            "freelancer_address": self.kp["freelancer"].public_key,
            "arbitrator_address": self.kp["arbitrator"].public_key,
            "ephemeral_session_pubkey": self.session.raw_public_key().hex(),
            "escrow_id": escrow_id, "escrow_count_before": count_before,
            "smart_account_balance_stroops_before": sa_balance_before,
            "smart_account_balance_stroops_after": self.simulate_native(
                NATIVE_SAC, "balance", [scval.to_address(SMART_ACCOUNT)]),
            "policy_before": original, "policy_after": final_policy,
            "policy_restored": restored,
            "escrow_final": self.escrow_state(escrow_id)
            if escrow_id is not None else None,
            "steps": self.steps, "summary": summarize(self.steps),
            "honest_labels": [
                "testnet only; amounts are testnet XLM (0.01 XLM/milestone)",
                "session key is an ephemeral keypair rotated in by the "
                "owner for this run, not a passkey/WebAuthn credential",
                "tx source/fee payer for every step is the owner account; "
                "authorization is what differs (owner vs session signer)",
                "rejections are submitted transactions that failed "
                "on-chain in __check_auth, not simulations",
                "original session policy restored and verified after run",
            ],
        }
        if not restored or not evidence["summary"]["all_behaved"]:
            raise RuntimeError("run finished but verification failed")
        return evidence


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--evidence", default=None,
                    help="write evidence JSON to this path")
    args = ap.parse_args()
    evidence = Live().run()
    if args.evidence:
        pathlib.Path(args.evidence).write_text(
            json.dumps(evidence, indent=2) + "\n")
        print("evidence written:", args.evidence)
    print(json.dumps(evidence["summary"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
