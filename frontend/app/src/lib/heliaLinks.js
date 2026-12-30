// Pure Helia/IPFS helpers for the shell's Helia view. These mirror the
// dependency-free logic in frontend/helia/src/helia-escrow.js (the Vue
// composable package); test/helia-parity.test.mjs imports BOTH modules and
// asserts identical outputs so the mirror cannot silently drift. The full
// Helia/libp2p node (dynamic imports, IDB blockstore) stays in
// frontend/helia — this shell does not bundle it and honestly reports
// gateway-only status until that package is wired in as a dependency.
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
