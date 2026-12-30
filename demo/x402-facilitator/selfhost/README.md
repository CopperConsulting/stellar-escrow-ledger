# Self-hosted x402 facilitator (Stellar testnet, exact scheme)

Fallback for the hosted OpenZeppelin facilitator (which needs an
owner-generated API key): run our own facilitator endpoint. This is a
public-endpoint-ready HTTP shell (`GET /supported`, `POST /verify`,
`POST /settle`, `GET /health`) over `@x402/stellar` 2.35.0's
`ExactStellarScheme` facilitator — auth-entry validation, transaction
rebuild with the facilitator as source, fee sponsorship, Soroban RPC
submission, and confirmation polling are the library's, not
reimplemented here. Operator guards in `facilitator-server.mjs` run
before the scheme sees a request.

## Honest labeling — what may be claimed

| Claim | Status |
|---|---|
| Self-hosted facilitator settles x402 exact payments on Stellar testnet (signed Soroban auth entry, facilitator-sponsored fee) | **Proven live 2026-12-29.** Settle tx `c29a9899676f5017f03d39a2de443c4e67fb415c5895a89275dcf7524f4ac01a` (ledger 6512863, Horizon-verified successful, source = facilitator `GCJREYEZVNIKUIQG2YHJ3VSKDMDLK7XNWPNVXQO6PXI7ANWCMBTIYEOP`, fee 11,614 stroops paid by facilitator; payer `GBWC4UDB3YJIMWED6QTU3OFDVQL7FA2FOWPSHCLWDTOM2BATZEOF2BVZ` paid exactly 0.10 testnet USDC to `GCCQE2QWC7JS5PS22GMNHRUBMBH7PDUB3ZVMB7LXTOZJX3OD3Z2QD3XG`, payer XLM unchanged). First settle same run: `312dcdb31d7568e2d73d880c8339427457c0f8be400686918d16fdd2462a9001`. Evidence: `docs/x402-selfhost-evidence.json` |
| Negative controls live: tampered amount, replay | Proven in the same run: tampered requirements → `invalid_exact_stellar_payload_wrong_amount`; replayed payload → `invalid_exact_stellar_payload_simulation_failed` (auth nonce consumed on-chain). Neither settled |
| Hosted facilitator-backed settlement (OpenZeppelin) | **NOT proven.** No API key generated; do not claim it. This self-host path is the fallback that removes that dependency |
| Public hosted endpoint | **Deployed 2026-12-29** at https://x402.copperconsulting.xyz (TLS, `/health`+`/supported` 200, settle through public URL tx `7cc96bb3f14c2e873cd2aaa57d6dbea80fdcf80707f0f9dcc697f739d7ef378b`, tamper/replay fail closed; evidence `docs/x402-public-evidence.json`). Guards: payTo allowlist, 0.10 USDC cap, rate limits; secret server-env only |
| Mainnet | Not supported by this code: `parseConfig` rejects any network other than `stellar:testnet` |

The live run above used loopback (`127.0.0.1:4021`) with the demo
identities: facilitator = escrow-arbitrator (fee sponsor only), payer =
escrow-client, payTo = escrow-freelancer, `X402_ALLOWED_PAY_TO` pinned
to the freelancer, amount cap 2,000,000 base units. Testnet only; no
real funds moved.

## Run it

```bash
cd demo/x402-facilitator/selfhost
npm ci
FACILITATOR_SECRET=S... npm start        # 127.0.0.1:4021 by default
curl localhost:4021/supported
curl localhost:4021/health
```

Payer demo (verify + settle + tamper/replay negatives, writes evidence):

```bash
FACILITATOR_URL=http://127.0.0.1:4021 PAYER_SECRET=S... \
  PAY_TO=G... AMOUNT=1000000 EVIDENCE_PATH=/tmp/evidence.json npm run demo
```

Tests (24, every exported function, offline except the
`makeFacilitator` construction test which needs deps installed):

```bash
npm test
```

## Configuration (env only; secret never logged)

