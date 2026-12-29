#!/usr/bin/env python3
"""x402-style payment-gated release demo (honest scope, read this first).

What this is: a local HTTP endpoint that answers `402 Payment Required`
with x402-shaped payment requirements (scheme "exact", network
"stellar:testnet", USDC SAC asset, payTo, amount). The client pays for
real on Stellar testnet (0.10 testnet USDC, classic payment operation),
retries with the transaction hash in an `X-PAYMENT` header, and the
server verifies that payment against Horizon (asset, issuer, recipient,
EXACT amount -- overpayment rejects, scheme is "exact" -- successful,
fresh within the challenge window so an old payment cannot be reused,
and not replayed in a persistent on-disk redemption store that survives
restart) before releasing the escrow evidence payload.

What this is NOT: it does not use an x402 facilitator, does not settle a
Soroban SAC `transfer` authorization entry the way production x402 on
Stellar does, and is not a hosted paid API. It is a self-settled,
self-verified demo of the payment-gated release pattern wired to the
escrow contract's on-chain evidence. Productionizing means swapping the
Horizon check for a facilitator `/verify` + `/settle` call.

Requires: stellar CLI v30 identities escrow-client / escrow-freelancer
funded on testnet, client holding testnet USDC with a trustline.
Run: python3 demo/x402_demo.py
"""

import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request
from decimal import Decimal, InvalidOperation
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "x402-facilitator"))
from facilitator import ReplayStore, default_replay_path, op_created_at  # noqa: E402

USDC_ISSUER = "GBBD47IF6LWK7P7MDEVSCWR7DPUWV3NY3DTQEVFL4NAT4AQH3ZLLFLA5"
USDC_SAC = "CBIELTK6YBZJU5UP2WWQEUCYKLPU6AUNZ2BQ4WWFEIE3USCIHMXQDAMA"
CONTRACT_ID = "CAAIMBF7JSFEWLYKRAWGWB6ORLNNMD5HHCXZJQEJ2GNNGAAQRXAYJXIB"
PRICE_UNITS = 1_000_000  # 0.10 USDC, 7 decimals
HORIZON = "https://horizon-testnet.stellar.org"
STELLAR = os.path.expanduser("~/workspace/tools/stellar/v30/stellar")

# Evidence payload released after payment: escrow 3 (USDC milestones),
# read back from chain in the proof run; hashes are public testnet txs.
EVIDENCE = {
    "escrow_id": 3,
    "contract": CONTRACT_ID,
    "status": "Released",
    "asset": "USDC (Circle testnet issuer, via SAC)",
    "milestones_paid": ["2.5 USDC", "2.5 USDC"],
    "txs": {
        "create": "635de0113d871fa7d2fec67453167edc060d4f20448740a47f72a3b8303f9523",
        "approve_milestone_0": "34b0913ce523054f731979d3c178b00a4a233f8c25811c0a560ec37b68910ae2",
        "approve_milestone_1": "b3b896ebe0bde6346e5891cf90cd126ce1624e086b309ab7f3ed3c436e3232cf",
    },
}

# Payment must belong to this challenge: maxTimeout (120s) + 300s
# ledger/clock grace, mirroring LocalFacilitator. An old exact-amount
# payment to the same recipient is not a fresh payment.
MAX_PAYMENT_AGE_SECONDS = 420
_replay = None
_freelancer = None


def replay_store():
    """Persistent redemption store (survives restart); X402_REPLAY_STORE
    overrides the path. In-memory-only replay would let a restart
    resurrect every spent payment."""
    global _replay
    if _replay is None:
        _replay = ReplayStore(default_replay_path())
    return _replay


def stellar_address(identity):
    out = subprocess.run(
        [STELLAR, "keys", "address", identity], capture_output=True, text=True
    )
    return out.stdout.strip()


def freelancer_address():
    global _freelancer
    if _freelancer is None:
        _freelancer = os.environ.get("X402_PAY_TO") or stellar_address(
            "escrow-freelancer")
    return _freelancer


def horizon_ops(tx_hash):
    with urllib.request.urlopen(
        f"{HORIZON}/transactions/{tx_hash}/operations", timeout=20
    ) as resp:
        return json.load(resp)["_embedded"]["records"]


