<script setup>
// Vue + Tailwind browser surface for the Helia escrow node.
// Honest state: 'gateway-only' until the Helia node actually starts;
// peer/multiaddr lists are read back from libp2p, never assumed.
import { computed, onMounted, ref } from 'vue'
import { useHelia } from './useHelia.js'
import { parsePeerOverrides } from './peers.js'
import { preloadHeliaDeps } from './helia-escrow.js'

// Runtime peer injection: ?kubo=/dns4/<host>/tcp/<port>/wss/p2p/<id>
// (our Kubo host is not baked into the bundle). Also ?bootstrap= ?relay=
const overrides = parsePeerOverrides(
  typeof location !== 'undefined' ? location.search : '')
const helia = useHelia(overrides)
const propagation = ref(null)
const propagating = ref(false)

async function propagate() {
  const node = helia.node()
  if (!node) return
  propagating.value = true
  try {
    const payload = new TextEncoder().encode(
      `stellar-escrow helia->kubo propagation probe ${new Date().toISOString()}`)
    propagation.value = await node.propagateToKubo(payload)
    helia.refresh()
  } catch (e) {
    propagation.value = { error: String(e) }
  } finally {
    propagating.value = false
  }
}
const { status, peerId, peerCount, peers, multiaddrs, relayDials, error, peerConfig } = helia
const busy = ref(false)

const statusClass = computed(() => ({
  'gateway-only': 'bg-amber-100 text-amber-900 ring-amber-300',
  starting: 'bg-sky-100 text-sky-900 ring-sky-300',
  helia: 'bg-emerald-100 text-emerald-900 ring-emerald-300',
  error: 'bg-red-100 text-red-900 ring-red-300',
  stopped: 'bg-zinc-200 text-zinc-800 ring-zinc-300',
}[status.value] ?? 'bg-zinc-100 text-zinc-800 ring-zinc-300'))

const relayedAddrs = computed(() =>
  multiaddrs.value.filter((a) => a.includes('/p2p-circuit')))

// ?autostart=1 starts the node on load (smoke checks / kiosk embeds);
// default is explicit start so a page view never joins the network.
onMounted(async () => {
  // Warm Helia chunks on idle so Start is near-instant; node itself
  // still only starts on explicit click/autostart.
  const warm = () => { preloadHeliaDeps().catch(() => {}) }
  if ('requestIdleCallback' in window) requestIdleCallback(warm, { timeout: 2000 })
  else setTimeout(warm, 500)
  const params = new URLSearchParams(location.search)
  if (params.get('autostart') === '1') {
    await toggle()
    if (params.get('autopropagate') === '1' && status.value === 'helia') {
      await propagate()
    }
  }
})

