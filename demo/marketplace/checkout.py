#!/usr/bin/env python3
"""Marketplace checkout demo for Stellar Escrow Ledger — LOCAL MOCK.

Honest scope: no real merchant, buyer, seller, order, or money. The
listing and the three roles (Buyer / Seller / Arbitrator) are generic
demo personas. Balances are an in-memory ledger that mirrors the
Soroban contract's semantics (contracts/escrow/src/lib.rs) so a judge
can run the full checkout flow offline in seconds:

  product -> escrow create+fund (USDC milestones)
          -> ship (evidence hash) -> deliver (evidence hash)
          -> inspect -> release  ... or dispute -> arbitrator split
          ... or no delivery -> refund after deadline

Each step names the exact contract call it stands in for. The same
flow is proven on Stellar testnet by the contract itself (see repo
README: contract CAAIMBF7JSFEWLYKRAWGWB6ORLNNMD5HHCXZJQEJ2GNNGAAQRXAYJXIB,
testnet USDC SAC CBIELTK6YBZJU5UP2WWQEUCYKLPU6AUNZ2BQ4WWFEIE3USCIHMXQDAMA);
this demo does not touch the network.

Run:  python3 demo/marketplace/checkout.py [--scenario happy|dispute|refund|all]
Test: python3 -m unittest discover -s demo/marketplace -v
"""
import argparse
import hashlib
import json
import sys

USDC = 10_000_000  # Stellar assets use 7 decimals; amounts are integer units.
# Illustrative listing only — no real merchant or product is claimed.
PRODUCT = {"name": "Demo listing: refurbished laptop (illustrative)",
           "price_usdc": 120}
# Shipped / Delivered / Accepted split, as a marketplace would stage it.
MILESTONE_PCTS = [30, 40, 30]
MILESTONE_LABELS = ["Shipped", "Delivered", "Inspected & accepted"]


class CheckoutError(Exception):
    """Mirrors a contract Error variant (name kept identical).

    "Unauthorized" is the one exception: it stands in for a Soroban
    require_auth() trap, which has no Error variant on-chain."""


