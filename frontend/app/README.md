# Stellar Escrow Ledger — app shell (Vue 3 + Tailwind CSS v4)

Unified browser shell built Dec 29, 2026 under owner rule 19 ("all browser
via Vue + Tailwind — no plain HTML/JS/CSS browser apps"). New directory
only; no existing surface was edited (several are dirty in other lanes).

## Views (hash routes)

- `#/escrow` — recorded-proof contract/tx explorer (data copied from
  `docs/app/app.js`; live contract-storage reads still in `docs/app/`).
- `#/marketplace` — simulated marketplace checkout, ported from the plain
  `demo/marketplace/index.html` inline script into a pure state machine
  (`src/lib/escrowSim.js`). Simulated balances, no network, no real money.
- `#/checkout` — checkout *planner* (role validation, 30/40/remainder
  milestone split in BigInt base units). Does not sign or submit; onchain
  signing lives in `docs/app/checkout/` until that lane migrates it here.
- `#/helia` — Helia/IPFS topic + gateway-URL logic mirrored from
  `frontend/helia/src/helia-escrow.js` with a parity test. Node status is
  honestly gateway-only; the Helia/libp2p bundle is not wired in yet.

## Run / build / test

```sh
npm install
npm test        # node --test test/*.test.mjs  (13 tests)
npm run build   # vite build -> dist/ (relative base, host anywhere)
npm run dev     # local dev server
```

Rule-19 enforcement for this shell: `test/surface-audit.test.mjs` fails if
any view gains a `<style>` block or inline `style=`, or loses Tailwind
wiring (fail mode: test failure, blocks claiming the shell rule-19 clean;
rollback: delete this directory; the plain/Vue-only originals are untouched).

## Remaining non-Vue+Tailwind surfaces (not touched here)

| Surface | State | Owner/blocker |
|---|---|---|
| `docs/index.html` | plain HTML/CSS/JS | dirty in another lane — migrate after it lands |
| `docs/app/` (explorer) | Vue-only, custom CSS | clean but live-read logic; migrate into `#/escrow` |
| `docs/app/checkout/` | Vue-only, custom CSS | untracked, other lane — migrate into `#/checkout` |
| `demo/marketplace/index.html` | plain HTML/CSS/JS | superseded by `#/marketplace`; delete/redirect after owner OK |
| `frontend/helia/` | Vue composable, no UI | wire as dependency of `#/helia` for live node status |

Deploy/hosting (rule 18 subdomain + TLS) is owner-gated; nothing deployed.
