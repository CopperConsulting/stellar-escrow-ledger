// Vue 3 composable: Helia browser node for the escrow explorer.
// State is honest: status starts 'gateway-only' and only becomes 'helia'
// after createEscrowHelia() resolves; failures keep gateway fallback.
// No argument = public IPFS bootstrap + circuit-relay candidates
// (src/peers.js); pass { bootstrapPeers: [], relayPeers: [] } for none.
import { ref, onUnmounted } from 'vue'
import { createEscrowHelia, gatewayUrls, resolvePeerConfig, validateEvent }
  from './helia-escrow.js'

export function useHelia(options = {}) {
  // Back-compat: useHelia([...bootstrapPeers]) still works.
  const opts = Array.isArray(options) ? { bootstrapPeers: options } : options
  const peerConfig = resolvePeerConfig(opts)
  const status = ref('gateway-only') // gateway-only | starting | helia | error | stopped
  const peerId = ref(null)
  const peerCount = ref(0)
  const peers = ref([])
  const multiaddrs = ref([])
  const relayDials = ref([])
  const error = ref(null)
  const events = ref([])
  let node = null; let unsub = null; let lastSeq = -1

  function refresh() {
    if (!node) return
    peers.value = node.peers()
    peerCount.value = peers.value.length
    multiaddrs.value = node.multiaddrs()
  }

  async function start() {
    if (node) return { ok: true, peerId: peerId.value }
    status.value = 'starting'; error.value = null
    try {
      node = await createEscrowHelia(opts)
      peerId.value = node.peerId
      refresh()
      status.value = 'helia'
      // Relay-candidate dials settle in the background; refresh after
      // so peer count / relayed multiaddrs reflect reality.
      node.relayDials().then((dials) => { relayDials.value = dials; refresh() })
    } catch (e) {
      status.value = 'error'; error.value = String(e) // gateway fallback remains
      return { ok: false, error: String(e) }
    }
    return { ok: true, peerId: peerId.value }
  }

  async function stop() {
    unsub?.(); unsub = null
    const result = node ? await node.stop() : { ok: true, timedOut: false }
    node = null; peerId.value = null; peers.value = []; peerCount.value = 0
    multiaddrs.value = []; status.value = 'stopped'
    return result
  }

  function watchEscrow(escrowId, kind = 'delivery') {
    if (!node) return { ok: false, error: 'helia not started' }
    unsub = node.subscribeEvents(escrowId, kind, (env) => {
      const v = validateEvent(env, lastSeq)
      if (v.ok) { lastSeq = env.seq; events.value.push(env) }
    })
    return { ok: true }
  }

  // node.stop() is bounded (stopWithTimeout) so unmount cannot hang.
  onUnmounted(() => { void stop() })
  return { status, peerId, peerCount, peers, multiaddrs, relayDials, error,
           events, peerConfig, start, stop, refresh, watchEscrow,
           gatewayUrls, node: () => node }
}
