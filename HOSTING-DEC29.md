# Hosting — live: escrow Vue subdomain + GitHub Pages judge page ($0)

Status: **published.** Escrow Vue app (Vue 3 + Tailwind, `frontend/app/`)
is live at https://escrow.copperconsulting.xyz/ (TLS, static dist;
Helia bundle at `/helia/`, explorer at `/app/`). The judge page is live at
https://copperconsulting.github.io/stellar-escrow-ledger/ (GitHub
Pages from `docs/` on `main` of
`CopperConsulting/stellar-escrow-ledger`), verified HTTP 200 with
content byte-identical to `docs/index.html` on 2026-12-29
(stellar-market lane). Earlier text in this file said nothing was
published; that was stale and is corrected here. DoraHacks
submission itself is NOT submitted — that waits for the owner's
go (Jan 1).

## What would be hosted

Static files only: `docs/index.html` (judge page; vanilla JS re-verifies
the listed testnet transactions against Horizon in the browser, with a
recorded-proof fallback), `docs/app/` (live Vue 3 escrow explorer,
vendored, no CDN, read-only Soroban RPC reads) and `docs/demo.mp4`. No
backend, no secrets, no wallet. The page proves nothing by being
hosted: on-chain proof is the core escrow hashes in `README.md`
(37 unique, Horizon-verified 37/37, earlier deployed contracts — not
the current source), plus smart-account `__check_auth` and attestation
proven live 2026-12-29 (hashes in README). Facilitator, carrier and
marketplace lanes are local-only with zero on-chain proof; IPFS narrated
demo pinned recursive on two Kubo nodes (CID `bafybeigzy7zj6bqttz4uzhsd4ymdte2h45cbwdi7wyzjxeey3nvokzmcle`),
IPNS `k51qzi5uqu5diabexjux27opei80o2lftn614av7voojzh0zwnmcequvjpodrs` + DNSLink resolve to it.

## Options ($0)

1. **GitHub Pages from `docs/`** — `docs/.nojekyll` is already present.
   Owner step: repository Settings → Pages → deploy from branch,
   folder `/docs`. Result would be a `github.io` URL; do not claim it
   until it returns 200 and the Horizon live check runs there.
2. **IPFS** — content-addressed copy via `demo/ipfs_evidence.py` CID
   computation; retrieval is pin-dependent and not guaranteed without
   a pinner, so this is a mirror, not primary hosting.
3. **Local judge run (no hosting)** —
   `python3 -m http.server -d docs 8000`, then
   `http://localhost:8000`. Works offline except the Horizon check,
   which falls back to recorded proof.

## Publishing checklist (done 2026-12-29)

- [x] Published via GitHub Pages from `docs/` on `main`.
- [x] `python3 scripts/run_python_tests.py` green (229 Python +
      134 Node; 522 total with Rust suites).
- [x] No personal name, secret, or infrastructure detail in `docs/`
      (scrub grep clean in the stellar-market lane).
- [x] Published URL verified HTTP 200, byte-identical to
      `docs/index.html`; URL added to README/SUBMISSION-DRAFT.
      Re-verify after every push to `docs/` before claiming live.
