# Marketplace onchain checkout (Vue + Freighter / test keys)

Real Soroban transactions from the browser — the onchain counterpart of
the local mock in `demo/marketplace/`. Fund a 30/40/30 milestone escrow
(shipped / delivered / inspected & accepted) on Stellar **testnet**,
then deliver, approve (partial release), claim after the challenge
window, dispute, arbitrator-rule a basis-point split, or refund after
the deadline. Demo listing only; no real merchant, order, or money.

## Signing

- **Freighter** — connect and assign it to buyer, seller, or arbitrator.
  The page checks Freighter is on Testnet and refuses to sign otherwise;
  keys never touch the page.
- **Ephemeral test keys** — generated in memory, friendbot-funded,
  shown (with secrets, for Freighter import) under a testnet-only
  warning. Reload loses them. Never send mainnet funds to them.

Each role signs its own transaction as source account, so authorization
entries are source-account credentials; address-credential entries
(e.g. buyer authorizing a seller-sourced create) are signed locally for
test keys or via Freighter `signAuthEntry`.

## How it works (no SDK, no CDN)

`checkout.js` is a dependency-free core shared by the page and the Node
live driver: XDR/ScVal codec, strkey, SHA-256/512, Ed25519 (RFC 8032),
transaction assembly from `simulateTransaction` (footprint + resource
fee + recording-mode auth entries), envelope/auth signing, submit +
poll. Vue 3 is vendored in `../vendor/`; styling is Tailwind v4
(owner rule 19) — `checkout-tailwind.css` compiles to the committed
`checkout.css` via `scripts/build_checkout_css.sh`, no CDN; buttons mirror the contract
guards (`nextActions`) so doomed transactions are not offered, and the
contract still decides on-chain. Default contract is the deployed
current-source escrow
`CBOJUYK3TVM2TRALRX6Z32IARENUMWYCLKTXXIGATYRTJF36PL3GFQZ2`, default
token the native XLM SAC so friendbot keys can fund (USDC SAC
`CBIELTK6YBZJU5UP2WWQEUCYKLPU6AUNZ2BQ4WWFEIE3USCIHMXQDAMA` needs a
trustline + balance). Archived contract state needing a restore
transaction is reported, not handled.

## Run / test / live proof

```bash
python3 -m http.server --directory docs 8000   # then open /app/checkout/
node --test tests/frontend/checkout.test.cjs   # 21 tests, every core fn
bash scripts/build_checkout_css.sh             # rebuild Tailwind CSS
node scripts/marketplace_onchain_live.cjs \
  --evidence docs/marketplace-onchain-evidence.json
```

The live driver runs four escrows with fresh ephemeral keys — happy
(Released), dispute+rule 7000 bps (Settled), refund via buyer-signed
auth entry (Refunded), challenge-window claim (Released) — plus two
simulation-rejected negatives, asserting final states and balances.
Hosting note: per owner rule, a hosted service gets its own
copperconsulting.xyz subdomain with TLS; this page currently ships as
static files with the judge site and is not separately deployed.