class Escrow:
    """In-memory mirror of one milestone escrow. Guards match lib.rs."""

    def __init__(self, buyer, seller, arbitrator, milestone_amounts,
                 refund_after, challenge_window=86_400, release_after=0):
        # Guard order mirrors create_inner in lib.rs exactly: empty
        # milestones, same-party (incl. arbitrator), then amounts.
        if not milestone_amounts:
            raise CheckoutError("InvalidMilestones")
        if buyer == seller or (arbitrator is not None
                               and arbitrator in (buyer, seller)):
            raise CheckoutError("SameParty")
        if any(not isinstance(a, int) or isinstance(a, bool) or a <= 0
               for a in milestone_amounts):
            raise CheckoutError("InvalidAmount")
        if sum(milestone_amounts) > 2**127 - 1:  # i128 checked_add
            raise CheckoutError("InvalidAmount")
        self.buyer, self.seller, self.arbitrator = buyer, seller, arbitrator
        self.amount = sum(milestone_amounts)
        self.released = 0
        self.status = "Funded"  # Funded|Delivered|Released|Refunded|Disputed|Settled
        self.milestones = [{"amount": a, "status": "Pending",
                            "evidence_hash": None, "delivered_at": None}
                           for a in milestone_amounts]
        self.refund_after, self.challenge_window = refund_after, challenge_window
        self.release_after = release_after
        # Mock token balances (units). Buyer starts funded; create+fund
        # moves the total into the escrow, exactly like the SAC transfer
        # in create_milestone_escrow.
        self.balances = {buyer: self.amount, seller: 0, "escrow": 0}
        self._move(buyer, "escrow", self.amount)
        self.log = []

    def _move(self, src, dst, amount):
        assert self.balances[src] >= amount, "insufficient mock balance"
        self.balances[src] -= amount
        self.balances[dst] += amount

    def _record(self, step, contract_call, detail):
        self.log.append({"step": step, "contract_call": contract_call,
                         "detail": detail, "status": self.status,
                         "balances_units": dict(self.balances)})

    def _milestone(self, i):
        # Contract: milestones.get(index).ok_or(NotFound); index is u32.
        if not isinstance(i, int) or isinstance(i, bool) \
                or not 0 <= i < len(self.milestones):
            raise CheckoutError("NotFound")
        return self.milestones[i]

    @staticmethod
    def _require(caller, expected):
        if caller is not None and caller != expected:
            raise CheckoutError("Unauthorized")  # require_auth trap

    def deliver(self, i, evidence_text, now, caller=None):
        """Seller submits evidence (tracking / delivery proof) hash."""
        self._require(caller, self.seller)
        if self.status not in ("Funded", "Delivered"):
            raise CheckoutError("InvalidState")
        m = self._milestone(i)
        if m["status"] != "Pending":
            raise CheckoutError("InvalidState")
        m["status"] = "Delivered"
        m["evidence_hash"] = hashlib.sha256(evidence_text.encode()).hexdigest()
        m["delivered_at"] = now
        self.status = "Delivered"
        self._record(MILESTONE_LABELS[i], "deliver_milestone(id, %d, hash)" % i,
                     "evidence sha256=%s…" % m["evidence_hash"][:16])

    def _pay(self, i):
        # pay_milestone: escrow must be Delivered (terminal/disputed
        # escrows can never pay again), then milestone must be Delivered.
        if self.status != "Delivered":
            raise CheckoutError("InvalidState")
        m = self._milestone(i)
        if m["status"] != "Delivered":
            raise CheckoutError("InvalidState")
        m["status"] = "Paid"
        self.released += m["amount"]
        self._move("escrow", self.seller, m["amount"])
        if self.released == self.amount:
            self.status = "Released"
        return m

    def approve(self, i, caller=None):
        """Buyer inspected this stage and releases it (partial release)."""
        self._require(caller, self.buyer)
        m = self._pay(i)
        self._record("Release: " + MILESTONE_LABELS[i],
                     "approve_milestone(id, %d)" % i,
                     "paid seller %s USDC" % fmt(m["amount"]))

    def claim(self, i, now, caller=None):
        """Seller claims after challenge window + release_after timelock
        if buyer stays silent (claim_inner order: milestone, challenge
        window, timelock, then pay_milestone state checks)."""
        self._require(caller, self.seller)
        m = self._milestone(i)
        if m["status"] != "Delivered":
            raise CheckoutError("InvalidState")
        if now < m["delivered_at"] + self.challenge_window:
            raise CheckoutError("ChallengeWindowOpen")
        if now < self.release_after:
            raise CheckoutError("TimelockNotReached")
        m = self._pay(i)
        self._record("Auto-release (challenge window passed): "
                     + MILESTONE_LABELS[i],
                     "claim_milestone(id, %d)" % i,
                     "paid seller %s USDC" % fmt(m["amount"]))

    def dispute(self, caller):
        if caller not in (self.buyer, self.seller):
            raise CheckoutError("NotParty")
        if self.arbitrator is None:
            raise CheckoutError("NoArbitrator")
        if self.status not in ("Funded", "Delivered"):
            raise CheckoutError("InvalidState")
        self.status = "Disputed"
        self._record("Dispute raised by " + caller, "dispute(id, caller)",
                     "locked %s USDC (unreleased only)"
                     % fmt(self.amount - self.released))

    def rule(self, caller, seller_bps):
        """Arbitrator splits the locked balance; dust returns to buyer."""
        if self.arbitrator is None:
            raise CheckoutError("NoArbitrator")
        if caller != self.arbitrator:
            raise CheckoutError("NotArbitrator")
        if self.status != "Disputed":
            raise CheckoutError("InvalidState")
        if not isinstance(seller_bps, int) or isinstance(seller_bps, bool) \
                or not 0 <= seller_bps <= 10_000:
            raise CheckoutError("InvalidSplit")
        locked = self.amount - self.released
        seller_amt = locked * seller_bps // 10_000
        buyer_amt = locked - seller_amt
        self.released += seller_amt
        self._move("escrow", self.seller, seller_amt)
        self._move("escrow", self.buyer, buyer_amt)
        self.status = "Settled"
        self._record("Arbitrator ruling %d bps to seller" % seller_bps,
                     "rule(id, arbitrator, %d)" % seller_bps,
                     "seller %s USDC, buyer refunded %s USDC"
                     % (fmt(seller_amt), fmt(buyer_amt)))

    def refund(self, now, caller=None):
        """Buyer reclaims still-locked funds if nothing awaits approval
        and the refund deadline passed (mirrors contract refund():
        terminal/disputed -> InvalidState, a Delivered milestone ->
        InvalidState, early -> RefundNotAvailable)."""
        self._require(caller, self.buyer)
        if self.status not in ("Funded", "Delivered"):
            raise CheckoutError("InvalidState")
        if any(m["status"] == "Delivered" for m in self.milestones):
            raise CheckoutError("InvalidState")
        if now < self.refund_after:
            raise CheckoutError("RefundNotAvailable")
        locked = self.amount - self.released
        self._move("escrow", self.buyer, locked)
        self.status = "Refunded"
        self._record("Refund to buyer", "refund(id)",
                     "returned %s USDC still locked" % fmt(locked))


