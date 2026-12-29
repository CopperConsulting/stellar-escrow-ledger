#!/usr/bin/env python3
"""Negative controls + lifecycle tests for the marketplace checkout demo.
Run: python3 -m unittest discover -s demo/marketplace -v"""
import unittest

from checkout import (USDC, CheckoutError, Escrow, new_checkout,
                      scenario_dispute, scenario_happy, scenario_refund)


class HappyPath(unittest.TestCase):
    def test_full_checkout_releases_exact_price_to_seller(self):
        esc = scenario_happy()
        self.assertEqual(esc.status, "Released")
        self.assertEqual(esc.balances["Seller"], 120 * USDC)
        self.assertEqual(esc.balances["escrow"], 0)
        self.assertEqual(esc.balances["Buyer"], 0)

    def test_partial_release_pays_stage_by_stage(self):
        esc, now = new_checkout()
        esc.deliver(0, "tracking (demo)", now)
        esc.approve(0)
        self.assertEqual(esc.balances["Seller"], 36 * USDC)   # 30% shipped
        self.assertEqual(esc.balances["escrow"], 84 * USDC)

    def test_evidence_hash_recorded(self):
        esc, now = new_checkout()
        esc.deliver(0, "tracking (demo)", now)
        self.assertEqual(len(esc.milestones[0]["evidence_hash"]), 64)


class Guards(unittest.TestCase):
    def test_approve_before_delivery_rejected(self):
        esc, _ = new_checkout()
        with self.assertRaises(CheckoutError):
            esc.approve(0)

    def test_double_approve_rejected(self):
        esc, now = new_checkout()
        esc.deliver(0, "t", now); esc.approve(0)
        with self.assertRaises(CheckoutError):
            esc.approve(0)

    def test_double_deliver_rejected(self):
        esc, now = new_checkout()
        esc.deliver(0, "t", now)
        with self.assertRaises(CheckoutError):
            esc.deliver(0, "t again", now)

    def test_claim_inside_challenge_window_rejected_then_ok(self):
        esc, now = new_checkout()
        esc.deliver(0, "t", now)
        with self.assertRaises(CheckoutError):
            esc.claim(0, now + 3600)
        esc.claim(0, now + 86_400)
        self.assertEqual(esc.balances["Seller"], 36 * USDC)


