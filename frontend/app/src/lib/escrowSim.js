// Marketplace escrow simulation — pure state machine ported from the plain
// demo/marketplace/index.html inline script (rule 19 migration). Semantics
// mirror the Soroban contract flow proven on testnet: fund up front into
// milestone escrow, deliver evidence per stage, release per stage, dispute
// locks only the unreleased balance, arbitrator splits locked funds 70/30
// (dust to buyer), refund only before shipment. No network, no real money:
// balances are simulated in the browser, exactly as the original demo.
export const MILESTONES = [
  { label: 'Shipped', amount: 36 },
  { label: 'Delivered', amount: 48 },
  { label: 'Inspected & accepted', amount: 36 },
]
export const TOTAL = MILESTONES.reduce((s, m) => s + m.amount, 0) // 120

export function createSim() {
  return {
    buyer: TOTAL, escrow: 0, seller: 0,
    stage: 0,               // next milestone index to deliver/release
    delivered: false,       // current stage evidence submitted
    status: 'Cart',         // Cart|Funded|Disputed|Settled|Refunded|Released
    stages: MILESTONES.map(() => 'pending'), // pending|delivered|paid
    log: [],
  }
}

function guard(cond, msg) { if (!cond) throw new Error(msg) }
const clone = (s) => ({ ...s, stages: [...s.stages], log: [...s.log] })

export function fund(s) {
  guard(s.status === 'Cart', `cannot fund from ${s.status}`)
  const n = clone(s)
  n.buyer = 0; n.escrow = TOTAL; n.status = 'Funded'
  n.log.push(`Escrow created & funded with ${TOTAL} USDC — create_milestone_escrow(…,[36,48,36]·10⁷,…)`)
  return n
}

export function deliver(s) {
  guard(s.status === 'Funded', `cannot deliver from ${s.status}`)
  guard(!s.delivered, 'stage already delivered; release it first')
  guard(s.stage < MILESTONES.length, 'all stages already released')
  const n = clone(s)
  n.delivered = true
  n.stages[n.stage] = 'delivered'
  n.log.push(`${MILESTONES[n.stage].label} — deliver_milestone(id,${n.stage},sha256(evidence))`)
  return n
}

export function release(s) {
  guard(s.status === 'Funded', `cannot release from ${s.status}`)
  guard(s.delivered, 'cannot release before delivery evidence')
  const n = clone(s)
  const amt = MILESTONES[n.stage].amount
  n.seller += amt; n.escrow -= amt; n.delivered = false
  n.stages[n.stage] = 'paid'; n.stage += 1
  n.log.push(`Released ${amt} USDC to seller — approve_milestone(id,${n.stage - 1})`)
  if (n.escrow === 0) {
    n.status = 'Released'
    n.log.push('Order complete. Seller paid 120 USDC in stages; buyer never paid ahead of proof.')
  }
  return n
}

export function dispute(s) {
  guard(s.status === 'Funded', `cannot dispute from ${s.status}`)
  guard(s.escrow > 0, 'nothing locked to dispute')
  const n = clone(s)
  n.status = 'Disputed'
  n.log.push(`Buyer disputes — dispute(id,buyer) locks the unreleased ${n.escrow} USDC; stages already paid are untouched.`)
  return n
}

export function rule(s, sellerBps = 7000) {
  guard(s.status === 'Disputed', `cannot rule from ${s.status}`)
  guard(Number.isInteger(sellerBps) && sellerBps >= 0 && sellerBps <= 10000,
    'sellerBps must be an integer 0..10000')
  const n = clone(s)
  const toSeller = +(n.escrow * sellerBps / 10000).toFixed(7)
  const toBuyer = +(n.escrow - toSeller).toFixed(7) // dust to buyer
  n.seller += toSeller; n.buyer += toBuyer; n.escrow = 0; n.status = 'Settled'
  n.log.push(`Arbitrator rules ${sellerBps / 100}/${100 - sellerBps / 100} — rule(id,arbitrator,${sellerBps}): seller +${toSeller}, buyer refunded ${toBuyer} USDC.`)
  return n
}

export function refund(s) {
  guard(s.status === 'Funded', `cannot refund from ${s.status}`)
  guard(s.stage === 0 && !s.delivered, 'refund only before shipment')
  const n = clone(s)
  n.buyer += n.escrow; n.escrow = 0; n.status = 'Refunded'
  n.log.push('Refund deadline passed with no shipment — refund(id) returns 120 USDC to buyer.')
  return n
}

// Which actions the UI may offer — mirrors the original demo's button
// enable/disable matrix so doomed clicks are never offered.
export function availableActions(s) {
  return {
    fund: s.status === 'Cart',
    deliver: s.status === 'Funded' && !s.delivered && s.stage < MILESTONES.length,
    release: s.status === 'Funded' && s.delivered,
    dispute: s.status === 'Funded' && s.escrow > 0 && s.stage < MILESTONES.length,
    rule: s.status === 'Disputed',
    refund: s.status === 'Funded' && s.stage === 0 && !s.delivered,
    reset: true,
  }
}
