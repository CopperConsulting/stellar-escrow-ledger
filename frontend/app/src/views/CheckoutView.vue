<script setup>
import { ref, computed } from 'vue'
import { parseUnits, formatUnits, splitMilestones, validateCheckout } from '../lib/checkoutMath.js'
import { CONTRACTS } from '../lib/contracts.js'

// Planner only: validates roles and splits the price into milestones.
// Signing/submission lives in docs/app/checkout/ (other lane) — this view
// never signs, never moves funds, and says so.
const buyer = ref(''); const seller = ref(''); const arbitrator = ref('')
const contractId = ref(CONTRACTS[0].id); const price = ref('120')
const priceUnits = computed(() => { try { return parseUnits(price.value) } catch { return null } })
const parts = computed(() => (priceUnits.value ? splitMilestones(priceUnits.value) : []))
const labels = ['Shipped (30%)', 'Delivered (40%)', 'Inspected & accepted (remainder)']
const validation = computed(() => validateCheckout({
  buyer: buyer.value, seller: seller.value, arbitrator: arbitrator.value,
  contractId: contractId.value, priceUnits: priceUnits.value ?? 0n,
}))
const field = 'mt-1 block min-h-11 w-full rounded-xl border border-line bg-panel2 px-3 ' +
  'font-mono text-sm text-fog focus-visible:outline-3 focus-visible:outline-accent'
</script>

<template>
  <section aria-labelledby="co-h">
    <h2 id="co-h" class="text-2xl font-bold sm:text-3xl">Checkout planner</h2>
    <p class="mt-2 max-w-3xl text-muted">
      Plan a milestone escrow checkout: role addresses, contract, price split.
      This view does <strong class="text-fog">not</strong> sign or submit —
      onchain signing currently lives in <code class="text-accent2">docs/app/checkout/</code>
      (Vue-only surface, migration into this shell pending its lane).
    </p>

    <form class="mt-6 rounded-2xl border border-line bg-panel p-5" @submit.prevent>
      <div class="grid gap-4 sm:grid-cols-2">
        <label class="text-sm font-bold">Buyer (client) address
          <input v-model.trim="buyer" :class="field" placeholder="G…" autocomplete="off" spellcheck="false"></label>
        <label class="text-sm font-bold">Seller (freelancer) address
          <input v-model.trim="seller" :class="field" placeholder="G…" autocomplete="off" spellcheck="false"></label>
        <label class="text-sm font-bold">Arbitrator address
          <input v-model.trim="arbitrator" :class="field" placeholder="G…" autocomplete="off" spellcheck="false"></label>
        <label class="text-sm font-bold">Escrow contract
          <input v-model.trim="contractId" :class="field" autocomplete="off" spellcheck="false"></label>
        <label class="text-sm font-bold">Price (USDC/XLM, 7-decimal base units)
          <input v-model.trim="price" :class="field" inputmode="decimal" autocomplete="off"></label>
      </div>

      <div v-if="parts.length" class="mt-5 grid gap-3 sm:grid-cols-3">
        <div v-for="(p, i) in parts" :key="labels[i]" class="rounded-xl bg-ink/60 p-3">
          <p class="text-xs text-muted uppercase">{{ labels[i] }}</p>
          <p class="text-xl font-extrabold text-accent">{{ formatUnits(p) }}</p>
          <p class="font-mono text-xs text-muted">{{ p.toString() }} base units</p>
        </div>
      </div>

      <ul v-if="!validation.ok" class="mt-5 space-y-1 text-sm text-warn" role="status">
        <li v-for="e in validation.errors" :key="e">• {{ e }}</li>
      </ul>
      <p v-else class="mt-5 text-sm font-bold text-ok" role="status">
        Plan valid — ready to hand to the signing checkout. No transaction was built or sent here.
      </p>
    </form>
  </section>
</template>
