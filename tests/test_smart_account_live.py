#!/usr/bin/env python3
"""Offline tests for scripts/smart_account_live.py pure helpers + evidence.

Run: python3 -m unittest tests.test_smart_account_live
(no stellar_sdk, no network; the live run itself is the on-chain proof,
recorded in docs/smart-account-live-evidence.json)
"""
import importlib.util
import json
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location(
    "smart_account_live", ROOT / "scripts/smart_account_live.py")
sal = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sal)


class TestPureHelpers(unittest.TestCase):
    def test_parse_identity_mnemonic(self):
        self.assertEqual(
            sal.parse_identity_mnemonic('seed_phrase = "alpha beta gamma"'),
            "alpha beta gamma")

    def test_parse_identity_mnemonic_missing_raises(self):
        with self.assertRaises(ValueError):
            sal.parse_identity_mnemonic('public_key = "GABC"')

    def test_classify_contract_error_codes(self):
        self.assertEqual(sal.classify_diagnostics(
            "Error(Contract, #5)"), "SessionScopeDenied")
        self.assertEqual(sal.classify_diagnostics(
            "Error(Contract, #4)"), "SessionExhausted")
        self.assertEqual(sal.classify_diagnostics(
            "SessionExpired raised"), "SessionExpired")

    def test_classify_no_false_positive_on_budget_error(self):
        # Host budget errors also carry code 5; must not read as scope denial.
        self.assertIsNone(sal.classify_diagnostics(
            "SCError [type=7, code=5] instructions exceeds amount"))
        self.assertIsNone(sal.classify_diagnostics(""))

    def test_policy_matches(self):
        orig = {"session_pubkey": "aa", "session_expires_at": 10,
                "session_max_uses": 10, "session_uses": 0,
                "allowed_contract": "C1", "owner_pubkey": "bb"}
        self.assertTrue(sal.policy_matches(dict(orig), orig))
        for key, bad in [("session_pubkey", "cc"), ("session_uses", 1),
                         ("session_max_uses", 1), ("session_expires_at", 9),
                         ("allowed_contract", "C2"), ("owner_pubkey", "dd")]:
            mutated = dict(orig, **{key: bad})
            self.assertFalse(sal.policy_matches(mutated, orig), key)

    def test_summarize(self):
        steps = [{"behaved": True}, {"behaved": True}, {"behaved": False}]
        self.assertEqual(sal.summarize(steps),
                         {"steps": 3, "behaved": 2, "all_behaved": False})
        self.assertTrue(sal.summarize([{"behaved": True}])["all_behaved"])

    def test_deployed_constants(self):
        self.assertEqual(
            sal.SMART_ACCOUNT,
            "CCB75GBUWBMR2A374V5BY47QH374CTPAHTXFCLQRTZRY4UMDVIY44HEM")
        self.assertEqual(
            sal.ESCROW,
            "CBOJUYK3TVM2TRALRX6Z32IARENUMWYCLKTXXIGATYRTJF36PL3GFQZ2")


class TestEvidenceFile(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ev = json.loads(
            (ROOT / "docs/smart-account-live-evidence.json").read_text())

    def test_all_steps_behaved_with_hashes(self):
        self.assertTrue(self.ev["summary"]["all_behaved"])
        self.assertEqual(len(self.ev["steps"]), 18)
        for s in self.ev["steps"]:
            self.assertRegex(s["tx_hash"], r"^[0-9a-f]{64}$")
            self.assertTrue(s["behaved"], s["label"])

    def test_rejections_are_the_three_session_limits(self):
        rejected = {s["error"] for s in self.ev["steps"]
                    if s["status"] == "FAILED"}
        self.assertEqual(rejected, {"SessionScopeDenied",
                                    "SessionExhausted", "SessionExpired"})

    def test_policy_restored_and_escrow_released(self):
        self.assertTrue(self.ev["policy_restored"])
        self.assertEqual(self.ev["policy_before"]["session_pubkey"],
                         self.ev["policy_after"]["session_pubkey"])
        self.assertEqual(self.ev["policy_after"]["session_uses"], 0)
        self.assertEqual(self.ev["escrow_final"]["status"], "Released")
        self.assertEqual(self.ev["escrow_final"]["released_amount"],
                         self.ev["escrow_final"]["amount"])

    def test_no_secret_material_in_evidence(self):
        text = json.dumps(self.ev)
        self.assertNotIn("seed_phrase", text)
        self.assertNotRegex(text, r"\bS[A-Z2-7]{55}\b")


if __name__ == "__main__":
    unittest.main()
