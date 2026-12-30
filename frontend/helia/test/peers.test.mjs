import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  DEFAULT_BOOTSTRAP_PEERS, BROWSER_LISTEN_ADDRS, isBrowserDialable,
  kuboPinCommand, parsePeerOverrides, peerIdFromMultiaddr,
  resolvePeerConfig, stopWithTimeout,
} from '../src/peers.js'

const WSS = '/dns4/kubo.example/tcp/4443/wss/p2p/12D3KooWTestPeer'

test('defaults: public bootstrap, relay candidates, circuit+webrtc listen', () => {
  const c = resolvePeerConfig()
  assert.equal(c.bootstrapPeers.length, 4)
  assert.deepEqual(c.bootstrapPeers, [...DEFAULT_BOOTSTRAP_PEERS])
  assert.deepEqual(c.relayPeers, [...DEFAULT_BOOTSTRAP_PEERS])
  assert.deepEqual(c.listenAddrs, ['/p2p-circuit', '/webrtc'])
  assert.deepEqual([...BROWSER_LISTEN_ADDRS], c.listenAddrs)
  assert.equal(c.bootstrapTagTTL, Infinity)
  assert.deepEqual(c.kuboPeers, [])
  for (const addr of c.bootstrapPeers) {
    assert.ok(addr.startsWith('/dnsaddr/bootstrap.libp2p.io/p2p/'), addr)
    assert.ok(isBrowserDialable(addr), addr)
  }
})

test('explicit empty arrays mean none, not defaults', () => {
  const c = resolvePeerConfig({ bootstrapPeers: [], relayPeers: [], kuboPeers: [] })
  assert.deepEqual(c.bootstrapPeers, [])
  assert.deepEqual(c.relayPeers, [])
  assert.deepEqual(c.listenAddrs, ['/p2p-circuit', '/webrtc'])
})

test('kubo peers join bootstrap, dedupe, expose peer ids', () => {
  const c = resolvePeerConfig({ kuboPeers: [WSS, WSS] })
  assert.deepEqual(c.kuboPeers, [WSS])
  assert.deepEqual(c.kuboPeerIds, ['12D3KooWTestPeer'])
  assert.equal(c.bootstrapPeers.filter((a) => a === WSS).length, 1)
  assert.equal(c.bootstrapPeers.length, 5)
  assert.equal(peerIdFromMultiaddr(WSS), '12D3KooWTestPeer')
  assert.equal(peerIdFromMultiaddr('/ip4/127.0.0.1/tcp/4001'), null)
})

test('browser-dialable gate rejects tcp/udp-only and peerless addrs', () => {
  assert.equal(isBrowserDialable('/ip4/203.0.113.7/tcp/4001/p2p/12D3KooWX'), false)
  assert.equal(isBrowserDialable('/ip4/203.0.113.7/udp/4001/quic-v1/p2p/12D3KooWX'), false)
  assert.equal(isBrowserDialable('/dns4/kubo.example/tcp/4443/wss'), false)
  assert.equal(isBrowserDialable('not-a-multiaddr'), false)
  assert.equal(isBrowserDialable(WSS), true)
  assert.equal(isBrowserDialable(
    '/ip4/203.0.113.7/udp/4001/quic-v1/webtransport/certhash/uEiTest/p2p/12D3KooWX'), true)
  assert.equal(isBrowserDialable(
    '/ip4/203.0.113.7/udp/4001/webrtc-direct/certhash/uEiTest/p2p/12D3KooWX'), true)
  assert.throws(() => resolvePeerConfig({ kuboPeers: ['/ip4/203.0.113.7/tcp/4001/p2p/12D3KooWX'] }),
    /not a browser-dialable/)
  assert.throws(() => resolvePeerConfig({ bootstrapPeers: 'x' }), TypeError)
})

test('parsePeerOverrides reads kubo/bootstrap/relay and reports bad entries', () => {
  const q = `?kubo=${encodeURIComponent(WSS)}&kubo=${encodeURIComponent('/ip4/203.0.113.7/tcp/4001/p2p/12D3KooWX')}`
  const o = parsePeerOverrides(q)
  assert.deepEqual(o.kuboPeers, [WSS])
  assert.equal(o.bootstrapPeers, undefined)
  assert.equal(o.errors.length, 1)
  assert.match(o.errors[0], /not browser-dialable/)
  assert.deepEqual(parsePeerOverrides(''), {
    bootstrapPeers: undefined, relayPeers: undefined, kuboPeers: undefined, errors: [],
  })
  // comma-separated form
  const o2 = parsePeerOverrides(`kubo=${encodeURIComponent(`${WSS},${WSS}`)}`)
  assert.deepEqual(resolvePeerConfig(o2).kuboPeers, [WSS])
})

test('kuboPinCommand is exact and rejects junk CIDs', () => {
  assert.equal(kuboPinCommand('bafkreitest'),
    'ipfs pin add bafkreitest && ipfs pin ls --type=recursive | grep bafkreitest')
  assert.throws(() => kuboPinCommand('x; rm -rf /'), /bad CID/)
})

test('stopWithTimeout resolves fast stops, bounds hangs, captures errors', async () => {
  assert.deepEqual(await stopWithTimeout(async () => {}, 1000),
    { ok: true, timedOut: false, error: null })
  const started = Date.now()
  const hung = await stopWithTimeout(() => new Promise(() => {}), 50)
  assert.equal(hung.timedOut, true)
  assert.equal(hung.ok, false)
  assert.ok(Date.now() - started < 1000, 'hang must be bounded')
  const failed = await stopWithTimeout(async () => { throw new Error('boom') }, 1000)
  assert.equal(failed.ok, false)
  assert.equal(failed.timedOut, false)
  assert.match(failed.error, /boom/)
  await assert.rejects(() => stopWithTimeout(async () => {}, 0), RangeError)
})
