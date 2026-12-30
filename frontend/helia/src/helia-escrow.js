// Helia + js-libp2p browser IPFS for Stellar Escrow Ledger.
// Full feature set, browser edition: UnixFS add/cat, DAG-CBOR receipts,
// CAR export, pinning (local IDB blockstore), IPNS publish/resolve,
// gossipsub delivery/dispute events, kad-DHT (client mode) provider
// records, identify, AutoNAT, circuit-relay v2 transport, WebRTC /
// WebTransport / WebSockets transports, Noise + yamux, Bitswap via Helia
// block exchange, subdomain-gateway fallback URLs.
// Pure logic (topics, envelopes, URLs) is dependency-free and unit-tested;
// Helia/libp2p are dynamic-imported so the Vue app degrades honestly to
// gateway reads when the bundle/peers are unavailable. Testnet only.
import { kuboPinCommand, resolvePeerConfig, stopWithTimeout, withTimeout } from './peers.js'

export { DEFAULT_BOOTSTRAP_PEERS, DEFAULT_RELAY_PEERS, BROWSER_LISTEN_ADDRS,
  isBrowserDialable, kuboPinCommand, parsePeerOverrides, peerIdFromMultiaddr,
  resolvePeerConfig, stopWithTimeout, withTimeout } from './peers.js'

export const EVENT_KINDS = ['delivery', 'dispute', 'approve', 'refund', 'milestone', 'challenge']

export function escrowTopic(escrowId, kind = 'events') {
  if (kind !== 'events' && !EVENT_KINDS.includes(kind)) throw new Error(`unknown topic kind ${kind}`)
  return `copper-escrow/${Number(escrowId)}/${kind}`
}

export function gatewayUrls(cid, host = 'escrow.copperconsulting.xyz') {
  return {
    path: `https://${host}/ipfs/${cid}`,
    subdomain: `https://${cid}.ipfs.${host}/`,
    trustlessCar: `https://${host}/ipfs/${cid}?format=car`,
    fallbacks: [`https://ipfs.io/ipfs/${cid}`, `https://dweb.link/ipfs/${cid}`],
  }
}

export function validateEvent(env, lastSeq = -1) {
  if (!env || !EVENT_KINDS.includes(env.kind)) return { ok: false, error: 'BadKind' }
  if (env.topic !== escrowTopic(env.escrow_id, env.kind)) return { ok: false, error: 'TopicMismatch' }
  if (!(env.seq > lastSeq)) return { ok: false, error: 'ReplayOrStaleSeq' }
  if (!env.sig) return { ok: false, error: 'Unsigned' }
  return { ok: true }
}

export function receiptObject({ escrowId, milestone, evidenceCid, txHash, state, prevCid = null, ts }) {
  // CID links are { '/': cid } in DAG-JSON; dag-cbor encoder converts via
  // multiformats CID objects at put time (see putReceipt).
  return {
    escrow_id: Number(escrowId), milestone: Number(milestone),
    evidence: { '/': evidenceCid }, tx_hash: txHash, state,
    prev: prevCid ? { '/': prevCid } : null,
    ts: ts ?? Math.floor(Date.now() / 1000),
  }
}

let _depsPromise = null
// Warm the dynamic-import chunks (idle/hover) so Start does not pay
// the 1.7MB fetch+parse on click. Cached; failure clears for retry.
export function preloadHeliaDeps() {
  _depsPromise ??= Promise.all([
    import('helia'), import('@helia/unixfs'), import('@helia/dag-cbor'),
    import('@helia/ipns'), import('libp2p'), import('@libp2p/websockets'),
    import('@libp2p/webtransport'), import('@libp2p/webrtc'),
    import('@libp2p/circuit-relay-v2'), import('@chainsafe/libp2p-noise'),
    import('@chainsafe/libp2p-yamux'), import('@chainsafe/libp2p-gossipsub'),
    import('@libp2p/kad-dht'), import('@libp2p/identify'),
    import('@libp2p/autonat'), import('@libp2p/bootstrap'), import('@libp2p/ping'),
    import('blockstore-idb'), import('datastore-idb'), import('multiformats/cid'),
    import('@multiformats/multiaddr'),
  ]).catch((e) => { _depsPromise = null; throw e })
  return _depsPromise
}