class DisputePath(unittest.TestCase):
    def test_dispute_split_applies_only_to_locked_balance(self):
        esc = scenario_dispute()
        self.assertEqual(esc.status, "Settled")
        # 36 paid pre-dispute + 70% of locked 84 = 36 + 58.8
        self.assertEqual(esc.balances["Seller"], 948 * USDC // 10)
        self.assertEqual(esc.balances["Buyer"], 252 * USDC // 10)  # 30% of 84
        self.assertEqual(esc.balances["escrow"], 0)

    def test_dispute_locks_approve_and_refund(self):
        esc, now = new_checkout()
        esc.deliver(0, "t", now); esc.dispute("Buyer")
        with self.assertRaises(CheckoutError):
            esc.approve(0)
        with self.assertRaises(CheckoutError):
            esc.refund(now + 99 * 86_400)

    def test_non_party_cannot_dispute_non_arbitrator_cannot_rule(self):
        esc, now = new_checkout()
        with self.assertRaises(CheckoutError):
            esc.dispute("Arbitrator")
        esc.dispute("Seller")
        with self.assertRaises(CheckoutError):
            esc.rule("Buyer", 5000)
        with self.assertRaises(CheckoutError):
            esc.rule("Arbitrator", 10_001)


class RefundPath(unittest.TestCase):
    def test_no_delivery_refunds_buyer_in_full(self):
        esc = scenario_refund()
        self.assertEqual(esc.status, "Refunded")
        self.assertEqual(esc.balances["Buyer"], 120 * USDC)

    def test_refund_before_deadline_rejected(self):
        esc, now = new_checkout()
        with self.assertRaises(CheckoutError):
            esc.refund(now + 86_400)

    def test_refund_blocked_while_delivery_awaits_inspection(self):
        esc, now = new_checkout()
        esc.deliver(0, "t", now)
        with self.assertRaises(CheckoutError):
            esc.refund(now + 99 * 86_400)


class ContractMirrorGuards(unittest.TestCase):
    """Each guard/error name mirrors contracts/escrow/src/lib.rs."""

    def err(self, fn, name):
        with self.assertRaises(CheckoutError) as cm:
            fn()
        self.assertEqual(str(cm.exception), name)

    def test_create_guard_order_and_names(self):
        self.err(lambda: Escrow("B", "B", "A", [], 0), "InvalidMilestones")
        self.err(lambda: Escrow("B", "S", "B", [1], 0), "SameParty")
        self.err(lambda: Escrow("B", "S", "S", [1], 0), "SameParty")
        for bad in ([0], [-1], [1.5], [True], ["5"]):
            self.err(lambda b=bad: Escrow("B", "S", "A", b, 0), "InvalidAmount")

    def test_oob_is_notfound_after_state_check(self):
        esc, now = new_checkout()
        self.err(lambda: esc.deliver(99, "t", now), "NotFound")
        self.err(lambda: esc.deliver(-1, "t", now), "NotFound")
        self.err(lambda: esc.approve(99), "InvalidState")  # Funded first
        esc.deliver(0, "t", now)
        self.err(lambda: esc.approve(99), "NotFound")
        self.err(lambda: esc.claim(99, now), "NotFound")

    def test_terminal_escrow_never_pays_or_refunds_again(self):
        # Settled with a still-Delivered milestone: approve/claim/refund
        # must not move the already-split balance a second time.
        esc, now = new_checkout()
        esc.deliver(0, "t", now); esc.dispute("Buyer")
        esc.rule("Arbitrator", 5000)
        before = dict(esc.balances)
        self.err(lambda: esc.approve(0), "InvalidState")
        self.err(lambda: esc.claim(0, now + 99 * 86_400), "InvalidState")
        self.err(lambda: esc.refund(now + 99 * 86_400), "InvalidState")
        self.err(lambda: esc.deliver(1, "t", now), "InvalidState")
        self.err(lambda: esc.dispute("Buyer"), "InvalidState")
        self.assertEqual(esc.balances, before)
        # Released / Refunded are terminal too (refund must not
        # overwrite Released with a zero move).
        esc = scenario_happy()
        self.err(lambda: esc.refund(9_999_999_999), "InvalidState")
        self.assertEqual(esc.status, "Released")
        esc = scenario_refund()
        self.err(lambda: esc.refund(9_999_999_999), "InvalidState")
        self.assertEqual(esc.status, "Refunded")

    def test_claim_timelock_after_challenge_window(self):
        esc = Escrow("Buyer", "Seller", "Arbitrator", [100], refund_after=0,
                     challenge_window=10, release_after=1_000)
        esc.deliver(0, "t", 100)
        self.err(lambda: esc.claim(0, 109), "ChallengeWindowOpen")
        self.err(lambda: esc.claim(0, 110), "TimelockNotReached")
        esc.claim(0, 1_000)
        self.assertEqual(esc.balances["Seller"], 100)

    def test_refund_delivered_is_invalidstate_and_partial_refund(self):
        esc, now = new_checkout()
        esc.deliver(0, "t", now)
        self.err(lambda: esc.refund(now + 99 * 86_400), "InvalidState")
        esc.approve(0)  # partial paid; rest refundable at deadline
        self.err(lambda: esc.refund(now + 14 * 86_400 - 1),
                 "RefundNotAvailable")
        esc.refund(now + 14 * 86_400)  # exact deadline allowed
        self.assertEqual(esc.balances["Buyer"], 84 * USDC)
        self.assertEqual(esc.balances["Seller"], 36 * USDC)

    def test_no_arbitrator_and_auth_mirrors(self):
        esc = Escrow("Buyer", "Seller", None, [100], refund_after=0)
        self.err(lambda: esc.dispute("Buyer"), "NoArbitrator")
        self.err(lambda: esc.rule("Anyone", 5000), "NoArbitrator")
        esc, now = new_checkout()
        self.err(lambda: esc.deliver(0, "t", now, caller="Buyer"),
                 "Unauthorized")
        esc.deliver(0, "t", now, caller="Seller")
        self.err(lambda: esc.approve(0, caller="Seller"), "Unauthorized")
        self.err(lambda: esc.claim(0, now + 86_400, caller="Buyer"),
                 "Unauthorized")
        self.err(lambda: esc.refund(now, caller="Seller"), "Unauthorized")
        self.err(lambda: esc.rule("Arbitrator", 5000), "InvalidState")
        esc.dispute("Buyer")
        self.err(lambda: esc.rule("Arbitrator", -1), "InvalidSplit")
        self.err(lambda: esc.rule("Arbitrator", True), "InvalidSplit")


if __name__ == "__main__":
    unittest.main()
