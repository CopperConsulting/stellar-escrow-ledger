import { test } from 'node:test'
import assert from 'node:assert/strict'
import * as shell from '../src/lib/heliaLinks.js'
// Source of truth: the frontend/helia package (pure top-level logic,
// Helia/libp2p are dynamic imports inside functions, so importing is safe).
import * as helia from '../../helia/src/helia-escrow.js'

test('shell helia helpers match frontend/helia exactly (no silent drift)', () => {
  assert.deepEqual(shell.EVENT_KINDS, helia.EVENT_KINDS)
  for (const kind of [...shell.EVENT_KINDS, 'events']) {
    assert.equal(shell.escrowTopic(6, kind), helia.escrowTopic(6, kind))
  }
  assert.throws(() => shell.escrowTopic(6, 'bogus'), /unknown topic kind/)
  assert.deepEqual(shell.gatewayUrls('bafytest'), helia.gatewayUrls('bafytest'))
  const env = { escrow_id: 6, kind: 'delivery', seq: 2, sig: 'x',
    topic: helia.escrowTopic(6, 'delivery') }
  assert.deepEqual(shell.validateEvent(env, 1), helia.validateEvent(env, 1))
  assert.deepEqual(shell.validateEvent({ ...env, seq: 1 }, 1),
    { ok: false, error: 'ReplayOrStaleSeq' })
  assert.deepEqual(shell.validateEvent(null), { ok: false, error: 'BadKind' })
})
