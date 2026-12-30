import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  TOTAL, createSim, fund, deliver, release, dispute, rule, refund, availableActions,
} from '../src/lib/escrowSim.js'

test('happy path: fund -> deliver/release x3 pays seller 120 in stages', () => {
  let s = fund(createSim())
  assert.equal(s.buyer, 0); assert.equal(s.escrow, TOTAL); assert.equal(s.status, 'Funded')
  const seen = []
  for (let i = 0; i < 3; i++) { s = release(deliver(s)); seen.push(s.seller) }
  assert.deepEqual(seen, [36, 84, 120])
  assert.equal(s.escrow, 0); assert.equal(s.status, 'Released')
  assert.deepEqual(s.stages, ['paid', 'paid', 'paid'])
})

test('guards: no release before delivery, no double fund/deliver', () => {
  assert.throws(() => release(createSim()), /cannot release/)
  const s = fund(createSim())
  assert.throws(() => fund(s), /cannot fund/)
  assert.throws(() => release(s), /before delivery/)
  assert.throws(() => deliver(deliver(s)), /already delivered/)
})

test('dispute locks only unreleased balance; 70/30 rule, dust to buyer', () => {
  let s = release(deliver(fund(createSim()))) // 36 paid, 84 locked
  s = dispute(s)
  assert.equal(s.status, 'Disputed'); assert.equal(s.seller, 36)
  assert.throws(() => release(s), /cannot release/)
  s = rule(s)
  assert.equal(s.seller, 36 + 58.8); assert.equal(s.buyer, 25.2)
  assert.equal(s.escrow, 0); assert.equal(s.status, 'Settled')
  assert.equal(s.buyer + s.seller + s.escrow, TOTAL)
})

test('rule rejects out-of-range bps; refund only pre-shipment', () => {
  const d = dispute(fund(createSim()))
  assert.throws(() => rule(d, 10001), /sellerBps/)
  assert.throws(() => rule(d, -1), /sellerBps/)
  const r = refund(fund(createSim()))
  assert.equal(r.buyer, TOTAL); assert.equal(r.status, 'Refunded')
  assert.throws(() => refund(deliver(fund(createSim()))), /refund only/)
  assert.throws(() => refund(createSim()), /cannot refund/)
})

test('availableActions mirrors the original demo button matrix', () => {
  assert.deepEqual(availableActions(createSim()),
    { fund: true, deliver: false, release: false, dispute: false, rule: false, refund: false, reset: true })
  const funded = fund(createSim())
  assert.deepEqual(availableActions(funded),
    { fund: false, deliver: true, release: false, dispute: true, rule: false, refund: true, reset: true })
  const delivered = deliver(funded)
  assert.equal(availableActions(delivered).release, true)
  assert.equal(availableActions(delivered).refund, false)
  assert.equal(availableActions(dispute(funded)).rule, true)
})

test('transitions are pure: input state is not mutated', () => {
  const s0 = createSim(); const s1 = fund(s0)
  assert.equal(s0.status, 'Cart'); assert.equal(s0.log.length, 0)
  assert.notEqual(s1, s0)
})
