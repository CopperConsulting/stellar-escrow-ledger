# Marketplace checkout demo (local mock, judge-runnable)

A working checkout flow on top of the escrow contract's semantics:
**product → USDC escrow create/fund → ship → deliver → inspect →
release**, with **dispute → arbitrator split** and **never-shipped →
refund** branches.

**Honest scope:** no real merchant, buyer, seller, order, or money.
The listing ("refurbished laptop, 120 USDC") and the Buyer / Seller /
Arbitrator roles are generic demo personas; balances are simulated
locally. Nothing touches the network, registers, or spends. The same
lifecycle is proven on Stellar testnet by the contract itself — see
the repo README (contract
`CAAIMBF7JSFEWLYKRAWGWB6ORLNNMD5HHCXZJQEJ2GNNGAAQRXAYJXIB`, testnet
USDC SAC `CBIELTK6YBZJU5UP2WWQEUCYKLPU6AUNZ2BQ4WWFEIE3USCIHMXQDAMA`).

## Run it (30 seconds, no install)

```bash
# Interactive page — just open the file, or serve it:
open demo/marketplace/index.html            # click through the checkout
python3 -m http.server -d demo/marketplace  # then http://localhost:8000

# CLI twin — all three scenarios with the contract call each step maps to:
python3 demo/marketplace/checkout.py                 # happy + dispute + refund
python3 demo/marketplace/checkout.py --scenario dispute --json

# Tests incl. negative controls (approve-before-delivery, double-pay,
# dispute lock, non-party/non-arbitrator, early refund, challenge window):
python3 -m unittest discover -s demo/marketplace -v
```

## Flow → contract mapping

| Checkout step | Soroban call (`contracts/escrow`) |
|---|---|
| Buyer checks out, 120 USDC split 36/48/36 | `create_milestone_escrow(client, freelancer, arbitrator, usdc_sac, [360000000,480000000,360000000], release_after, refund_after, challenge_window)` |
| Seller ships / parcel delivered / inspection evidence | `deliver_milestone(id, i, sha256(evidence))` |
| Buyer releases a stage | `approve_milestone(id, i)` (partial release) |
| Buyer silent past challenge window | `claim_milestone(id, i)` |
| Buyer confirms with acceptance code | `claim_with_zk_proof(id, i, proof)` (ZK path, see repo README) |
| Either party disputes | `dispute(id, caller)` — locks only the unreleased balance |
| Arbitrator settles | `rule(id, arbitrator, seller_bps)` — dust returns to buyer |
| Seller never ships | `refund(id)` after `refund_after` |

Guards in `checkout.py` mirror the contract's guard order and error
variants (`InvalidState`, `NotFound`, `InvalidAmount`, `SameParty`,
`NoArbitrator`, `NotParty`, `NotArbitrator`, `InvalidSplit`,
`ChallengeWindowOpen`, `TimelockNotReached`, `RefundNotAvailable`),
including terminal escrows never paying/refunding twice; amounts use
Stellar's 7-decimal integer units, so the demo's arithmetic is the
contract's arithmetic.

## Integration path (what a real marketplace wiring replaces)

1. Swap the mock ledger calls in `checkout.py` for `stellar contract
   invoke` (or a Soroban RPC client) against a deployed escrow —
   `scripts/demo.sh` already shows the invoke shape; only the
   milestone amounts, token (USDC SAC), and arbitrator change.
2. Buyer/seller sign with their own wallets (Freighter / smart
   account); the marketplace never custodies funds.
3. Evidence text becomes real tracking/delivery payloads; only its
   SHA-256 hash goes on-chain, as in the demo.
4. Mainnet use still needs the security + legal review the repo
   README calls out. No marketplace integration is claimed today.

## Onchain version

`docs/app/checkout/` is the real-transaction counterpart: Vue +
Freighter / ephemeral test keys funding milestone escrows on Stellar
testnet (deliver/approve/claim/dispute/rule/refund), proven live by
`scripts/marketplace_onchain_live.cjs`. This demo stays the offline
local mock.