export async function createEscrowHelia({ bootstrapPeers, relayPeers, kuboPeers, stopTimeoutMs = 5000 } = {}) {
  const peerConfig = resolvePeerConfig({ bootstrapPeers, relayPeers, kuboPeers })
  const [{ createHelia }, { unixfs }, { dagCbor }, { ipns: createIPNS },
    { createLibp2p }, { webSockets }, { webTransport }, { webRTC, webRTCDirect },
    { circuitRelayTransport }, { noise }, { yamux }, { gossipsub },
    { kadDHT }, { identify }, { autoNAT }, { bootstrap }, { ping },
    { IDBBlockstore }, { IDBDatastore }, { CID }, { multiaddr }] = await preloadHeliaDeps()
  const blockstore = new IDBBlockstore('copper-escrow-blocks')
  const datastore = new IDBDatastore('copper-escrow-data')
  await Promise.all([blockstore.open(), datastore.open()])
  const libp2p = await createLibp2p({
    datastore,
    // /p2p-circuit = circuit-relay v2 discovery (reserve on hop peers
    // found via bootstrap/DHT); /webrtc = browser-to-browser. Without
    // /p2p-circuit no relay reservation is ever attempted.
    addresses: { listen: peerConfig.listenAddrs },
    transports: [webSockets(), webTransport(), webRTC(), webRTCDirect(),
      circuitRelayTransport()],
    connectionEncrypters: [noise()],
    streamMuxers: [yamux()],
    peerDiscovery: peerConfig.bootstrapPeers.length
      ? [bootstrap({ list: peerConfig.bootstrapPeers, tagTTL: peerConfig.bootstrapTagTTL })]
      : [],
    services: {
      identify: identify(),
      pubsub: gossipsub({ allowPublishToZeroTopicPeers: true }),
      dht: kadDHT({ clientMode: true }), // browser = DHT client, provider records via routing
      autonat: autoNAT(),
      ping: ping(), // kad-dht service dependency
    },
  })
  const helia = await createHelia({ libp2p, blockstore, datastore })
  // Dial relay candidates best-effort (not awaited): a hop-capable
  // connected peer triggers a circuit-relay reservation via the
  // /p2p-circuit listener. Failure only means no reservation from
  // that peer; DHT relay discovery keeps searching.
  const dialOne = (addr) => libp2p.dial(multiaddr(addr)).then(
    () => ({ addr, ok: true }),
    (error) => ({ addr, ok: false, error: String(error) }))
  const relayDials = peerConfig.relayPeers.map(dialOne)
  const kuboDials = peerConfig.kuboPeers.map(dialOne)
  let stopped = null
  const fs = unixfs(helia); const dag = dagCbor(helia); const ipns = createIPNS(helia)

  return {
    helia, libp2p, peerId: libp2p.peerId.toString(), peerConfig,
    // Resolves when every relay-candidate dial has settled (ok or not).
    relayDials: () => Promise.all(relayDials),
    kuboDials: () => Promise.all(kuboDials),
    dialPeers: async (addrs) => Promise.all(addrs.map(dialOne)),
    kuboConnected: () => peerConfig.kuboPeerIds.filter(
      (id) => libp2p.getPeers().map(String).includes(id)),
    // Helia -> Kubo propagation: add + local pin + DHT provide, and
    // (re)dial our Kubo peer(s) so Bitswap can serve the blocks to it
    // directly. Kubo only fetches when it wants the CID, so pin
    // replication completes when the Kubo operator runs pinCommand
    // (its RPC API is loopback-only and cannot be called from a page);
    // `provided` + a settled kubo dial + that pin is the proof chain.
    propagateToKubo: async (bytes) => {
      const cid = (await fs.addBytes(bytes)).toString()
      for await (const _ of helia.pins.add(CID.parse(cid))) { /* local pin */ }
      const dials = await Promise.all(peerConfig.kuboPeers.map(dialOne))
      // DHT provide with an empty routing table can hang for minutes;
      // bound it and report honestly instead of wedging the UI.
      const provide = await withTimeout(
        () => libp2p.services.dht.provide(CID.parse(cid)), 15000)
      const provided = provide.ok
      const provideError = provide.timedOut
        ? 'DHT provide timed out after 15s (no/insufficient peers)'
        : provide.error
      return { cid, dials, provided, provideError,
               kuboConnected: peerConfig.kuboPeerIds.filter(
                 (id) => libp2p.getPeers().map(String).includes(id)),
               pinCommand: kuboPinCommand(cid) }
    },
    multiaddrs: () => libp2p.getMultiaddrs().map(String),
    // UnixFS evidence (chunked by Helia, no 1 MiB single-block limit)
    addEvidence: async (bytes) => (await fs.addBytes(bytes)).toString(),
    catEvidence: async (cid) => {
      const chunks = []
      for await (const c of fs.cat(CID.parse(cid))) chunks.push(c)
      return new Blob(chunks)
    },
    // IPLD DAG-CBOR receipt chain
    putReceipt: async (receipt) => {
      const node = { ...receipt,
        evidence: CID.parse(receipt.evidence['/']),
        prev: receipt.prev ? CID.parse(receipt.prev['/']) : null }
      return (await dag.add(node)).toString()
    },
    getReceipt: async (cid) => dag.get(CID.parse(cid)),
    // Pinning (local IDB; replication = Kubo worker-1/2 via replicate_pin)
    pin: async (cid) => { for await (const _ of helia.pins.add(CID.parse(cid))) {} return true },
    pinned: async (cid) => helia.pins.isPinned(CID.parse(cid)),
    // CAR export of a root (trustless evidence bundle)
    exportCar: async (cid) => {
      const { CarWriter } = await import('@ipld/car/writer')
      const { writer, out } = await CarWriter.create([CID.parse(cid)])
      const chunks = []
      const drain = (async () => { for await (const c of out) chunks.push(c) })()
      for await (const block of helia.blockstore.getAll()) {
        await writer.put({ cid: block.cid, bytes: block.bytes })
      }
      await writer.close(); await drain
      return new Blob(chunks, { type: 'application/vnd.ipld.car' })
    },
    // IPNS mutable pointer (demo/evidence head) + resolve
    // @helia/ipns publish requires the name's private key; resolve
    // takes its public key (or multihash digest). No key is invented
    // or persisted here -- callers own key custody.
    publishIpns: async (cid, privateKey) => {
      if (!privateKey) throw new Error('publishIpns requires an IPNS private key')
      return ipns.publish(privateKey, CID.parse(cid))
    },
    resolveIpns: async (publicKey) => (await ipns.resolve(publicKey)).cid.toString(),
    // Gossipsub delivery/dispute events
    publishEvent: async (env) => libp2p.services.pubsub.publish(
      env.topic, new TextEncoder().encode(JSON.stringify(env))),
    subscribeEvents: (escrowId, kind, onEvent) => {
      const topic = escrowTopic(escrowId, kind)
      const handler = (evt) => {
        if (evt.detail.topic !== topic) return
        try { onEvent(JSON.parse(new TextDecoder().decode(evt.detail.data))) } catch { /* drop malformed */ }
      }
      libp2p.services.pubsub.addEventListener('message', handler)
      libp2p.services.pubsub.subscribe(topic)
      return () => { libp2p.services.pubsub.unsubscribe(topic)
                     libp2p.services.pubsub.removeEventListener('message', handler) }
    },
    // DHT provider records / peer routing (client mode)
    provide: async (cid) => libp2p.services.dht.provide(CID.parse(cid)),
    findProviders: async (cid) => {
      const out = []
      for await (const p of libp2p.services.dht.findProviders(CID.parse(cid))) out.push(p)
      return out
    },
    peers: () => libp2p.getPeers().map(String),
    // Bounded + idempotent: helia.stop() can hang with relay discovery
    // in flight, which wedged Vue unmount. On timeout, try stopping
    // libp2p directly (also bounded) and report timedOut honestly
    // instead of hanging forever. Never rejects.
    stop: () => {
      stopped ??= (async () => {
        const first = await stopWithTimeout(() => helia.stop(), stopTimeoutMs)
        if (first.ok) return first
        const second = await stopWithTimeout(() => libp2p.stop(),
          Math.min(stopTimeoutMs, 2000))
        return { ...first, libp2pStop: second }
      })()
      return stopped
    },
  }
}
