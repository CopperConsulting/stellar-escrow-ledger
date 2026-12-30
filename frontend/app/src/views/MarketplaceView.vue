<script setup>
import { ref, computed } from 'vue'
import {
  MILESTONES, createSim, fund, deliver, release, dispute, rule, refund,
  availableActions,
} from '../lib/escrowSim.js'

// Vue + Tailwind migration of the plain demo/marketplace/index.html demo.
// Same honest scope: simulated balances, generic demo personas, no network.
const sim = ref(createSim())
const can = computed(() => availableActions(sim.value))
const act = (fn) => { sim.value = fn(sim.value) }
const reset = () => { sim.value = createSim() }

const stageClass = (state) => ({
  paid: 'border-ok bg-ok/20 text-ok',
  delivered: 'border-warn bg-warn/20 text-warn',
  pending: 'border-line bg-panel2 text-muted',
}[state])
const btn = 'inline-flex min-h-11 items-center rounded-xl border px-4 text-sm font-bold ' +
  'transition-colors focus-visible:outline-3 focus-visible:outline-accent ' +
  'disabled:cursor-not-allowed disabled:opacity-40'
</script>

<template>
  <section aria-labelledby="mkt-h">
    <h2 id="mkt-h" class="text-2xl font-bold sm:text-3xl">Marketplace checkout — simulated</h2>
    <div class="mt-4 rounded-2xl border border-warn/60 bg-warn/10 p-4 text-sm">
      <strong class="text-warn">Local demo — honest scope.</strong>
      No real merchant, buyer, seller, order, or money: balances are simulated
      in your browser, mirroring the Soroban contract. The same flow is proven
      on Stellar testnet (see Escrow view). Nothing here touches the network.
    </div>

    <div class="mt-4 rounded-2xl border border-line bg-gradient-to-b from-panel2 to-panel p-5">
      <h3 class="text-lg font-bold">Demo listing: refurbished laptop (illustrative) — 120 USDC</h3>
      <p class="mt-2 text-muted">Checkout splits payment into delivery milestones, funded up front into escrow:</p>
      <div class="mt-3 flex flex-wrap gap-2">
        <span v-for="(m, i) in MILESTONES" :key="m.label"
              class="inline-flex min-h-11 items-center rounded-full border px-4 text-sm font-bold"
              :class="stageClass(sim.stages[i])">
          {{ m.label }} · {{ m.amount }}
        </span>
      </div>
      <dl class="mt-5 grid grid-cols-2 gap-3 sm:grid-cols-4">
        <div class="rounded-xl bg-ink/60 p-3"><dt class="text-xs text-muted uppercase">Buyer</dt>
          <dd class="text-2xl font-extrabold">{{ sim.buyer }} <span class="text-sm text-muted">USDC</span></dd></div>
        <div class="rounded-xl bg-ink/60 p-3"><dt class="text-xs text-muted uppercase">Escrow (locked)</dt>
          <dd class="text-2xl font-extrabold text-accent">{{ sim.escrow }} <span class="text-sm text-muted">USDC</span></dd></div>
        <div class="rounded-xl bg-ink/60 p-3"><dt class="text-xs text-muted uppercase">Seller</dt>
          <dd class="text-2xl font-extrabold">{{ sim.seller }} <span class="text-sm text-muted">USDC</span></dd></div>
        <div class="rounded-xl bg-ink/60 p-3"><dt class="text-xs text-muted uppercase">Status</dt>
          <dd class="text-lg font-extrabold">{{ sim.status }}</dd></div>
      </dl>
    </div>

    <div class="mt-4 rounded-2xl border border-line bg-panel p-5">
      <h3 class="text-lg font-bold">Run the checkout</h3>
      <div class="mt-3 flex flex-wrap gap-2">
        <button :class="[btn, 'border-accent bg-accent text-ink']" :disabled="!can.fund" @click="act(fund)">
          1 · Buyer checks out — create + fund escrow</button>
        <button :class="[btn, 'border-line bg-panel2 text-fog']" :disabled="!can.deliver" @click="act(deliver)">
          Deliver next stage (evidence hash)</button>
        <button :class="[btn, 'border-line bg-panel2 text-fog']" :disabled="!can.release" @click="act(release)">
          Release delivered stage</button>
        <button :class="[btn, 'border-bad bg-bad/15 text-bad']" :disabled="!can.dispute" @click="act(dispute)">
          Buyer disputes instead</button>
        <button :class="[btn, 'border-accent2 bg-accent2/15 text-accent2']" :disabled="!can.rule" @click="act((s) => rule(s))">
          Arbitrator rules 70/30 of locked</button>
        <button :class="[btn, 'border-accent2 bg-accent2/15 text-accent2']" :disabled="!can.refund" @click="act(refund)">
          Seller never ships — refund after deadline</button>
        <button :class="[btn, 'border-line bg-transparent text-muted']" @click="reset">Reset</button>
      </div>
      <ol v-if="sim.log.length" class="mt-4 list-decimal space-y-1 pl-5 text-sm text-muted">
        <li v-for="(line, i) in sim.log" :key="i">{{ line }}</li>
      </ol>
    </div>
  </section>
</template>