def fmt(units):
    return ("%.7f" % (units / USDC)).rstrip("0").rstrip(".")


def new_checkout(now=1_700_000_000):
    price = PRODUCT["price_usdc"] * USDC
    amounts = [price * p // 100 for p in MILESTONE_PCTS]
    amounts[-1] += price - sum(amounts)  # exact total, dust in last stage
    esc = Escrow("Buyer", "Seller", "Arbitrator", amounts,
                 refund_after=now + 14 * 86_400)
    esc._record("Checkout: %s — %d USDC escrow created & funded"
                % (PRODUCT["name"], PRODUCT["price_usdc"]),
                "create_milestone_escrow(client, freelancer, arbitrator, "
                "usdc_sac, %s, …)" % amounts,
                "milestones shipped/delivered/accepted = %s USDC"
                % "/".join(fmt(a) for a in amounts))
    return esc, now


def scenario_happy():
    esc, now = new_checkout()
    esc.deliver(0, "tracking: carrier scan, parcel handed over (demo)", now)
    esc.approve(0)
    esc.deliver(1, "delivery confirmation + photo hash (demo)", now + 3 * 86_400)
    esc.approve(1)
    esc.deliver(2, "buyer inspection passed (demo)", now + 4 * 86_400)
    esc.approve(2)
    return esc


def scenario_dispute():
    esc, now = new_checkout()
    esc.deliver(0, "tracking: carrier scan (demo)", now)
    esc.approve(0)                       # shipped stage accepted, paid
    esc.deliver(1, "delivery confirmation (demo)", now + 3 * 86_400)
    esc.dispute("Buyer")                 # item not as described (demo)
    esc.rule("Arbitrator", 7000)         # 70/30 of the locked remainder
    return esc


def scenario_refund():
    esc, now = new_checkout()
    esc.refund(now + 15 * 86_400)        # seller never shipped (demo)
    return esc


SCENARIOS = {"happy": scenario_happy, "dispute": scenario_dispute,
             "refund": scenario_refund}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--scenario", choices=[*SCENARIOS, "all"], default="all")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    args = ap.parse_args(argv)
    names = list(SCENARIOS) if args.scenario == "all" else [args.scenario]
    out = {}
    for name in names:
        esc = SCENARIOS[name]()
        out[name] = {"final_status": esc.status, "log": esc.log,
                     "final_balances_usdc": {k: fmt(v)
                                             for k, v in esc.balances.items()}}
        if not args.json:
            print("\n== scenario: %s (LOCAL MOCK — no real merchant/order/money)"
                  % name)
            for e in esc.log:
                print("  %-52s [%s] %s" % (e["step"], e["contract_call"],
                                            e["detail"]))
            print("  final: %s | balances USDC %s"
                  % (esc.status, out[name]["final_balances_usdc"]))
    if args.json:
        print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
