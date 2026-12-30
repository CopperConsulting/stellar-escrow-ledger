// Checkout planner math — pure, dependency-free. This view plans a
// milestone checkout (amounts, role validation); it does NOT sign or submit
// transactions. Signing lives in docs/app/checkout/ (other lane, Vue-only
// today) until that surface migrates into this shell. Amounts are Stellar
// base units (7 decimals) as BigInt so no float ever touches money.
export const DECIMALS = 7
const UNIT = 10n ** BigInt(DECIMALS)

export function parseUnits(text) {
  const t = String(text ?? '').trim()
  if (!/^\d+(\.\d{1,7})?$/.test(t)) throw new Error(`invalid amount: ${text}`)
  const [whole, frac = ''] = t.split('.')
  const units = BigInt(whole) * UNIT + BigInt(frac.padEnd(DECIMALS, '0') || '0')
  if (units <= 0n) throw new Error('amount must be positive')
  return units
}

export function formatUnits(units) {
  const u = BigInt(units)
  const whole = u / UNIT
  const frac = (u % UNIT).toString().padStart(DECIMALS, '0').replace(/0+$/, '')
  return frac ? `${whole}.${frac}` : `${whole}`
}

// 30 / 40 / remainder split (shipped / delivered / inspected), matching the
// marketplace demo proportions. Remainder lands in the last milestone so
// the parts always sum exactly to the price — no dust created or lost.
export function splitMilestones(priceUnits) {
  const p = BigInt(priceUnits)
  if (p < 3n) throw new Error('price too small to split into 3 milestones')
  const a = p * 30n / 100n
  const b = p * 40n / 100n
  return [a, b, p - a - b]
}

const ADDRESS = /^[GC][A-Z2-7]{55}$/
export const isStellarAddress = (a) => ADDRESS.test(String(a ?? '').trim())

export function validateCheckout({ buyer, seller, arbitrator, contractId, priceUnits }) {
  const errors = []
  for (const [name, addr] of [['buyer', buyer], ['seller', seller], ['arbitrator', arbitrator]]) {
    if (!isStellarAddress(addr)) errors.push(`${name} must be a 56-char G…/C… Stellar address`)
  }
  const roles = [buyer, seller, arbitrator].map((a) => String(a ?? '').trim())
  if (roles.every(isStellarAddress) && new Set(roles).size !== 3) {
    errors.push('buyer, seller and arbitrator must be three distinct addresses')
  }
  if (!/^C[A-Z2-7]{55}$/.test(String(contractId ?? '').trim())) {
    errors.push('contractId must be a 56-char C… contract address')
  }
  try {
    if (BigInt(priceUnits ?? 0n) <= 0n) errors.push('price must be positive')
  } catch { errors.push('price must be positive') }
  return { ok: errors.length === 0, errors }
}