def verify_payment(tx_hash, pay_to=None, lookup=None, replay=None, now=None):
    """Verify a real testnet USDC payment to the freelancer via Horizon:
    exact amount, fresh, successful, and redeemed exactly once ever
    (persistent store). lookup/replay/pay_to/now injectable for tests."""
    tx_hash = (tx_hash or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", tx_hash):
        return False, "invalid transaction hash"
    replay = replay if replay is not None else replay_store()
    if tx_hash in replay:
        return False, "payment already redeemed (replay)"
    try:
        ops = (lookup or horizon_ops)(tx_hash)
    except Exception as exc:  # unknown hash, network error, etc.
        return False, f"horizon lookup failed: {exc}"
    pay_to = pay_to or freelancer_address()
    now = time.time() if now is None else now
    want = Decimal(PRICE_UNITS) / Decimal(10_000_000)
    saw_stale = False
    for op in ops:
        try:
            amount_ok = Decimal(str(op.get("amount"))) == want
        except InvalidOperation:
            amount_ok = False
        if not (
            op.get("type") == "payment"
            and op.get("asset_code") == "USDC"
            and op.get("asset_issuer") == USDC_ISSUER
            and op.get("to") == pay_to
            and amount_ok
            and op.get("transaction_successful", True)
        ):
            continue
        created = op_created_at(op)
        if created is None or created < now - MAX_PAYMENT_AGE_SECONDS \
                or created > now + 60:
            saw_stale = True
            continue
        if not replay.claim(tx_hash):
            return False, "payment already redeemed (replay)"
        return True, "verified on Horizon"
    if saw_stale:
        return False, "payment too old or undated (old-payment reuse rejected)"
    return False, "no matching exact-amount USDC payment operation in transaction"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path != "/escrow/3/evidence":
            self._json(404, {"error": "not found"})
            return
        payment = self.headers.get("X-PAYMENT")
        if not payment:
            self._json(
                402,
                {
                    "x402Version": 1,
                    "error": "X-PAYMENT header is required",
                    "accepts": [
                        {
                            "scheme": "exact",
                            "network": "stellar:testnet",
                            "asset": USDC_SAC,
                            "payTo": freelancer_address(),
                            "maxAmountRequired": str(PRICE_UNITS),
                            "resource": "/escrow/3/evidence",
                            "description": "Escrow evidence bundle (demo, self-settled)",
                        }
                    ],
                },
            )
            return
        ok, reason = verify_payment(payment.strip())
        if not ok:
            self._json(402, {"error": f"payment not accepted: {reason}"})
            return
        self._json(200, {"paid": True, "verification": reason, "evidence": EVIDENCE})

    def _json(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def get(url, headers=None):
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, json.load(resp)
    except urllib.error.HTTPError as err:
        return err.code, json.load(err)


def main():
    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/escrow/3/evidence"

    print("1) GET evidence without payment")
    status, body = get(url)
    print(f"   -> {status} {json.dumps(body)[:220]}...")
    assert status == 402

    print("2) Pay 0.10 testnet USDC client -> freelancer (real testnet tx)")
    proc = subprocess.run(
        [
            STELLAR, "tx", "new", "payment",
            "--source", "escrow-client", "--network", "testnet",
            "--destination", freelancer_address(),
            "--asset", f"USDC:{USDC_ISSUER}",
            "--amount", str(PRICE_UNITS),
        ],
        capture_output=True, text=True,
    )
    match = re.search(r"Signing transaction: ([0-9a-f]{64})", proc.stderr + proc.stdout)
    assert match, proc.stderr[-500:]
    tx_hash = match.group(1)
    print(f"   -> payment tx {tx_hash}")

    print("3) Retry with X-PAYMENT: <tx hash>")
    status, body = get(url, {"X-PAYMENT": tx_hash})
    print(f"   -> {status} paid={body.get('paid')} verification={body.get('verification')}")
    print(f"   -> evidence status={body['evidence']['status']} "
          f"milestones={body['evidence']['milestones_paid']}")
    assert status == 200

    print("4) Replay the same payment proof (must be rejected)")
    status, body = get(url, {"X-PAYMENT": tx_hash})
    print(f"   -> {status} {body.get('error')}")
    assert status == 402

    server.shutdown()
    print("x402-style demo OK (self-settled, Horizon-verified, no facilitator)")


if __name__ == "__main__":
    main()
