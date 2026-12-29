#!/usr/bin/env python3
"""Offline tests: mock Horizon lookup + mock hosted facilitator HTTP server.
Negative controls must fail closed (402 / invalid), never release evidence.
Run: python3 -m unittest discover -s tests -v   (from x402-facilitator/)
"""
import json
import os
import tempfile
import sys
import threading
import time
import unittest
import unittest.mock
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from facilitator import (  # noqa: E402
    HttpFacilitatorClient, LocalFacilitator, PaymentRequirements,
    ReplayStore, USDC_ISSUER, b64, default_replay_path, serve, unb64)

PAY_TO = "G" + "A" * 55
PAYER = "G" + "B" * 55
TX = "c" * 64
REQ = PaymentRequirements(pay_to=PAY_TO)


def payload(**over):
    p = {"x402Version": 2, "scheme": "exact", "network": "stellar:testnet",
         "asset": REQ.asset, "payTo": PAY_TO, "amount": REQ.amount,
         "txHash": TX, "expiresAt": time.time() + 60}
    p.update(over)
    return p


def iso(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def good_ops(amount="0.1000000", to=PAY_TO, issuer=USDC_ISSUER, ok=True,
             created_at=None):
    return [{"type": "payment", "asset_code": "USDC", "asset_issuer": issuer,
             "to": to, "from": PAYER, "amount": amount,
             "created_at": iso(time.time()) if created_at is None else created_at,
             "transaction_successful": ok}]


def local(ops=None):
    return LocalFacilitator(ReplayStore(), lookup=lambda tx: ops or good_ops())


def get(url, headers=None):
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, dict(r.headers), json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), json.load(e)


class LocalFacilitatorTests(unittest.TestCase):
    def test_supported_shape(self):
        s = local().supported()
        self.assertEqual(s["kinds"][0]["network"], "stellar:testnet")
        self.assertIn("local-proof", s["facilitator"])

    def test_verify_and_settle_happy_path(self):
        f = local()
        self.assertTrue(f.verify(payload(), REQ).is_valid)
        s = f.settle(payload(), REQ)
        self.assertTrue(s.success)
        self.assertEqual(s.transaction, TX)
        self.assertEqual(s.payer, PAYER)

    def test_replay_rejected_after_settle(self):
        f = local()
        self.assertTrue(f.settle(payload(), REQ).success)
        self.assertFalse(f.verify(payload(), REQ).is_valid)
        self.assertFalse(f.settle(payload(), REQ).success)

    def test_wrong_amount_payload_rejected(self):
        for amt in ("999999", "1000001", "0"):
            self.assertEqual(local().verify(payload(amount=amt), REQ).invalid_reason,
                             "invalid_amount_exact_required")

    def test_wrong_amount_on_chain_rejected(self):
        # payload claims exact, chain shows underpayment
        f = local(good_ops(amount="0.0900000"))
        self.assertFalse(f.verify(payload(), REQ).is_valid)

    def test_wrong_recipient_rejected(self):
        self.assertEqual(local().verify(payload(payTo=PAYER), REQ).invalid_reason,
                         "invalid_recipient")
        self.assertFalse(local(good_ops(to=PAYER)).verify(payload(), REQ).is_valid)

    def test_wrong_asset_network_scheme_version_rejected(self):
        for over, reason in [({"asset": "C" + "X" * 55}, "invalid_asset"),
                             ({"network": "stellar:pubnet"}, "invalid_network"),
                             ({"scheme": "upto"}, "invalid_scheme"),
                             ({"x402Version": 1}, "invalid_x402_version")]:
            self.assertEqual(local().verify(payload(**over), REQ).invalid_reason, reason)
        self.assertFalse(local(good_ops(issuer="G" + "Z" * 55))
                         .verify(payload(), REQ).is_valid)

    def test_expired_and_failed_tx_rejected(self):
        self.assertEqual(local().verify(payload(expiresAt=time.time() - 1), REQ)
                         .invalid_reason, "invalid_expired")
        self.assertFalse(local(good_ops(ok=False)).verify(payload(), REQ).is_valid)

    def test_horizon_failure_fails_closed(self):
        def boom(tx):
            raise RuntimeError("down")
        f = LocalFacilitator(ReplayStore(), lookup=boom)
        self.assertFalse(f.verify(payload(), REQ).is_valid)
        self.assertFalse(f.settle(payload(), REQ).success)

    def test_overpayment_on_chain_rejected_exact_only(self):
        for amt in ("0.1000001", "0.1100000", "1.0000000", "0.0999999"):
            f = local(good_ops(amount=amt))
            self.assertFalse(f.verify(payload(), REQ).is_valid, amt)
            self.assertFalse(f.settle(payload(), REQ).success, amt)

    def test_old_payment_reuse_rejected_despite_fresh_expiry(self):
        # Same recipient + exact amount, but paid long before this
        # challenge: a fresh expiresAt must not resurrect it.
        old = good_ops(created_at=iso(time.time() - 86_400))
        f = local(old)
        self.assertEqual(f.verify(payload(), REQ).invalid_reason,
                         "invalid_payment_too_old_or_undated")
        self.assertFalse(f.settle(payload(), REQ).success)
        for created in ("", "not-a-date", iso(time.time() + 3600)):
            f = local(good_ops(created_at=created))
            self.assertFalse(f.verify(payload(), REQ).is_valid, created)
        ops = good_ops(); del ops[0]["created_at"]
        self.assertFalse(local(ops).verify(payload(), REQ).is_valid)

    def test_replay_persists_across_restart(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "sub", "redeemed.json")
            f1 = LocalFacilitator(ReplayStore(path),
                                  lookup=lambda tx: good_ops())
            self.assertTrue(f1.settle(payload(), REQ).success)
            # New process/store instance over the same file: still spent.
            f2 = LocalFacilitator(ReplayStore(path),
                                  lookup=lambda tx: good_ops())
            self.assertEqual(f2.verify(payload(), REQ).invalid_reason,
                             "invalid_replay_already_redeemed")
            self.assertFalse(f2.settle(payload(), REQ).success)
            with open(path) as fh:
                self.assertEqual(json.load(fh), [TX])

    def test_corrupt_or_unwritable_replay_store_fails_closed(self):
        with tempfile.TemporaryDirectory() as d:
            bad = os.path.join(d, "bad.json")
            with open(bad, "w") as fh:
                fh.write('{"not": "a list"}')
            with self.assertRaises(ValueError):
                ReplayStore(bad)
            # Path under a regular file cannot be created: claim denied,
            # payment not released, and not marked spent in memory.
            blocker = os.path.join(d, "file")
            open(blocker, "w").close()
            store = ReplayStore(os.path.join(blocker, "redeemed.json"))
            self.assertFalse(store.claim(TX))
            self.assertNotIn(TX, store)

    def test_default_replay_path_env_override(self):
        with unittest.mock.patch.dict(os.environ,
                                      {"X402_REPLAY_STORE": "/tmp/x.json"}):
            self.assertEqual(default_replay_path(), "/tmp/x.json")


