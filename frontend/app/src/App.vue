<script setup>
import { ref, computed, onMounted, onUnmounted } from 'vue'
import EscrowView from './views/EscrowView.vue'
import MarketplaceView from './views/MarketplaceView.vue'
import CheckoutView from './views/CheckoutView.vue'
import HeliaView from './views/HeliaView.vue'

const VIEWS = [
  { id: 'escrow', label: 'Escrow', component: EscrowView },
  { id: 'marketplace', label: 'Marketplace', component: MarketplaceView },
  { id: 'checkout', label: 'Checkout', component: CheckoutView },
  { id: 'helia', label: 'Helia / IPFS', component: HeliaView },
]
const route = ref('escrow')
function syncFromHash() {
  const id = location.hash.replace(/^#\/?/, '')
  if (VIEWS.some((v) => v.id === id)) route.value = id
}
onMounted(() => { syncFromHash(); addEventListener('hashchange', syncFromHash) })
onUnmounted(() => removeEventListener('hashchange', syncFromHash))
const current = computed(() => VIEWS.find((v) => v.id === route.value).component)
</script>

<template>
  <div class="mx-auto w-full max-w-4xl px-4 pb-16 sm:px-6">
    <header class="pt-10 pb-6 sm:pt-14">
      <p class="text-xs font-bold tracking-[0.16em] text-accent uppercase">
        Stellar Hacks: Full Orbit · Soroban · Testnet
      </p>
      <h1 class="mt-2 text-4xl leading-none font-extrabold tracking-tight sm:text-6xl">
        Stellar Escrow <span class="text-accent">Ledger</span>
      </h1>
      <p class="mt-3 max-w-2xl text-base text-muted sm:text-lg">
        Buyer-seller delivery escrow: milestone funding, evidence-gated release,
        dispute lock with arbitrator split. Vue + Tailwind app shell.
      </p>
      <nav aria-label="Views" class="mt-6 flex flex-wrap gap-2">
        <a v-for="v in VIEWS" :key="v.id" :href="`#/${v.id}`"
           :aria-current="route === v.id ? 'page' : undefined"
           class="inline-flex min-h-11 items-center rounded-full border px-4 text-sm font-bold transition-colors focus-visible:outline-3 focus-visible:outline-accent"
           :class="route === v.id
             ? 'border-accent bg-accent text-ink'
             : 'border-line bg-panel2/80 text-fog hover:border-accent hover:text-accent'">
          {{ v.label }}
        </a>
      </nav>
    </header>
    <main>
      <component :is="current" />
    </main>
    <footer class="mt-12 border-t border-line pt-5 text-sm text-muted">
      Testnet only. Read-only / simulated surfaces in this shell — no wallet,
      no signing, no funds move here.
    </footer>
  </div>
</template>
