# Smart account demo — what it is, what it is not

`contracts/smart-account` is a minimal **Soroban custom account**
(the Stellar smart-account mechanism): a contract implementing
`CustomAccountInterface::__check_auth`. When any contract calls
`require_auth` on this account's address — as the escrow contract does
for its `client` (buyer) in `approve` / `approve_milestone` — the host
invokes `__check_auth` with the signature payload, the account's
signature, and the list of auth contexts being authorized. The account
itself decides whether the authorization is valid.

## Policy implemented

| Signer | Key | May authorize |
|---|---|---|
| Owner | ed25519 | Any contract-call context |
| Session (delegated) | ed25519 | Only `approve` / `approve_milestone` on one configured escrow contract, before `session_expires_at`, at most `session_max_uses` approve contexts total (counter stored on-chain, incremented by the number of approve contexts in each authorized entry — one entry can bundle several, and a bundle exceeding the remaining uses is rejected whole and consumes none) |

Neither signer may authorize contract deployment
(`CreateContract*` contexts). The signature type is a tagged union
(`Owner(sig)` / `Session(sig)`), so a session signature cannot be
replayed in the owner slot. The owner can rotate/revoke the session
key via `set_session` (guarded by the account's own `require_auth`;
the session signer cannot call it — it is outside session scope).

Use case for this escrow: the buyer delegates milestone approval to a
phone/session key that can release delivered milestones for, say, 24h
and at most N approvals, without that key being able to refund,
dispute, create escrows, or touch any other contract.

## Proven (tests, real ed25519 signatures, no mocked auth checks)

`cargo test -p smart-account` — 8 tests drive `__check_auth` via
`env.try_invoke_contract_check_auth` exactly as the soroban-sdk
custom-account example does:

- Owner authorizes an arbitrary contract call.
- Session authorizes scoped `approve_milestone`, use counter
  increments on-chain; use `max+1` rejected `SessionExhausted`.
- **Bundled-entry negative control:** one authorization entry bundling
  2 approves consumes 2 uses (the host calls `__check_auth` once per
  entry, so per-entry counting would have made the cap false); a
  bundle exceeding the remaining uses is rejected whole,
  counter unchanged.
- **Negative control:** attacker key rejected in both owner and
  session slots; session signature replayed as owner rejected;
  failed attempts consume no uses.
- **Negative control:** session at/after expiry rejected
  `SessionExpired`; owner still works.
- **Negative control:** session denied for `refund`/`dispute`/
  `create`/`set_session`, for the right function on the wrong
  contract, for an allowed call bundled with a denied call, and for
  deployment contexts (`SessionScopeDenied`); owner deployment also
  rejected (`UnsupportedContext`).
- Owner rotation: old session key stops verifying, new key works,
  counter resets. (The management call's `require_auth` is mocked in
  this one test; the auth policy itself is tested unmocked above.)

## Proven live on testnet (2026-12-29, `__check_auth` exercised)

`scripts/smart_account_live.py` (stellar-sdk; auth entries signed
off-chain as `Owner(sig)` / `Session(sig)` over the host signature
payload) ran 18 submitted transactions against the deployed smart
account `CCB75GBUWBMR2A374V5BY47QH374CTPAHTXFCLQRTZRY4UMDVIY44HEM` and
escrow `CBOJUYK3TVM2TRALRX6Z32IARENUMWYCLKTXXIGATYRTJF36PL3GFQZ2`
(ledgers 6512305-6512323). Full machine-readable record:
`docs/smart-account-live-evidence.json`; offline checks:
`tests/test_smart_account_live.py` (11 tests). Escrow id 6, four
0.01 XLM milestones, final state Released 400000/400000 stroops.
The session signer was an ephemeral ed25519 keypair rotated in by the
owner for the run (distinct from buyer/freelancer/arbitrator); the
original session policy was restored afterwards and verified
(session_uses back to 0). Rejections below are submitted transactions
that failed on-chain in `__check_auth`, not simulations.

