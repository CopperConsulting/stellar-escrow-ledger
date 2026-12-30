<script setup>
import { CONTRACTS, PROVEN_TXS, EXPLORER } from '../lib/contracts.js'
</script>

<template>
  <section aria-labelledby="escrow-h">
    <h2 id="escrow-h" class="text-2xl font-bold sm:text-3xl">Escrow contracts — recorded proof</h2>
    <p class="mt-2 max-w-3xl text-muted">
      Same contracts and proven transactions as the live explorer in
      <code class="text-accent2">docs/app/</code> (Vue-only surface, migration
      pending). Values here are recorded proof, labeled as such; live
      contract-storage reads still happen there. Testnet only.
    </p>

    <div class="mt-6 grid gap-4 sm:grid-cols-2">
      <article v-for="c in CONTRACTS" :key="c.id"
               class="rounded-2xl border border-line bg-gradient-to-b from-panel2 to-panel p-5">
        <h3 class="text-lg font-bold">{{ c.label }}</h3>
        <p class="mt-1 text-sm text-muted">{{ c.note }}</p>
        <a :href="`${EXPLORER}/contract/${c.id}`" target="_blank" rel="noopener"
           class="mt-3 block font-mono text-xs break-all text-accent2 hover:text-accent">
          {{ c.id }}
        </a>
      </article>
    </div>

    <h3 class="mt-10 text-xl font-bold">Proven transactions</h3>
    <div class="mt-3 overflow-x-auto rounded-2xl border border-line bg-panel">
      <table class="w-full text-left text-sm">
        <thead>
          <tr class="border-b border-line text-xs tracking-wider text-muted uppercase">
            <th class="px-4 py-3">Step</th><th class="px-4 py-3">Transaction</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="tx in PROVEN_TXS" :key="tx.hash" class="border-b border-line/60 last:border-0">
            <td class="px-4 py-3 font-semibold whitespace-nowrap">{{ tx.label }}</td>
            <td class="px-4 py-3">
              <a :href="`${EXPLORER}/tx/${tx.hash}`" target="_blank" rel="noopener"
                 class="font-mono text-xs break-all text-accent2 hover:text-accent">{{ tx.hash }}</a>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>
