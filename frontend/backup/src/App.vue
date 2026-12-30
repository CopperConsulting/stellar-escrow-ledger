<script setup>
import BackupView from './views/BackupView.vue'
</script>

<template>
  <div class="mx-auto w-full max-w-3xl px-4 pb-16 sm:px-6">
    <header class="pt-10 pb-6 sm:pt-14">
      <p class="text-xs font-bold tracking-[0.16em] text-accent uppercase">
        Stellar Escrow Ledger · IPFS · Testnet
      </p>
      <h1 class="mt-2 text-4xl leading-none font-extrabold tracking-tight sm:text-6xl">
        IPFS <span class="text-accent">Backup</span>
      </h1>
      <p class="mt-3 max-w-2xl text-base text-muted sm:text-lg">
        Your evidence survives a dead node: CAR archives, pin manifests, and
        encrypted IPNS keys you can restore anywhere.
      </p>
    </header>
    <main>
      <BackupView />
    </main>
    <footer class="mt-12 border-t border-line pt-5 text-sm text-muted">
      Testnet only. Backups are verified locally before anything is uploaded;
      encrypted key backups never contain a plaintext secret.
    </footer>
  </div>
</template>
