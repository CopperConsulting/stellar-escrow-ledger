# IPFS full feature set — Stellar Escrow Ledger (Dec 29, 2026)

Owner direction: full IPFS + Kubo + Helia browser + libp2p + associated,
not a subset. Testnet only; no submit/mainnet in this lane.

## Implemented
- `demo/ipfs_full.py` — dependency-free Kubo client + pure IPLD/CAR layer:
  UnixFS add/cat (chunked, any size via node), block put/get/stat,
  Bitswap stat/wantlist, DAG-CBOR receipt chain (evidence CID + prev
  receipt links, tamper/chain verification), CARv1 export/verify
  (trustless evidence bundle), pin add/ls/rm + multi-node replication
  quorum (worker-1 + worker-2), MFS versioned `/escrow/<id>/v<n>/`,
  IPNS key/publish/resolve + DNSLink TXT, gossipsub delivery/dispute
  event topics with ed25519-signed envelopes (HMAC legacy) + seq replay rejection, DHT
  provide/findprovs/findpeer, identify, swarm peers/connect, circuit-
  relay v2 + AutoNAT config + honest reachability, path/subdomain/
  trustless-CAR gateway URLs (`escrow.copperconsulting.xyz`), repo
  stat/gc (explicit only).
- `frontend/helia/` — Helia + js-libp2p in Vue: `useHelia` composable,
  UnixFS, DAG-CBOR receipts, CAR export, IDB pinning, IPNS, gossipsub
  events, kad-DHT client provider records, identify, AutoNAT, circuit
  relay, WebRTC/WebTransport/WebSockets, Noise/yamux, Bitswap via Helia.
  Gateway-only fallback until the node actually starts (honest status).

## Evidence (Dec 29, VM)
- Python: `tests/test_ipfs_full.py` 33/33 (negative controls: tamper,
  replay, wrong key, broken chain, missing CAR root, dead replica).
- Helia logic: `node --test` 5/5. All 21 helia/libp2p modules import.
- Helia live smoke (node, memory store): UnixFS add
  `bafkreibcwb6zvlznfhry63r4rrs3obiogyl63qh7xsp4soqisddql3s5wu`,
  cat round-trip exact, DAG receipt
  `bafyreicqxjkvzi6avf4iobssrq4p6owo4hh7ltlcyavbwxfnd6uvw3oi4i`,
  pin verified, protocols bitswap 1.2.0 + autonat 1.0.0. `helia.stop()`
  hung and was timeout-killed — shutdown hang is a known gap.

## Honest gaps / owed
- Kubo live: primary + replica nodes pin the narrated demo
  (`bafybeigzy7zj6bqttz4uzhsd4ymdte2h45cbwdi7wyzjxeey3nvokzmcle`) recursive, sha256 exact on both 2026-12-30 UTC;
  IPNS `k51qzi5uqu5diabexjux27opei80o2lftn614av7voojzh0zwnmcequvjpodrs` + DNSLink resolve to it. Replication quorum unit
  tests still use fake transports.
- Event signing is per-party ed25519 (pure-Python RFC8032, not constant-time); production
  needs a constant-time signer + pinned party keys.
- Helia bundle built into `docs/app/helia/` and live at
  escrow.copperconsulting.xyz/helia/; Helia-to-Kubo pin replication
  proven in Node (same js-libp2p stack); browser-tab dial unproven.
- Escrow Vue live at https://escrow.copperconsulting.xyz/ (TLS).
- IPNS publish/resolve live (above); daily republish cron on primary.
