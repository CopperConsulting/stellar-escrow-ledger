// Browser peer configuration for Helia/js-libp2p (pure, unit-tested).
//
// Bootstrap: the four public IPFS/libp2p bootstrap peers, addressed by
// dnsaddr so the wss endpoints behind them can rotate without a rebuild.
// Verified live 2026-12-29 via DNS-over-HTTPS: each
// _dnsaddr.<host>.bootstrap.libp2p.io TXT record resolves to a
// /dns4/.../tcp/<port>/wss/p2p/<id> address (browser-dialable), plus
// tcp and quic-v1 addresses a browser cannot use.
//
// Relay: a browser cannot listen on tcp/udp, so it listens on
// /p2p-circuit (circuit-relay v2 discovery mode: js-libp2p reserves a
// slot on any connected peer advertising the hop protocol, found via
// bootstrap + kad-DHT random walk) and /webrtc (browser-to-browser,
// signalled over a relayed connection). DEFAULT_RELAY_PEERS are dialled
// best-effort after start so hop-capable ones can offer a reservation;
// they default to the bootstrap peers. A reservation is NOT guaranteed
// by dialling them -- it happens only if the peer advertises
// /libp2p/circuit/relay/0.2.0/hop. Listening on a *specific*
// "<relay>/p2p-circuit" address instead would block node start until
// that one reservation succeeds or times out, so it is deliberately
// not done here.

export const DEFAULT_BOOTSTRAP_PEERS = Object.freeze([
  '/dnsaddr/bootstrap.libp2p.io/p2p/QmNnooDu7bfjPFoTZYxMNLWUQJyrVwtbZg5gBMjTezGAJN',
  '/dnsaddr/bootstrap.libp2p.io/p2p/QmQCU2EcMqAqQPR2i9bChDtGNJchTbq5TbXJJ16u19uLTa',
  '/dnsaddr/bootstrap.libp2p.io/p2p/QmbLHAnMoJPWSCR5Zhtx6BHJX9KiKNN6tpvbUcqanj75Nb',
  '/dnsaddr/bootstrap.libp2p.io/p2p/QmcZf59bWwK5XFi76CZX8cbJ4BhTzzA3gU1ZjYZcYW3dwt',
])

export const DEFAULT_RELAY_PEERS = DEFAULT_BOOTSTRAP_PEERS

export const BROWSER_LISTEN_ADDRS = Object.freeze(['/p2p-circuit', '/webrtc'])

// Transports a browser tab can actually dial. A bare /tcp/ or /udp/
// multiaddr is undialable from a page and would only produce failed
// dials, so it is rejected at config time instead of at runtime.
const BROWSER_DIALABLE = ['/wss', '/ws', '/webtransport', '/webrtc-direct', '/dnsaddr/', '/p2p-circuit']

export function isBrowserDialable(addr) {
  if (typeof addr !== 'string' || !addr.startsWith('/')) return false
  if (!/\/(p2p|ipfs)\/[^/]+/.test(addr)) return false // must name a peer
  return BROWSER_DIALABLE.some((t) => addr.includes(t))
}

function normalizePeers(peers, label) {
  if (peers == null) return null // caller wants the default
  if (!Array.isArray(peers)) throw new TypeError(`${label} must be an array of multiaddrs`)
  const seen = new Set()
  const out = []
  for (const peer of peers) {
    const addr = String(peer).trim()
    if (!isBrowserDialable(addr)) {
      throw new Error(`${label}: not a browser-dialable peer multiaddr: ${peer}`)
    }
    if (!seen.has(addr)) { seen.add(addr); out.push(addr) }
  }
  return out
}

export function peerIdFromMultiaddr(addr) {
  const m = /\/(?:p2p|ipfs)\/([^/]+)/.exec(String(addr))
  return m ? m[1] : null
}

