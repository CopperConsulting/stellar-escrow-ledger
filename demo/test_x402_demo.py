#!/usr/bin/env python3
"""x402_demo verify_payment tests: exact amount (never >=), old-payment
reuse, persistent replay. Offline: Horizon lookup injected.
Run: python3 -m unittest discover -s demo -p 'test_x402*.py' -v"""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent / "x402-facilitator"))
import x402_demo  # noqa: E402
from facilitator import ReplayStore  # noqa: E402

PAY_TO = "G" + "A" * 55
TX = "d" * 64
NOW = 1_767_000_000


def iso(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def ops(amount="0.1000000", created=NOW - 10, **over):
    op = {"type": "payment", "asset_code": "USDC",
          "asset_issuer": x402_demo.USDC_ISSUER, "to": PAY_TO,
          "from": "G" + "B" * 55, "amount": amount,
          "created_at": iso(created), "transaction_successful": True}
    op.update(over)
    return [op]


def verify(op_list, replay=None, tx=TX):
    return x402_demo.verify_payment(
        tx, pay_to=PAY_TO, lookup=lambda h: op_list,
        replay=replay if replay is not None else ReplayStore(), now=NOW)


class VerifyPayment(unittest.TestCase):
    def test_exact_amount_fresh_payment_accepted_once(self):
        replay = ReplayStore()
        ok, _ = verify(ops(), replay)
        self.assertTrue(ok)
        ok, reason = verify(ops(), replay)  # replay, same store
        self.assertFalse(ok)
        self.assertIn("replay", reason)

    def test_over_and_under_payment_rejected(self):
        for amt in ("0.1000001", "0.1100000", "1.0000000", "0.0999999", "0"):
            ok, _ = verify(ops(amount=amt))
            self.assertFalse(ok, amt)

    def test_old_payment_reuse_rejected(self):
        for created in (NOW - 86_400, NOW - x402_demo.MAX_PAYMENT_AGE_SECONDS - 1,
                        NOW + 3600):
            ok, reason = verify(ops(created=created))
            self.assertFalse(ok, created)
            self.assertIn("too old", reason)
        undated = ops(); del undated[0]["created_at"]
        self.assertFalse(verify(undated)[0])
        # Boundary: exactly at max age is still fresh.
        self.assertTrue(verify(ops(
            created=NOW - x402_demo.MAX_PAYMENT_AGE_SECONDS))[0])

    def test_replay_persists_across_restart(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "redeemed.json")
            self.assertTrue(verify(ops(), ReplayStore(path))[0])
            # Fresh store instance (restart) over same file: still spent.
            ok, reason = verify(ops(), ReplayStore(path))
            self.assertFalse(ok)
            self.assertIn("replay", reason)
            with open(path) as fh:
                self.assertEqual(json.load(fh), [TX])

    def test_wrong_recipient_issuer_failed_and_bad_hash(self):
        self.assertFalse(verify(ops(to="G" + "Z" * 55))[0])
        self.assertFalse(verify(ops(asset_issuer="G" + "Z" * 55))[0])
        self.assertFalse(verify(ops(transaction_successful=False))[0])
        self.assertFalse(verify(ops(type="create_account"))[0])
        self.assertFalse(verify(ops(), tx="not-a-hash")[0])
        def boom(h):
            raise RuntimeError("horizon down")
        ok, _ = x402_demo.verify_payment(
            TX, pay_to=PAY_TO, lookup=boom, replay=ReplayStore(), now=NOW)
        self.assertFalse(ok)  # fail closed


if __name__ == "__main__":
    unittest.main()
