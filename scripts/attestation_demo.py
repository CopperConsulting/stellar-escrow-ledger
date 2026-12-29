#!/usr/bin/env python3
"""Delivery-attestation oracle demo on Stellar testnet ($0, friendbot).

Buyer-registered oracle attests delivery live against a freshly deployed
current-source escrow, with forged / stale / replay negative controls:

  1. Deploy fresh escrow wasm; buyer funds 2 milestones (0.6 + 0.4 XLM).
  2. Buyer enables attestation: oracle Ed25519 pubkey (demo key generated
     in-process, seed never printed or stored -- NOT a carrier key),
     tracking_hash = SHA-256(demo.mp4), i.e. the identical digest inside
     the demo's IPFS CIDv1, so the on-chain config binds that CID's
     content. Honest label: in this demo the registered hash is the
     evidence digest, not a real carrier tracking identifier.
  3. Forged attestation (wrong oracle key) -> rejected.
  4. Stale attestation (genuine key, attested_at older than max_age)
     -> rejected (AttestationStale).
  5. Genuine attestation milestone 0, nonce 1 -> delivered, no pay.
  6. Exact replay milestone 0 -> rejected; nonce-1 attestation for
     milestone 1 -> rejected (AttestationReplayed).
  7. Genuine attestation milestone 1, nonce 2 -> delivered.
  8. Buyer approves milestone 0 -> seller paid; config/record/state
     read back on-chain.

Negative controls are submitted with --send=yes; if the CLI aborts on
simulation before submitting, the rejection is a live-RPC simulation
rejection against current ledger state, labeled as such in the output
(no failed-tx hash is claimed then). Successful txs are Horizon-verified.

Requires: stellar CLI on PATH (or STELLAR_BIN; falls back to
~/workspace/tools/stellar/v30/stellar (v30+ required; v22 cannot parse sdk-30 wasm)), testnet identities escrow-client /
escrow-freelancer / escrow-arbitrator, wasm built (stellar contract build).
Stdlib only: Ed25519 signing is a pure-Python RFC 8032 implementation,
checked against the RFC test vector in --selftest (not counted in the
counted test total). Writes JSON summary to /tmp/attestation-demo-result.json.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "demo"))
from ipfs_evidence import cidv1_raw, parse_cid  # noqa: E402

_fallback = os.path.expanduser("~/workspace/tools/stellar/v30/stellar")
STELLAR = os.environ.get("STELLAR_BIN") or (
    "stellar" if subprocess.run(["which", "stellar"], capture_output=True).returncode == 0
    else _fallback)
NETWORK = os.environ.get("NETWORK", "testnet")
BUYER = os.environ.get("CLIENT", "escrow-client")
SELLER = os.environ.get("FREELANCER", "escrow-freelancer")
ARBITRATOR = os.environ.get("ARBITRATOR", "escrow-arbitrator")
TOKEN = os.environ.get(
    "TOKEN", "CDLZFC3SYJYDZT7K67VZ75HPJVIEUVNIXF47ZG2FB2RMQQVU2HHGCYSC")
WASM = os.path.join(ROOT, "target/wasm32v1-none/release/escrow.wasm")
DEMO = os.path.join(ROOT, "demo.mp4")
MAX_AGE = 3600

# --- Pure-Python Ed25519 (RFC 8032 reference math) -----------------------
_b, _q = 256, 2 ** 255 - 19
_l = 2 ** 252 + 27742317777372353535851937790883648493
_d = -121665 * pow(121666, _q - 2, _q) % _q
_I = pow(2, (_q - 1) // 4, _q)


def _xrecover(y):
    xx = (y * y - 1) * pow(_d * y * y + 1, _q - 2, _q)
    x = pow(xx, (_q + 3) // 8, _q)
    if (x * x - xx) % _q != 0:
        x = (x * _I) % _q
    if x % 2 != 0:
        x = _q - x
    return x


_By = 4 * pow(5, _q - 2, _q) % _q
_B = [_xrecover(_By) % _q, _By % _q]


def _edwards(P, Q):
    x1, y1, x2, y2 = P[0], P[1], Q[0], Q[1]
    denom = pow(1 + _d * x1 * x2 * y1 * y2, _q - 2, _q)
    x3 = (x1 * y2 + x2 * y1) * denom % _q
    denom = pow(1 - _d * x1 * x2 * y1 * y2, _q - 2, _q)
    y3 = (y1 * y2 + x1 * x2) * denom % _q
    return [x3, y3]


def _scalarmult(P, e):
    if e == 0:
        return [0, 1]
    Q = _scalarmult(P, e // 2)
    Q = _edwards(Q, Q)
    if e & 1:
        Q = _edwards(Q, P)
    return Q


def _encodeint(y):
    return bytes((y >> (8 * i)) & 0xFF for i in range(_b // 8))


def _encodepoint(P):
    bits = [(P[1] >> i) & 1 for i in range(_b - 1)] + [P[0] & 1]
    return bytes(sum(bits[i * 8 + j] << j for j in range(8))
                 for i in range(_b // 8))


def _bit(h, i):
    return (h[i // 8] >> (i % 8)) & 1


def _publickey(seed32):
    h = hashlib.sha512(seed32).digest()
    a = 2 ** (_b - 2) + sum(2 ** i * _bit(h, i) for i in range(3, _b - 2))
    return _encodepoint(_scalarmult(_B, a)), a, h


def ed25519_keypair(seed32):
    pub, _, _ = _publickey(seed32)
    return pub


def ed25519_sign(seed32, msg):
    pub, a, h = _publickey(seed32)
    r = int.from_bytes(hashlib.sha512(h[32:] + msg).digest(), "little") % _l
    R = _encodepoint(_scalarmult(_B, r))
    k = int.from_bytes(hashlib.sha512(R + pub + msg).digest(), "little") % _l
    S = (r + k * a) % _l
    return R + _encodeint(S)


def selftest():
    # RFC 8032 TEST 1 (empty message).
    seed = bytes.fromhex(
        "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
    pub = ed25519_keypair(seed).hex()
    assert pub == ("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68"
                   "f707511a"), pub
    sig = ed25519_sign(seed, b"").hex()
    assert sig == ("e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065"
                   "224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe246"
                   "55141438e7a100b"), sig
    print("ed25519 selftest: RFC8032 TEST 1 OK (script self-check, "
          "not in the counted test total)")


# --- Stellar CLI plumbing -------------------------------------------------
result = {"steps": []}


def run(cmd, expect_fail=False):
    proc = subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT)
    if expect_fail:
        if proc.returncode == 0:
            raise SystemExit(f"expected failure but succeeded: {' '.join(cmd)}\n{proc.stdout}")
    elif proc.returncode != 0:
        raise SystemExit(f"command failed: {' '.join(cmd)}\n{proc.stdout}\n{proc.stderr}")
    return proc


def tx_hash(proc):
    match = re.search(r"/tx/([0-9a-f]{64})", proc.stderr)
    if match:
        return match.group(1)
    hashes = re.findall(r"\b[0-9a-f]{64}\b", proc.stderr)
    return hashes[0] if hashes else None


def horizon(tx):
    for _ in range(10):
        try:
            with urllib.request.urlopen(
                    f"https://horizon-testnet.stellar.org/transactions/{tx}",
                    timeout=15) as resp:
                data = json.load(resp)
                return {"successful": data["successful"],
                        "ledger": data["ledger"]}
        except Exception:
            time.sleep(2)
    return None


def record(step, proc, note="", expect_success=True):
    tx = tx_hash(proc)
    entry = {"step": step, "tx": tx, "stdout": proc.stdout.strip()[:500],
             "note": note}
    err = [ln.strip() for ln in proc.stderr.splitlines()
           if "Error" in ln or "error" in ln]
    if err:
        entry["error_lines"] = err[-3:]
    if tx:
        entry["horizon"] = horizon(tx)
        if expect_success and not (entry["horizon"] or {}).get("successful"):
            raise SystemExit(f"tx {tx} for {step} not successful on Horizon")
    result["steps"].append(entry)
    print(f"[{step}] tx={tx} {note} {entry['stdout'][:100]}")
    if err and not expect_success:
        print(f"    rejection: {err[-1][:220]}")
    return entry


def address(identity):
    return run([STELLAR, "keys", "address", identity]).stdout.strip()


def friendbot(addr):
    try:
        urllib.request.urlopen(
            f"https://friendbot.stellar.org/?addr={addr}", timeout=30).read()
        print(f"friendbot funded {addr}")
    except Exception as e:
        print(f"friendbot skip {addr}: {e}")


def invoke(contract, source, fn, *args, expect_fail=False, send_yes=False):
    cmd = [STELLAR, "contract", "invoke", "--id", contract,
           "--source", source, "--network", NETWORK]
    if send_yes:
        cmd.append("--send=yes")
    cmd += ["--", fn, *args]
    return run(cmd, expect_fail=expect_fail)


def payload(contract, escrow_id, milestone, tracking_hash, attested_at, nonce):
    # Exact layout of contracts/escrow attestation_message().
    return (b"stellar-escrow:delivery-attestation:v1" + contract.encode()
            + escrow_id.to_bytes(8, "big") + milestone.to_bytes(4, "big")
            + tracking_hash + attested_at.to_bytes(8, "big")
            + nonce.to_bytes(8, "big"))


def main():
    selftest()
    buyer, seller, arbitrator = address(BUYER), address(SELLER), address(ARBITRATOR)
    friendbot(buyer)
    friendbot(seller)

    demo_bytes = open(DEMO, "rb").read()
    tracking_hash = hashlib.sha256(demo_bytes).digest()
    cid = cidv1_raw(demo_bytes)
    assert parse_cid(cid)["digest_hex"] == tracking_hash.hex()
    result.update({"demo_bytes": len(demo_bytes),
                   "demo_sha256": tracking_hash.hex(), "demo_cid": cid,
                   "tracking_hash_binding": "tracking_hash = sha256(demo.mp4) "
                   "= CID digest (evidence digest, not a carrier tracking id)"})
    print(f"demo.mp4 {len(demo_bytes)}B sha256={tracking_hash.hex()} cid={cid}")

    contract = os.environ.get("CONTRACT_ID")
    if not contract:
        proc = run([STELLAR, "contract", "deploy", "--wasm", WASM,
                    "--source", BUYER, "--network", NETWORK])
        match = re.search(r"\bC[A-Z2-7]{55}\b", proc.stdout + proc.stderr)
        if not match:
            raise SystemExit(f"deploy: no contract id\n{proc.stdout}\n{proc.stderr}")
        contract = match.group(0)
        record("deploy_escrow", proc, contract)
    result["contract"] = contract
    result["wasm_sha256"] = hashlib.sha256(open(WASM, "rb").read()).hexdigest()
    print(f"contract: {contract} wasm_sha256={result['wasm_sha256']}")

    now = int(time.time())
    proc = invoke(contract, BUYER, "create_milestone_escrow",
                  "--client", buyer, "--freelancer", seller,
                  "--arbitrator", arbitrator, "--token", TOKEN,
                  "--milestone_amounts", '["6000000","4000000"]',
                  "--release_after", str(now + 3600),
                  "--refund_after", str(now + 7200),
                  "--challenge_window", "3600")
    escrow_id = int(proc.stdout.strip().strip('"'))
    record("create_milestone_escrow", proc, f"escrow_id={escrow_id} 0.6+0.4 XLM")
    result["escrow_id"] = escrow_id

    oracle_seed, forged_seed = os.urandom(32), os.urandom(32)
    oracle_pub = ed25519_keypair(oracle_seed)
    result["oracle_pubkey"] = oracle_pub.hex()
    result["oracle_label"] = ("demo oracle key generated in-process, seed "
                              "never printed/stored; not a carrier key")
    proc = invoke(contract, BUYER, "enable_delivery_attestation",
                  "--id", str(escrow_id),
                  "--oracle_pubkey", oracle_pub.hex(),
                  "--tracking_hash", tracking_hash.hex(),
                  "--max_age_secs", str(MAX_AGE))
    record("enable_delivery_attestation", proc,
           f"oracle_pub={oracle_pub.hex()[:16]}... tracking=demo sha256")

    def attest(step, milestone, attested_at, nonce, seed, expect_fail=False):
        msg = payload(contract, escrow_id, milestone, tracking_hash,
                      attested_at, nonce)
        sig = ed25519_sign(seed, msg)
        proc = invoke(contract, SELLER, "attest_delivery",
                      "--id", str(escrow_id), "--milestone", str(milestone),
                      "--tracking_hash", tracking_hash.hex(),
                      "--attested_at", str(attested_at),
                      "--nonce", str(nonce), "--signature", sig.hex(),
                      expect_fail=expect_fail, send_yes=expect_fail)
        kind = ("rejected (see error_lines; tx=null means CLI aborted on "
                "live simulation, no tx submitted)" if expect_fail else "accepted")
        return record(step, proc, f"milestone={milestone} nonce={nonce} {kind}",
                      expect_success=not expect_fail)

    attest("forged_attestation_rejected", 0, int(time.time()), 1,
           forged_seed, expect_fail=True)
    attest("stale_attestation_rejected", 0, int(time.time()) - MAX_AGE - 3600,
           1, oracle_seed, expect_fail=True)
    attest("attest_milestone_0", 0, int(time.time()), 1, oracle_seed)
    attest("replay_exact_rejected", 0, int(time.time()), 1,
           oracle_seed, expect_fail=True)
    attest("replay_nonce_rejected", 1, int(time.time()), 1,
           oracle_seed, expect_fail=True)
    attest("attest_milestone_1", 1, int(time.time()), 2, oracle_seed)

    proc = invoke(contract, BUYER, "approve_milestone",
                  "--id", str(escrow_id), "--milestone", "0")
    record("approve_milestone_0", proc, "attested milestone pays on approval")

    for fn, args in [("get_attestation_config", ["--id", str(escrow_id)]),
                     ("get_attestation_record",
                      ["--id", str(escrow_id), "--milestone", "0"]),
                     ("get_attestation_record",
                      ["--id", str(escrow_id), "--milestone", "1"]),
                     ("get", ["--id", str(escrow_id)])]:
        proc = invoke(contract, BUYER, fn, *args)
        record(f"readback_{fn}_{args[-1]}", proc)

    with open("/tmp/attestation-demo-result.json", "w") as f:
        json.dump(result, f, indent=2)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
    else:
        main()
