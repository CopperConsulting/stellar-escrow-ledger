import { test } from 'node:test'
import assert from 'node:assert/strict'
import { escrowTopic, gatewayUrls, validateEvent, receiptObject, EVENT_KINDS }
  from '../src/helia-escrow.js'

test('topics per escrow and kind', () => {
  assert.equal(escrowTopic(7, 'delivery'), 'copper-escrow/7/delivery')
  assert.equal(escrowTopic(7), 'copper-escrow/7/events')
  assert.throws(() => escrowTopic(7, 'spam'))
})

test('gateway urls subdomain + trustless CAR', () => {
  const u = gatewayUrls('bafkreixxx')
  assert.equal(u.subdomain, 'https://bafkreixxx.ipfs.escrow.copperconsulting.xyz/')
  assert.ok(u.trustlessCar.endsWith('?format=car'))
  assert.equal(u.fallbacks.length, 2)
})

test('event validation accepts signed, rejects replay/unsigned/bad topic', () => {
  const env = { escrow_id: 7, kind: 'dispute', topic: 'copper-escrow/7/dispute', seq: 3, sig: 'abc' }
  assert.equal(validateEvent(env, 2).ok, true)
  assert.equal(validateEvent(env, 3).error, 'ReplayOrStaleSeq')
  assert.equal(validateEvent({ ...env, sig: '' }, 0).error, 'Unsigned')
  assert.equal(validateEvent({ ...env, topic: 'copper-escrow/8/dispute' }, 0).error, 'TopicMismatch')
  assert.equal(validateEvent(null).ok, false)
})

test('receipt object links evidence and prev', () => {
  const r = receiptObject({ escrowId: 7, milestone: 0, evidenceCid: 'bafkreiA',
    txHash: 'ab'.repeat(32), state: 'Delivered', prevCid: 'bafyreiB', ts: 1 })
  assert.deepEqual(r.evidence, { '/': 'bafkreiA' })
  assert.deepEqual(r.prev, { '/': 'bafyreiB' })
  assert.equal(r.escrow_id, 7)
})

test('event kinds match python module', () => {
  assert.deepEqual(EVENT_KINDS,
    ['delivery', 'dispute', 'approve', 'refund', 'milestone', 'challenge'])
})
