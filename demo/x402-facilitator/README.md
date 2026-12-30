# Lane 1 — x402 facilitator interface + local facilitator proof

Base: escrow repo head `1ce53c5`, branch intended `lane1-x402-facilitator`.
Delivered as standalone files outside the clone (see blocker note in lane
report); integration = copy `facilitator.py` + `tests/` into `demo/` and
wire `serve()` in place of the self-settled check in `demo/x402_demo.py`.

## Honest labeling — what may be claimed

| Claim | Status |
|---|---|
| x402 v2-shaped gate: 402 + `PAYMENT-REQUIRED`, retry `PAYMENT-SIGNATURE`, 200 + `PAYMENT-RESPONSE` | Implemented + tested locally |
| Facilitator interface (`/supported`, `/verify`, `/settle`) with exact-amount/recipient/asset/network checks, expiry, replay store | Implemented + tested (20 tests) |
| Local facilitator proof: verify payer-settled testnet USDC via Horizon, settle = one-time redemption | Implemented + live-verified 2026-12-29 against prior gate tx `c9284a1e…fa3f` (0.1000000 USDC, successful): verify valid, settle success, replay rejected, wrong amount/recipient rejected. Redemption now persists on disk by default (~/.cache/stellar-escrow/x402-redeemed.json, X402_REPLAY_STORE override) and old payments outside the challenge window reject even with a fresh expiresAt; that live check predates both changes, no new payment made |
| Hosted facilitator-backed settlement (OpenZeppelin Built-on-Stellar, Soroban auth entry, sponsored fees) | **NOT proven.** Client implemented; no API key generated (owner-gated registration step), no auth-entry payload settled through the hosted service. Do not claim it. |
| Self-hosted facilitator settlement (`selfhost/`, exact scheme, sponsored fees) | **Proven live on testnet 2026-12-29**: settle `c29a9899676f5017f03d39a2de443c4e67fb415c5895a89275dcf7524f4ac01a` (0.10 testnet USDC, facilitator-paid fee), tampered-amount + replay settles rejected; evidence `docs/x402-selfhost-evidence.json`, 24 node tests. Public endpoint NOT deployed (owner-gated subdomain + TLS) |
| Existing on-chain evidence (escrow 3, prior 0.10 USDC gate tx `c9284a1e…fa3f`) | Unchanged, from base repo |

## Why not hosted-facilitator proof in this lane

- Hosted testnet facilitator: `https://channels.openzeppelin.com/x402/testnet`
  (Stellar docs, updated 2026-12-10). `GET /supported` without a key
  answered `401 Unauthorized` on 2026-12-29 (verified live in this lane).
- A key is generated at `https://channels.openzeppelin.com/testnet/gen`
  (no auth per docs) — that is an account/registration + credential step,
  outside this lane's no-register gate; the owner's call.
- Production client flow also needs the payer to sign a Soroban SAC
  `transfer` authorization entry (e.g. `@x402/stellar` + `@x402/fetch`
  in Node), which needs the payer secret in-process. Not done here.

## Integration instructions (post-approval, ~30 min)

1. the owner generates testnet facilitator key; store in Secure Vault;
   export as `X402_FACILITATOR_API_KEY` only in the demo process env.
2. `curl -H "Authorization: Bearer $X402_FACILITATOR_API_KEY" https://channels.openzeppelin.com/x402/testnet/supported`
   — expect `stellar:testnet` / `exact` in kinds (record output).
3. Seller: `HttpFacilitatorClient()` + `serve(client, req, evidence)`
   from `facilitator.py` (already fail-closed; shape checked before
   any facilitator call).
4. Payer: Node `@x402/fetch` + `@x402/stellar` `ExactStellarScheme`
   signer for the testnet payer identity, wrapped fetch to the seller
   URL; payer needs testnet USDC trustline + balance (existing demo
   identity already used for 0.10 USDC gate). Secret via env only.
5. Negative controls live: replay same `PAYMENT-SIGNATURE` → 402;
   tamper amount/payTo in payload → 402 before facilitator call.
6. Record settlement tx hash from `PAYMENT-RESPONSE`, verify on
   Horizon/stellar.expert, then update README claim table — only then
   "facilitator-backed (testnet, OpenZeppelin)" may be claimed.

## Run tests (offline, $0, no cargo)

```
cd x402-facilitator && python3 -m unittest discover -s tests -v
```

## Automation note

`facilitator.py` serves the x402 gate rule (exact payment or no
resource). Invocation: imported by the demo server; inputs
`PAYMENT-SIGNATURE` header + `PaymentRequirements`; outputs 402/200 +
`PAYMENT-RESPONSE`; fail mode = block (402, no evidence) on any error;
evidence = settlement tx in receipt header + replay-store file;
disable = stop the demo server / revert to base `demo/x402_demo.py`;
negative controls = tests above (replay, wrong amount on payload and
on chain, wrong recipient, wrong asset/network/scheme/version, expiry,
failed tx, Horizon down, facilitator 401/rejection).