| Env | Default | Meaning |
|---|---|---|
| `FACILITATOR_SECRET` | required | Dedicated fee-paying testnet account secret |
| `HOST` / `PORT` | `127.0.0.1` / `4021` | Bind address (`0.0.0.0` only behind a TLS proxy) |
| `X402_NETWORK` | `stellar:testnet` | Anything else is rejected at startup |
| `X402_MAX_AMOUNT` | `1000000` | Per-payment cap, base units (0.10 USDC) |
| `X402_ALLOWED_ASSETS` | testnet USDC SAC | Comma-separated contract allowlist |
| `X402_ALLOWED_PAY_TO` | unset (any) | Comma-separated recipient allowlist |
| `X402_FACILITATOR_API_KEY` | unset (open) | Bearer key required on `/verify` + `/settle` when set |
| `X402_VERIFY_RATE_PER_MINUTE` / `X402_SETTLE_RATE_PER_MINUTE` | 60 / 10 | Per-IP fixed-window limits |
| `X402_MAX_BODY_BYTES` | 65536 | Request body cap (413 over) |
| `X402_MAX_TIMEOUT_SECONDS_CAP` | 300 | Cap on `maxTimeoutSeconds` |
| `X402_RPC_URL` | public testnet RPC | Custom Soroban RPC endpoint |

Security note: anyone who can reach `/settle` can make the facilitator
sponsor fees (scheme-capped at 50,000 stroops/tx) for transfers passing
the guards. For a public endpoint set an API key or a payTo allowlist,
keep the amount cap low, rate-limit at the proxy too, and fund the
facilitator account with only what fee sponsorship needs.

## Public deployment checklist (owner-gated)

1. Owner go for production deploy + subdomain choice
   (proposed `x402.copperconsulting.xyz`).
2. DNS record for the subdomain; TLS reverse proxy → `127.0.0.1:4021`.
3. Dedicated facilitator testnet account; secret placed in server env
   only (never in repo), funded with testnet XLM for fees.
4. `X402_FACILITATOR_API_KEY` set, amount cap + rate limits reviewed.
5. Verify live: `curl https://<subdomain>/supported` advertises
   exact/`stellar:testnet`; one settle through the public URL with
   tamper/replay negatives; only then claim the public endpoint.

## Automation note

Serves the x402 gate rule (exact payment or no settlement). Invocation:
`npm start` with env above. Inputs: `{paymentPayload,
paymentRequirements}` JSON. Outputs: x402 verify/settle JSON; fail mode
= block (`isValid:false` / `success:false`, 401/404/405/413/429 for
transport abuse). Evidence: settle tx hash in response +
`docs/x402-selfhost-evidence.json`. Disable: stop the process / remove
the proxy route. Negative controls: `selfhost.test.mjs` (24 tests) plus
the live tamper/replay run recorded in the evidence file.

## Hardening (Dec 29, 2026)

- Per-client rate buckets behind the loopback proxy (`X402_TRUST_PROXY=1`,
  XFF honored only from loopback peers — direct clients cannot spoof),
  bounded limiter memory, `Retry-After` on 429/503.
- Verify/settle concurrency caps (`X402_MAX_CONCURRENT_VERIFY` 16 /
  `X402_MAX_CONCURRENT_SETTLE` 4), facilitator-call timeout
  (`X402_FACILITATOR_TIMEOUT_MS` 90000 -> 504 fail-closed; a timed-out
  settle may still land on-chain, reconcile before retrying).
- Server DoS timeouts (headers 10s, request 120s, keep-alive 5s,
  maxConnections 128, maxHeadersCount 64), JSON content-type gate (415),
  transaction-size cap, security headers, request ids, structured JSON
  request logs (client key hashed, body/secret never logged).
- `/health` exposes uptime, in-flight, and counters for monitoring.
- Graceful SIGTERM/SIGINT drain (10s grace, then force-close).
- Config fail-closed: API key >= 16 chars when set, RPC URL https-only
  (loopback http allowed, no embedded credentials), strict bool parsing.
- Monitor: `node monitor.mjs` checks `/health` + `/supported` shape,
  exit 2 + optional `X402_ALERT_WEBHOOK` POST when unhealthy
  (negative controls in `monitor.test.mjs`).
- Tests: 40 (36 facilitator + 4 monitor), every exported function,
  negative controls for spoofed XFF, concurrency saturation, facilitator
  hang, limiter memory bound, wrong content type, shutdown drain.