async function toggle() {
  busy.value = true
  try {
    if (status.value === 'helia') await helia.stop()
    else await helia.start()
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <main class="min-h-dvh bg-gradient-to-b from-amber-50 via-zinc-50 to-zinc-100 text-zinc-900">
    <div class="mx-auto flex w-full max-w-3xl flex-col gap-4 px-4 py-5 sm:px-6 sm:py-8">
      <header class="overflow-hidden rounded-3xl bg-gradient-to-br from-zinc-950 via-zinc-900 to-amber-950 p-5 text-white shadow-lg sm:p-7">
        <p class="text-xs font-bold uppercase tracking-[0.2em] text-amber-300">Stellar Escrow Ledger · IPFS</p>
        <div class="mt-2 flex flex-wrap items-end justify-between gap-3">
          <h1 class="text-3xl font-black tracking-tight">Helia browser node</h1>
          <span data-testid="helia-status" class="inline-flex min-h-9 items-center gap-2 rounded-full px-3 py-1 text-sm font-bold ring-1" :class="statusClass">
            <span class="size-2 rounded-full bg-current"></span>{{ status }}
          </span>
        </div>
        <p class="mt-2 max-w-xl text-sm leading-6 text-zinc-300">
          Evidence over IPFS, right in this tab. Testnet only — gateway
          reads stay the fallback until the node is live.
        </p>
        <div class="mt-5 grid grid-cols-3 gap-2 text-center">
          <div class="rounded-2xl bg-white/10 px-2 py-3 ring-1 ring-white/15">
            <p data-testid="helia-peer-count" class="text-2xl font-black">{{ peerCount }}</p>
            <p class="text-[11px] font-semibold uppercase tracking-wide text-zinc-300">Peers</p>
          </div>
          <div class="rounded-2xl bg-white/10 px-2 py-3 ring-1 ring-white/15">
            <p class="text-2xl font-black">{{ peerConfig.bootstrapPeers.length }}</p>
            <p class="text-[11px] font-semibold uppercase tracking-wide text-zinc-300">Bootstrap</p>
          </div>
          <div class="rounded-2xl bg-white/10 px-2 py-3 ring-1 ring-white/15">
            <p class="text-2xl font-black">{{ relayedAddrs.length }}</p>
            <p class="text-[11px] font-semibold uppercase tracking-wide text-zinc-300">Relayed</p>
          </div>
        </div>
      </header>

      <section class="rounded-3xl bg-white p-4 shadow-sm ring-1 ring-zinc-200 sm:p-5">
        <button type="button" data-testid="helia-toggle"
          class="min-h-14 w-full rounded-2xl bg-gradient-to-r from-amber-600 to-orange-600 px-5 py-3 text-base font-bold text-white shadow-md transition hover:from-amber-500 hover:to-orange-500 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-amber-600 disabled:cursor-wait disabled:opacity-60"
          :disabled="busy || status === 'starting'" @click="toggle" @pointerenter="preloadHeliaDeps().catch(()=>{})" @focus="preloadHeliaDeps().catch(()=>{})">
          {{ status === 'starting' ? 'Starting…' : status === 'helia' ? 'Stop Helia node' : 'Start Helia node' }}
        </button>
        <button v-if="status === 'helia'" type="button"
          class="mt-2 min-h-12 w-full rounded-2xl bg-white px-5 py-3 text-sm font-bold text-zinc-900 ring-1 ring-zinc-300 transition hover:bg-zinc-100"
          @click="helia.refresh()">Refresh peers</button>
        <p v-if="error" role="alert" class="mt-3 rounded-2xl bg-red-50 px-3 py-2 text-sm text-red-900 ring-1 ring-red-200">{{ error }}</p>
        <dl v-if="peerId" class="mt-4 grid gap-3 text-sm">
          <div>
            <dt class="font-bold text-zinc-500">Your peer ID</dt>
            <dd data-testid="helia-peer-id" class="break-all font-mono text-xs">{{ peerId }}</dd>
          </div>
          <details v-if="multiaddrs.length" class="rounded-2xl bg-zinc-50 p-3 ring-1 ring-zinc-200">
            <summary class="cursor-pointer font-bold">Listen addresses ({{ relayedAddrs.length }} relayed)</summary>
            <div class="mt-2 space-y-1">
              <code v-for="addr in multiaddrs" :key="addr" class="block break-all rounded-lg bg-white px-2 py-1 font-mono text-xs ring-1 ring-zinc-200">{{ addr }}</code>
            </div>
          </details>
          <details v-if="peers.length" class="rounded-2xl bg-zinc-50 p-3 ring-1 ring-zinc-200">
            <summary class="cursor-pointer font-bold">Connected peers ({{ peers.length }})</summary>
            <div class="mt-2 space-y-1">
              <code v-for="peer in peers" :key="peer" class="block break-all rounded-lg bg-white px-2 py-1 font-mono text-xs ring-1 ring-zinc-200">{{ peer }}</code>
            </div>
          </details>
        </dl>
      </section>

      <section class="rounded-3xl bg-white p-4 shadow-sm ring-1 ring-zinc-200 sm:p-5">
        <h2 class="text-lg font-black tracking-tight">How it connects</h2>
        <ol class="mt-3 space-y-3 text-sm leading-6 text-zinc-700">
          <li class="flex gap-3"><span class="flex size-7 shrink-0 items-center justify-center rounded-full bg-amber-100 font-black text-amber-900">1</span><span><strong class="text-zinc-900">Bootstrap</strong> — {{ peerConfig.bootstrapPeers.length }} public IPFS peers via dnsaddr (browser-dialable wss).</span></li>
          <li class="flex gap-3"><span class="flex size-7 shrink-0 items-center justify-center rounded-full bg-amber-100 font-black text-amber-900">2</span><span><strong class="text-zinc-900">Relay</strong> — listens on <code class="font-mono text-xs">/p2p-circuit</code> + <code class="font-mono text-xs">/webrtc</code>; a relayed address above proves a reservation.</span></li>
          <li class="flex gap-3"><span class="flex size-7 shrink-0 items-center justify-center rounded-full bg-amber-100 font-black text-amber-900">3</span><span><strong class="text-zinc-900">Kubo</strong> — {{ peerConfig.kuboPeers.length ? `${peerConfig.kuboPeers.length} Kubo peer(s) configured for pin replication.` : 'no Kubo peer configured yet (see below).' }}</span></li>
        </ol>
        <details class="mt-4 rounded-2xl bg-zinc-50 p-3 ring-1 ring-zinc-200">
          <summary class="cursor-pointer text-sm font-bold">Bootstrap &amp; relay peer addresses</summary>
          <div class="mt-2 space-y-1">
            <code v-for="addr in peerConfig.bootstrapPeers" :key="addr" class="block break-all rounded-lg bg-white px-2 py-1 font-mono text-xs ring-1 ring-zinc-200">{{ addr }}</code>
          </div>
          <p class="mt-2 text-xs leading-5 text-zinc-500">Relay candidates default to the bootstrap peers; dialling one does not guarantee a reservation — that needs the circuit-relay hop protocol.</p>
          <ul v-if="relayDials.length" class="mt-2 space-y-1 text-xs">
            <li v-for="d in relayDials" :key="d.addr" class="flex items-center justify-between gap-2">
              <code class="min-w-0 break-all font-mono">{{ d.addr }}</code>
              <span class="shrink-0 rounded-full px-2 py-1 font-bold ring-1" :class="d.ok ? 'bg-emerald-100 text-emerald-900 ring-emerald-300' : 'bg-red-100 text-red-900 ring-red-300'">{{ d.ok ? 'dialled' : 'failed' }}</span>
            </li>
          </ul>
        </details>
      </section>

      <section class="rounded-3xl bg-white p-4 shadow-sm ring-1 ring-zinc-200 sm:p-5">
        <h2 class="text-lg font-black tracking-tight">Kubo propagation</h2>
        <p v-if="overrides.errors.length" role="alert" class="mt-2 rounded-2xl bg-red-50 px-3 py-2 text-sm text-red-900 ring-1 ring-red-200">{{ overrides.errors.join('; ') }}</p>
        <p v-if="!peerConfig.kuboPeers.length" class="mt-1 text-sm leading-6 text-zinc-600">
          No Kubo peer configured. Open this page with
          <code class="break-all rounded bg-zinc-100 px-1 font-mono text-xs">?kubo=/dns4/&lt;host&gt;/tcp/&lt;port&gt;/wss/p2p/&lt;peer-id&gt;</code>
          — Kubo must listen on wss, WebTransport, or webrtc-direct for a browser to dial it.
        </p>
        <div v-else class="mt-3 space-y-1">
          <code v-for="addr in peerConfig.kuboPeers" :key="addr" class="block break-all rounded-lg bg-zinc-100 px-2 py-1 font-mono text-xs">{{ addr }}</code>
        </div>
        <button type="button" data-testid="helia-propagate"
          class="mt-4 min-h-12 w-full rounded-2xl bg-zinc-900 px-5 py-3 text-sm font-bold text-white transition hover:bg-zinc-700 disabled:cursor-wait disabled:opacity-50"
          :disabled="status !== 'helia' || propagating" @click="propagate">
          {{ propagating ? 'Propagating…' : 'Add probe block · provide to DHT · dial Kubo' }}
        </button>
        <div v-if="propagation" class="mt-4 grid gap-2 text-sm">
          <p v-if="propagation.error" role="alert" class="rounded-2xl bg-red-50 px-3 py-2 text-red-900 ring-1 ring-red-200">{{ propagation.error }}</p>
          <template v-else>
            <p>CID <code data-testid="helia-propagated-cid" class="break-all font-mono text-xs">{{ propagation.cid }}</code></p>
            <p>DHT provided: <strong>{{ propagation.provided ? 'yes' : 'no' }}</strong>
              <span v-if="propagation.provideError" class="text-red-800">({{ propagation.provideError }})</span></p>
            <p>Kubo connected: <strong>{{ propagation.kuboConnected.length ? propagation.kuboConnected.join(', ') : 'no' }}</strong></p>
            <p class="text-zinc-600">Pin replication completes on the Kubo host (RPC is loopback-only):</p>
            <code class="block break-all rounded-lg bg-zinc-100 px-2 py-1 font-mono text-xs">{{ propagation.pinCommand }}</code>
          </template>
        </div>
      </section>
    </div>
  </main>
</template>