/**
 * Resolve bootstrap/relay/Kubo peers + listen addresses.
 * `undefined`/`null` means "use the public defaults"; an explicit
 * empty array means "none" (offline / gateway-only testing).
 * `kuboPeers` are our own Kubo node(s): no public default exists and
 * the host address is deliberately not baked into the bundle, so they
 * are injected at runtime (see parsePeerOverrides). Kubo peers join
 * the bootstrap list (so libp2p keeps redialling them) and are also
 * dialled explicitly; for a browser to dial Kubo it must listen on
 * wss / webtransport / webrtc-direct, not only tcp+quic.
 */
export function resolvePeerConfig({ bootstrapPeers, relayPeers, kuboPeers } = {}) {
  const kubo = normalizePeers(kuboPeers, 'kuboPeers') ?? []
  const bootstrap = normalizePeers(bootstrapPeers, 'bootstrapPeers')
    ?? [...DEFAULT_BOOTSTRAP_PEERS]
  const relay = normalizePeers(relayPeers, 'relayPeers')
    ?? [...DEFAULT_RELAY_PEERS]
  return {
    bootstrapPeers: [...new Set([...bootstrap, ...kubo])],
    relayPeers: relay,
    kuboPeers: kubo,
    kuboPeerIds: kubo.map(peerIdFromMultiaddr),
    listenAddrs: [...BROWSER_LISTEN_ADDRS],
    // Browsers need constant bootstrap connections (peer discovery and
    // relay discovery both ride on them), so the bootstrap tag must
    // not expire after the 2-minute libp2p default.
    bootstrapTagTTL: Infinity,
  }
}

/**
 * Runtime peer injection from the page URL, e.g.
 *   helia/?kubo=/dns4/host.example/tcp/4443/wss/p2p/12D3KooW...
 * Repeat the parameter (or comma-separate) for several peers.
 * Invalid entries are reported, not silently dropped.
 */
export function parsePeerOverrides(search = '') {
  const params = new URLSearchParams(
    String(search).startsWith('?') ? String(search).slice(1) : String(search))
  const collect = (name) => params.getAll(name)
    .flatMap((v) => v.split(',')).map((v) => v.trim()).filter(Boolean)
  const out = { bootstrapPeers: undefined, relayPeers: undefined, kuboPeers: undefined }
  const errors = []
  for (const [param, key] of [['bootstrap', 'bootstrapPeers'],
    ['relay', 'relayPeers'], ['kubo', 'kuboPeers']]) {
    const values = collect(param)
    if (!values.length) continue
    const valid = values.filter(isBrowserDialable)
    for (const v of values) {
      if (!isBrowserDialable(v)) errors.push(`${param}: not browser-dialable: ${v}`)
    }
    if (valid.length) out[key] = valid
  }
  return { ...out, errors }
}

/** Exact command the Kubo operator runs to pin-replicate a Helia CID. */
export function kuboPinCommand(cid) {
  if (!/^[a-zA-Z0-9]+$/.test(String(cid))) throw new Error(`bad CID: ${cid}`)
  return `ipfs pin add ${cid} && ipfs pin ls --type=recursive | grep ${cid}`
}

/**
 * Run `fn()` but never wait longer than `ms` for it. helia.stop() can
 * hang indefinitely when relay discovery / a random walk is in flight;
 * a hung stop wedges Vue unmount and page teardown. Resolves to
 * { ok, timedOut, error } and never rejects.
 */
export async function withTimeout(fn, ms = 5000) {
  if (!(ms > 0)) throw new RangeError('timeout must be positive')
  let timer
  try {
    const result = await Promise.race([
      Promise.resolve().then(fn).then(
        () => ({ ok: true, timedOut: false, error: null }),
        (error) => ({ ok: false, timedOut: false, error: String(error) }),
      ),
      new Promise((resolve) => {
        timer = setTimeout(() => resolve({ ok: false, timedOut: true, error: null }), ms)
      }),
    ])
    return result
  } finally {
    clearTimeout(timer)
  }
}

/** stopWithTimeout is withTimeout named for the stop() call site. */
export const stopWithTimeout = withTimeout
