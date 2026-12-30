<script setup>
import { ref, computed } from 'vue'
import { EVENT_KINDS, escrowTopic, gatewayUrls } from '../lib/heliaLinks.js'

// Honest status: the full Helia/libp2p browser node lives in
// frontend/helia (Vue composable useHelia, no UI surface yet). This view
// exposes its pure topic/gateway logic; node status is gateway-only until
// that package is wired in as a dependency of this shell.
const escrowId = ref(0)
const kind = ref('delivery')
const cid = ref('')
const topic = computed(() => { try { return escrowTopic(escrowId.value, kind.value) } catch (e) { return String(e) } })
const urls = computed(() => (cid.value.trim() ? gatewayUrls(cid.value.trim()) : null))
const field = 'mt-1 block min-h-11 w-full rounded-xl border border-line bg-panel2 px-3 ' +
  'text-sm text-fog focus-visible:outline-3 focus-visible:outline-accent'
</script>

<template>
  <section aria-labelledby="helia-h">
    <h2 id="helia-h" class="text-2xl font-bold sm:text-3xl">Helia / IPFS</h2>
    <p class="mt-2 max-w-3xl text-muted">
      Delivery-evidence receipts and gossipsub events over Helia + js-libp2p
      (<code class="text-accent2">frontend/helia</code>, Vue composable).
      Node status in this shell: <strong class="text-warn">gateway-only</strong> —
      the Helia bundle is not wired into this shell yet, so reads fall back to
      gateway URLs below. Nothing here claims a live peer connection.
    </p>

    <div class="mt-6 rounded-2xl border border-line bg-panel p-5">
      <h3 class="text-lg font-bold">Escrow event topic</h3>
      <div class="mt-3 grid gap-4 sm:grid-cols-2">
        <label class="text-sm font-bold">Escrow id
          <input v-model.number="escrowId" type="number" min="0" :class="field"></label>
        <label class="text-sm font-bold">Event kind
          <select v-model="kind" :class="field">
            <option v-for="k in EVENT_KINDS" :key="k" :value="k">{{ k }}</option>
          </select></label>
      </div>
      <p class="mt-3 font-mono text-sm break-all text-accent">{{ topic }}</p>
    </div>

    <div class="mt-4 rounded-2xl border border-line bg-panel p-5">
      <h3 class="text-lg font-bold">Receipt gateway URLs</h3>
      <label class="mt-3 block text-sm font-bold">Evidence CID
        <input v-model.trim="cid" :class="[field, 'font-mono']" placeholder="bafy…" autocomplete="off" spellcheck="false"></label>
      <ul v-if="urls" class="mt-3 space-y-1 font-mono text-xs break-all">
        <li><a class="text-accent2 hover:text-accent" :href="urls.path" target="_blank" rel="noopener">{{ urls.path }}</a></li>
        <li><a class="text-accent2 hover:text-accent" :href="urls.subdomain" target="_blank" rel="noopener">{{ urls.subdomain }}</a></li>
        <li><a class="text-accent2 hover:text-accent" :href="urls.trustlessCar" target="_blank" rel="noopener">{{ urls.trustlessCar }}</a></li>
        <li v-for="f in urls.fallbacks" :key="f">
          <a class="text-muted hover:text-accent" :href="f" target="_blank" rel="noopener">{{ f }}</a></li>
      </ul>
      <p v-else class="mt-3 text-sm text-muted">Paste a CID to derive path, subdomain, trustless-CAR and fallback gateway URLs.</p>
    </div>
  </section>
</template>
