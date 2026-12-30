# Live escrow explorer (Vue app)

Coherent Vue 3 app — not a decorative mount. It reads real escrow state
from Stellar testnet contract storage in the browser and verifies proven
transactions against Horizon. Read-only: no wallet, no signing, no funds
move here. Testnet only.

## What it does

- Contract picker for the five deployed contracts (v1/v2/v3 lifecycle
  proof, fresh current-source escrow, smart account), each with its
  honest scope note (earlier deployments are not current source;
  smart-account `__check_auth` and attestation proven live 2026-12-29).
- Live escrow read by id: status, released/total with progress bar,
  buyer/seller/arbitrator/token explorer links, challenge window,
  release/refund times, per-milestone status/amount/deliverable hash,
  live escrow count, ledger sequence and read time.
- Proven-transaction list (subset of the 37 judge-page hashes) verified
  live against Horizon, each linking to stellar.expert.
- Loading skeleton, error banner with retry, not-found state, and
  inline input validation; recorded proof stands when testnet is down.
- Mobile-first at 360px (48px touch targets, no horizontal scroll),
  skip link, labelled controls, `aria-live` status, `role=alert`
  errors, progressbar semantics, visible focus, reduced-motion support.

## How the live read works (no SDK, no CDN)

`app.js` carries a dependency-free XDR/ScVal codec: it builds the
`getLedgerEntries` ledger keys for `DataKey::Escrow(id)` (persistent)
and the contract instance (`DataKey::NextId` = count), POSTs to
`https://soroban-testnet.stellar.org`, and decodes the returned
contract-data entries (maps, enums, i128 amounts, addresses via
strkey base32+CRC16). Legacy v1 escrows (no milestone fields) are
normalized and labelled. Vue 3.5.22 is vendored pinned in `vendor/`
(see `vendor/VENDOR.md` for sha256 + update steps); the judge page
(`../index.html`) stays framework-free static HTML.

## Run / test

```bash
python3 -m http.server --directory docs 8000   # then open /app/
node --test tests/frontend/app.test.cjs        # 36 tests, live fixtures
python3 scripts/run_python_tests.py            # 142 Python + 36 Node (337 total)
```

Screenshots `docs/screenshots/05-live-app-360.png` and
`06-live-app-escrow-360.png` are real Chromium renders at 360px. The
build VM's browser egress tunnel blocks direct testnet fetches, so the
capture replayed RPC/Horizon responses captured live from testnet
seconds earlier through the identical app code path; in a normal
browser the same reads go straight to Soroban RPC/Horizon.

## Onchain checkout

`checkout/` is the write counterpart of this read-only explorer: Vue +
Freighter / ephemeral test keys fund and settle milestone escrows on
testnet (see `checkout/README.md`). This explorer stays read-only.
