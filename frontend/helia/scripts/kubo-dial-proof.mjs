// Node-side libp2p dial proof for peers a browser would dial.
// Usage: node scripts/kubo-dial-proof.mjs <multiaddr> [more...]
// Addresses come from argv (never hardcoded: Kubo certhashes rotate
// and fleet host details stay out of the repo). Dials each peer over
// websockets, prints identify protocols (bitswap / hop relay / kad),
// then stops with a bound. Exit 1 if no peer connected.
import { createLibp2p } from 'libp2p'
import { webSockets } from '@libp2p/websockets'
import { noise } from '@chainsafe/libp2p-noise'
import { yamux } from '@chainsafe/libp2p-yamux'
import { identify } from '@libp2p/identify'
import { multiaddr } from '@multiformats/multiaddr'
import { stopWithTimeout } from '../src/peers.js'

const addrs = process.argv.slice(2)
if (!addrs.length) { console.error('usage: kubo-dial-proof.mjs <multiaddr>...'); process.exit(2) }
const node = await createLibp2p({
  transports: [webSockets()],
  connectionEncrypters: [noise()],
  streamMuxers: [yamux()],
  services: { identify: identify() },
})
console.log('local peer', node.peerId.toString())
let connected = 0
for (const addr of addrs) {
  const started = Date.now()
  try {
    const conn = await node.dial(multiaddr(addr))
    connected++
    await new Promise((r) => setTimeout(r, 2500)) // let identify land
    const peer = await node.peerStore.get(conn.remotePeer)
    console.log(JSON.stringify({
      addr, ok: true, ms: Date.now() - started,
      remotePeer: conn.remotePeer.toString(),
      protocols: peer.protocols,
    }))
  } catch (e) {
    console.log(JSON.stringify({ addr, ok: false, ms: Date.now() - started, error: String(e) }))
  }
}
console.log('peers', node.getPeers().map(String))
console.log('stop', JSON.stringify(await stopWithTimeout(() => node.stop(), 5000)))
process.exit(connected ? 0 : 1)
