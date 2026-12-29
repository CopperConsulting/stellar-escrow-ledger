#!/usr/bin/env python3
"""ZK acceptance-code delivery escrow demo on Stellar testnet ($0, friendbot).

Buyer-seller delivery flow:
  1. Buyer funds a two-milestone escrow (0.6 + 0.4 XLM) naming an arbitrator.
  2. Buyer enables the ZK gate: Groth16 verifying key + one MiMC-7
     acceptance commitment per milestone (tools/zk-prover). The acceptance
     code itself is generated locally and never sent on-chain.
  3. Seller delivers milestone 0 (evidence hash on-chain).
  4. A tampered proof is rejected on-chain (negative control).
  5. Buyer hands the seller the acceptance code off-chain (simulated here:
     same process); seller proves knowledge of it in zero knowledge and
     milestone 0 pays out. Same for milestone 1. Escrow ends Released.

Requires: stellar CLI v30+ on PATH (or STELLAR_BIN), cargo, funded-or-
friendbot-able testnet identities escrow-client / escrow-freelancer /
escrow-arbitrator, and the contract wasm built:
  stellar contract build
Set CONTRACT_ID to reuse a deployment instead of deploying fresh.
Prints every transaction hash; writes a JSON summary to /tmp/zk-demo-result.json.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STELLAR = os.environ.get("STELLAR_BIN", "stellar")
NETWORK = os.environ.get("NETWORK", "testnet")
BUYER = os.environ.get("CLIENT", "escrow-client")
SELLER = os.environ.get("FREELANCER", "escrow-freelancer")
ARBITRATOR = os.environ.get("ARBITRATOR", "escrow-arbitrator")
# Native XLM SAC on testnet
TOKEN = os.environ.get(
    "TOKEN", "CDLZFC3SYJYDZT7K67VZ75HPJVIEUVNIXF47ZG2FB2RMQQVU2HHGCYSC"
)
WASM = os.path.join(ROOT, "target/wasm32v1-none/release/escrow.wasm")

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
    # Prefer the explorer link the CLI prints; stderr also contains event
    # payloads (e.g. deliverable hashes) that look like tx hashes.
    match = re.search(r"/tx/([0-9a-f]{64})", proc.stderr)
    if match:
        return match.group(1)
    hashes = re.findall(r"\b[0-9a-f]{64}\b", proc.stderr)
    return hashes[0] if hashes else None


def verify_on_horizon(tx):
    for _ in range(10):
        try:
            with urllib.request.urlopen(
                f"https://horizon-testnet.stellar.org/transactions/{tx}", timeout=15
            ) as resp:
                return json.load(resp)["successful"]
        except Exception:
            time.sleep(2)
    return False


def record(step, proc, note=""):
    tx = tx_hash(proc)
    entry = {"step": step, "tx": tx, "stdout": proc.stdout.strip(), "note": note}
    if tx:
        entry["horizon_successful"] = verify_on_horizon(tx)
        if not entry["horizon_successful"]:
            raise SystemExit(f"tx {tx} for {step} not successful on Horizon")
    result["steps"].append(entry)
    print(f"[{step}] tx={entry['tx']} {note} {entry['stdout'][:120]}")
    return entry


def address(identity):
    return run([STELLAR, "keys", "address", identity]).stdout.strip()


def friendbot(addr):
    try:
        urllib.request.urlopen(f"https://friendbot.stellar.org/?addr={addr}", timeout=30).read()
        print(f"friendbot funded {addr}")
    except Exception as e:  # already funded is fine
        print(f"friendbot skip {addr}: {e}")


def prover(*args):
    proc = run(
        ["cargo", "run", "-q", "--manifest-path", "tools/zk-prover/Cargo.toml", "--", *args]
    )
    return proc.stdout.strip()


def invoke(contract, source, fn, *args, expect_fail=False):
    cmd = [
        STELLAR, "contract", "invoke", "--id", contract,
        "--source", source, "--network", NETWORK, "--", fn, *args,
    ]
    return run(cmd, expect_fail=expect_fail)


def main():
    buyer, seller, arbitrator = address(BUYER), address(SELLER), address(ARBITRATOR)
    friendbot(buyer)
    friendbot(seller)

    contract = os.environ.get("CONTRACT_ID")
    if not contract:
        proc = run([
            STELLAR, "contract", "deploy", "--wasm", WASM,
            "--source", BUYER, "--network", NETWORK,
        ])
        match = re.search(r"\bC[A-Z2-7]{55}\b", proc.stdout + proc.stderr)
        if not match:
            raise SystemExit(f"deploy: no contract id in output\n{proc.stdout}\n{proc.stderr}")
        contract = match.group(0)
        record("deploy", proc, contract)
    result["contract"] = contract
    print(f"contract: {contract}")

    now = int(time.time())
    proc = invoke(
        contract, BUYER, "create_milestone_escrow",
        "--client", buyer, "--freelancer", seller, "--arbitrator", arbitrator,
        "--token", TOKEN, "--milestone_amounts", '["6000000","4000000"]',
        "--release_after", str(now + 3600), "--refund_after", str(now + 7200),
        "--challenge_window", "3600",
    )
    escrow_id = int(proc.stdout.strip().strip('"'))
    record("create_milestone_escrow", proc, f"escrow_id={escrow_id} 0.6+0.4 XLM")
    result["escrow_id"] = escrow_id

    with tempfile.TemporaryDirectory() as tmp:
        pk, vk_path = os.path.join(tmp, "pk.bin"), os.path.join(tmp, "vk.json")
        prover("setup", "--pk-out", pk, "--vk-out", vk_path)
        vk = json.load(open(vk_path))
        code = prover("gen-code")  # acceptance code: local only, never on-chain
        commitments = [
            prover("commit", "--secret-code", code,
                   "--escrow-id", str(escrow_id), "--milestone", str(m))
            for m in (0, 1)
        ]
        proc = invoke(
            contract, BUYER, "enable_zk_release",
            "--id", str(escrow_id),
            "--vk_alpha", vk["alpha"], "--vk_beta", vk["beta"],
            "--vk_gamma", vk["gamma"], "--vk_delta", vk["delta"],
            "--vk_ic", json.dumps(vk["ic"]),
            "--commitments", json.dumps(commitments),
        )
        record("enable_zk_release", proc, "Groth16 VK + 2 commitments stored")

        proofs = []
        for m in (0, 1):
            out = prover("prove", "--pk", pk, "--secret-code", code,
                         "--escrow-id", str(escrow_id), "--milestone", str(m))
            proofs.append(json.loads(out)["proof"])

        import hashlib
        for m in (0, 1):
            evidence = hashlib.sha256(f"delivery-milestone-{m}".encode()).hexdigest()
            proc = invoke(contract, SELLER, "deliver_milestone",
                          "--id", str(escrow_id), "--milestone", str(m),
                          "--deliverable_hash", evidence)
            record(f"deliver_milestone_{m}", proc)
            if m == 0:
                # Negative control: valid points, C swapped from proof 1.
                proc = invoke(
                    contract, SELLER, "claim_with_zk_proof",
                    "--id", str(escrow_id), "--milestone", "0",
                    "--proof_a", proofs[0]["a"], "--proof_b", proofs[0]["b"],
                    "--proof_c", proofs[1]["c"], expect_fail=True,
                )
                err = [ln for ln in proc.stderr.splitlines() if "Error" in ln or "error" in ln]
                record("tampered_proof_rejected", proc, "; ".join(err[-2:])[:200])
            proc = invoke(
                contract, SELLER, "claim_with_zk_proof",
                "--id", str(escrow_id), "--milestone", str(m),
                "--proof_a", proofs[m]["a"], "--proof_b", proofs[m]["b"],
                "--proof_c", proofs[m]["c"],
            )
            record(f"claim_with_zk_proof_{m}", proc, "milestone paid, code never on-chain")

    proc = invoke(contract, BUYER, "get", "--id", str(escrow_id))
    record("final_state", proc)
    result["final_state"] = proc.stdout.strip()
    with open("/tmp/zk-demo-result.json", "w") as f:
        json.dump(result, f, indent=2)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
