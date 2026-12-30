import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  parseUnits, formatUnits, splitMilestones, isStellarAddress, validateCheckout,
} from '../src/lib/checkoutMath.js'

test('parseUnits/formatUnits round-trip at 7 decimals, BigInt exact', () => {
  assert.equal(parseUnits('120'), 1200000000n)
  assert.equal(parseUnits('0.0000001'), 1n)
  assert.equal(parseUnits('3.5'), 35000000n)
  for (const t of ['120', '0.0000001', '3.5', '999999.9999999']) {
    assert.equal(formatUnits(parseUnits(t)), t)
  }
})

test('parseUnits rejects junk, zero, and >7 decimals (negative control)', () => {
  for (const bad of ['', '0', '0.0', '-5', '1.00000001', 'abc', '1e3', '1,5']) {
    assert.throws(() => parseUnits(bad), /invalid amount|must be positive/, bad)
  }
})

test('splitMilestones 30/40/remainder always sums exactly to price', () => {
  assert.deepEqual(splitMilestones(parseUnits('120')),
    [parseUnits('36'), parseUnits('48'), parseUnits('36')])
  for (const p of [3n, 7n, 100n, 123456789n, parseUnits('0.0000010')]) {
    const parts = splitMilestones(p)
    assert.equal(parts.reduce((a, b) => a + b, 0n), p)
    assert.ok(parts.every((x) => x >= 0n))
  }
  assert.throws(() => splitMilestones(2n), /too small/)
})

const G = (c) => 'G' + c.repeat(55)
const C = 'C' + 'A'.repeat(55)
test('validateCheckout: distinct roles + contract + positive price', () => {
  assert.equal(isStellarAddress(G('A')), true)
  assert.equal(isStellarAddress('G' + 'A'.repeat(54)), false)
  assert.equal(isStellarAddress('S' + 'A'.repeat(55)), false) // secret key shape rejected
  const ok = validateCheckout({ buyer: G('A'), seller: G('B'), arbitrator: G('C'),
    contractId: C, priceUnits: parseUnits('120') })
  assert.deepEqual(ok, { ok: true, errors: [] })
  const dup = validateCheckout({ buyer: G('A'), seller: G('A'), arbitrator: G('C'),
    contractId: C, priceUnits: 1n })
  assert.equal(dup.ok, false); assert.match(dup.errors.join(), /distinct/)
  const bad = validateCheckout({ buyer: '', seller: 'x', arbitrator: G('C'),
    contractId: G('A'), priceUnits: 0n })
  assert.equal(bad.ok, false); assert.equal(bad.errors.length, 4)
})
