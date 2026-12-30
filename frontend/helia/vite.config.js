// Vue + Tailwind Helia app into docs/app/helia/.
// Perf (Dec 29): manualChunks consolidates 98 tiny chunks -> ~4, so
// Start fetches few large immutable-cached files instead of a
// 98-request waterfall; modulepreload links warm them in parallel
// with page load. Idle preload in App.vue covers the rest.
import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import tailwindcss from '@tailwindcss/vite'

function preloadChunks() {
  return {
    name: 'preload-helia-chunks',
    transformIndexHtml(html, ctx) {
      if (!ctx.bundle) return html
      const links = Object.keys(ctx.bundle)
        .filter((f) => f.endsWith('.js') && /helia|libp2p/.test(f))
        .map((f) => `  <link rel="modulepreload" crossorigin href="./${f}">`)
        .join('\n')
      return html.replace('</head>', `${links}\n</head>`)
    },
  }
}

export default defineConfig({
  base: './',
  plugins: [vue(), tailwindcss(), preloadChunks()],
  build: {
    outDir: fileURLToPath(new URL('../../docs/app/helia', import.meta.url)),
    emptyOutDir: true,
    target: 'es2022',
    sourcemap: false,
    chunkSizeWarningLimit: 2500,
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (!id.includes('node_modules')) return undefined
          if (/[\\/]vue[\\/]|@vue/.test(id)) return 'vue'
          if (/helia|@ipld|blockstore|datastore|multiformats|@multiformats/.test(id)) return 'helia'
          return 'libp2p'
        },
      },
    },
  },
})