| Step | Result | Tx hash |
|---|---|---|
| fund smart account 0.1 XLM | SUCCESS | `58a6f6163bb98e5d6bac8289004fb20e0da70b6d3a9c82829c8a718ee011d890` |
| owner set_session(ephemeral, +1h, max 10) | SUCCESS | `e133cdb853b950c2d45e6ac55d38fd076853de85e16e64cf647ddcdff17e96d3` |
| owner create_milestone_escrow(client=smart account) | SUCCESS | `1d89b393880a52092c7c1175c05d38ee05691400da6a1237ef224d757181c4f2` |
| freelancer deliver_milestone 0 | SUCCESS | `dcd45c89db535240a83269ff7a4ab421be623ecc2b23270f145113820e6bc759` |
| freelancer deliver_milestone 1 | SUCCESS | `ac817042c17c7dd423718dcac1bac1eecd194082d0257a77c672a4bb0aedda7d` |
| freelancer deliver_milestone 2 | SUCCESS | `66dfd07ef4d09cbefd1d9c3bfe740361e3b745dd181abfc7f27749e16ec5e44f` |
| freelancer deliver_milestone 3 | SUCCESS | `7b93d8e886d1dce3bf7d2cb6abf9585ddd3a6c07b72783a6fd45ed95c1e78711` |
| session approve_milestone 0 | SUCCESS | `0cab154cd3be0f1231d921d3178ff2f286d7bc5bdfccf84c80aa558a89690504` |
| session set_session REJECTED | FAILED | `d8d9415a2ce6e312844a4e4fa9751bc67c149261c716d3a33083466cb8707deb` |
| session dispute REJECTED | FAILED | `44395f0617f8d58bb6b7b17735cd113ef75f30f45aefe37dcddda0360b6f9672` |
| owner set_session(ephemeral, +1h, max 1) | SUCCESS | `7c708a06a34e6e72cd9ac4fcf2b217619a557c860db396f1a2df0931fa52450d` |
| session approve_milestone 1 (cap 1/1) | SUCCESS | `d4411faa8c052435870af68dcf9bcb9163e6727320b487a2eff7207f25c99180` |
| session approve_milestone 2 REJECTED exhausted | FAILED | `d94f11312e7a828c1e9b5664c47fd17d898d547499e5d1ffe681afbbb4b1a0b1` |
| owner set_session(ephemeral, expired, max 10) | SUCCESS | `fab7263d28fcd8e5777a886e13f44b1e9a571d4395168793282473cb063d0b73` |
| session approve_milestone 2 REJECTED expired | FAILED | `2519a3efeaa7c1f4ddc79c78100e6bf224debb8d6acff521357757c089f0086c` |
| owner approve_milestone 2 | SUCCESS | `5788fb34c416a821f5f3c06b25267d5a8bf6fbd1d4a6645bd7eae964b27769db` |
| owner approve_milestone 3 | SUCCESS | `5026f2b5a41aaa8d0e72dc725e9dc629c9edb5099d85d79e4c458b99b562e875` |
| owner restore original session policy | SUCCESS | `1775b7abf95e5b51485e0ae6c2029a92931c3a482c3fe7239a8ce5a2da363c6c` |

Session approve-only is therefore proven live, including all three
session limits: scope (`SessionScopeDenied` on `set_session` and
`dispute`), use cap (`SessionExhausted` at max_uses=1), and expiry
(`SessionExpired`), with the owner still able to approve afterwards.
Denied attempts consumed no session uses (counter read back on-chain).

## Honest limits — not claimed

- **Testnet only, demo amounts.** 0.01 XLM per milestone; the tx
  source/fee payer for every step was the owner account — what differed
  per step was the authorization signer (owner vs session). The
  deployed deployment itself: smart account wasm hash
  `30058ffb0d63f61f47b65a7028e55e1a6fbf8a0bb6e3ddbd88ab3b276629a457`,
  escrow wasm hash
  `2167df8ed6d53af6bdea62d4f8e469718c53f9c2eac623c7b200d18b1a144264`
  (upload/deploy hashes in git history / submission draft).
- No passkey/WebAuthn (secp256r1), no multisig, no social recovery,
  no spending-amount cap — the escrow `approve` auth context carries
  only escrow id + milestone index, so an amount cap cannot be read
  from the context; scope + expiry + use-count are the session limits.
  Passkey/multisig were scoped out of this lane: feasible as future
  work (secp256r1 host verify / threshold owner variant), not built.
- The live script needs `pip install stellar-sdk` (demo tool, not a
  repo runtime dependency) and the testnet demo identity files.
- Not audited; demo policy only.

## Integration point

No escrow-contract change is needed: create the escrow with
`client = <smart-account address>`. `approve`/`approve_milestone`
already call `escrow.client.require_auth()`, which routes to this
account's `__check_auth`. Funding (`create`) transfers tokens from
the client, so the account must hold the token balance and the owner
signer authorizes creation; the session signer can then only approve
releases within its limits.
