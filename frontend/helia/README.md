# Helia browser node (Vue + Tailwind)

Browser IPFS for Stellar Escrow Ledger evidence, built with Vite +
Vue 3 + Tailwind CSS 4 into `docs/app/helia/` (served at `/app/helia/`
by the static docs site). Testnet only.

## Build / test

```bash
cd frontend/helia
npm install
npm test        # node --test, pure peer-config + escrow logic
npm run build   # vite build -> ../../docs/app/helia (relative base)
python3 -m http.server --directory ../../docs 8000  # open /app/helia/
```

## Peers

- **Bootstrap**: four public IPFS bootstrap peers by dnsaddr
  (`src/peers.js`), resolving to browser-dialable wss endpoints;
  bootstrap tag TTL is infinite so browser connections persist.
- **Circuit relay**: listens on `/p2p-circuit` + `/webrtc`.
  Relay candidates (default: the bootstrap peers) are dialled
  best-effort; a reservation happens only on hop-capable peers and a
  relayed listen address in the UI is the proof.
- **Kubo**: our Kubo node is injected at runtime, never baked into
  the bundle (host details stay out of the repo; WebTransport /
  webrtc-direct certhashes rotate on Kubo restart):

  ```
  /app/helia/?kubo=/ip4/<host>/udp/4001/quic-v1/webtransport/certhash/<hash>/p2p/<peer-id>
  /app/helia/?kubo=<addr>&relay=<addr>&autostart=1
  ```

  `?bootstrap=` / `?relay=` / `?kubo=` repeat or comma-separate.
  Non-browser-dialable multiaddrs (bare tcp/udp) are rejected with a
  visible error. Kubo must listen on wss, WebTransport, or
  webrtc-direct for a browser to dial it (plain ws only from http
  origins).

## Kubo propagation

`propagateToKubo(bytes)` (UI button, or `?autopropagate=1` with
`?autostart=1`): UnixFS add → local pin → dial Kubo peer(s) → DHT
provide (bounded at 15s). Kubo fetches only when it wants the CID and
its RPC API is loopback-only, so pin replication completes when the
Kubo operator runs the exact `ipfs pin add <cid> …` command the UI
displays. Node-side dial proof for a Kubo/bootstrap address:

```bash
node scripts/kubo-dial-proof.mjs <multiaddr> [...]
```

## Stop

`node.stop()` is bounded (5s, then a bounded libp2p stop) and
idempotent; a hung `helia.stop()` with relay discovery in flight no
longer wedges Vue unmount. It reports `{ ok, timedOut }` honestly.

## Proof level (2026-12-29, build VM)

- Vite build succeeds; bundle in `docs/app/helia/`.
- Real headless Chromium loads the page at 360px
  (`docs/app/helia/helia-360.png`), Vue + Tailwind render, Helia node
  starts (peer ID minted), local add/pin works, bounded stop returns.
- The build VM's browser egress tunnel blocks direct internet from
  the browser (DoH fetch and raw wss fail there while curl works), so
  bootstrap/Kubo dials could not complete *from that browser*.
  From Node on the same VM, libp2p dialled a public bootstrap wss
  peer and our Kubo replica ws peer; Kubo identify advertises
  bitswap, kad, and circuit-relay hop. Browser dial + relay
  reservation + Kubo pin replication still need one run from a
  normal browser / the Kubo operator pin step.