class ResourceServerTests(unittest.TestCase):
    def setUp(self):
        self.server = serve(local(), REQ, {"escrow_id": 3})
        self.url = f"http://127.0.0.1:{self.server.server_port}{REQ.resource}"

    def tearDown(self):
        self.server.shutdown()

    def test_402_challenge_header(self):
        code, headers, _ = get(self.url)
        self.assertEqual(code, 402)
        challenge = unb64(headers["PAYMENT-REQUIRED"])
        self.assertEqual(challenge["accepts"][0]["amount"], REQ.amount)
        self.assertEqual(challenge["accepts"][0]["payTo"], PAY_TO)

    def test_paid_request_releases_once_then_replay_402(self):
        h = {"PAYMENT-SIGNATURE": b64(payload())}
        code, headers, body = get(self.url, h)
        self.assertEqual(code, 200)
        self.assertEqual(body["evidence"]["escrow_id"], 3)
        self.assertTrue(unb64(headers["PAYMENT-RESPONSE"])["success"])
        code, _, body = get(self.url, h)  # replay
        self.assertEqual(code, 402)
        self.assertNotIn("evidence", body)

    def test_wrong_amount_and_malformed_never_release(self):
        for sig in (b64(payload(amount="1")), "not-base64!!", b64({"x": 1})):
            code, _, body = get(self.url, {"PAYMENT-SIGNATURE": sig})
            self.assertEqual(code, 402)
            self.assertNotIn("evidence", body)


class HttpFacilitatorClientTests(unittest.TestCase):
    """Mock hosted facilitator: proves wire shape + fail-closed behavior.
    This is NOT proof against the real OpenZeppelin facilitator."""

    def _mock(self, verify_body, settle_body, status=200):
        seen = []

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                seen.append(("GET", self.path, self.headers.get("Authorization")))
                self._send({"kinds": []})

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                seen.append(("POST", self.path, self.headers.get("Authorization"),
                             json.loads(self.rfile.read(n)) if n else None))
                self._send(verify_body if self.path == "/verify" else settle_body)

            def _send(self, body):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        return f"http://127.0.0.1:{srv.server_port}", seen

    def test_verify_settle_wire_shape_and_auth_header(self):
        base, seen = self._mock({"isValid": True, "payer": PAYER},
                                {"success": True, "transaction": TX,
                                 "network": "stellar:testnet", "payer": PAYER})
        c = HttpFacilitatorClient(base, api_key="test-key-not-real")
        self.assertTrue(c.verify(payload(), REQ).is_valid)
        self.assertTrue(c.settle(payload(), REQ).success)
        self.assertEqual([s[1] for s in seen], ["/verify", "/settle"])
        self.assertTrue(all(s[2] == "Bearer test-key-not-real" for s in seen))
        body = seen[0][3]
        self.assertEqual(body["paymentRequirements"]["payTo"], PAY_TO)
        self.assertEqual(body["paymentRequirements"]["amount"], REQ.amount)

    def test_facilitator_rejection_and_http_error_fail_closed(self):
        base, _ = self._mock({"isValid": False, "invalidReason": "nope"},
                             {"success": False, "errorReason": "nope"})
        c = HttpFacilitatorClient(base, api_key="k")
        self.assertFalse(c.verify(payload(), REQ).is_valid)
        self.assertFalse(c.settle(payload(), REQ).success)
        base401, _ = self._mock({}, {}, status=401)
        c401 = HttpFacilitatorClient(base401, api_key="")
        self.assertFalse(c401.verify(payload(), REQ).is_valid)
        self.assertFalse(c401.settle(payload(), REQ).success)

    def test_shape_mismatch_never_reaches_facilitator(self):
        base, seen = self._mock({"isValid": True}, {"success": True})
        c = HttpFacilitatorClient(base, api_key="k")
        self.assertFalse(c.verify(payload(amount="1"), REQ).is_valid)
        self.assertFalse(c.settle(payload(payTo=PAYER), REQ).success)
        self.assertEqual(seen, [])


if __name__ == "__main__":
    unittest.main()
