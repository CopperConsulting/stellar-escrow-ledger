// Vue + Tailwind entry for the Helia browser node (docs/app/helia/).
import { createApp } from 'vue'
import App from './App.vue'
import './style.css'
import { createEscrowHelia, gatewayUrls, parsePeerOverrides, resolvePeerConfig }
  from './helia-escrow.js'
import { useHelia } from './useHelia.js'

// Programmatic handle for embedding pages and load smoke checks.
// Starting a node is explicit (button or CopperHelia.createEscrowHelia),
// never automatic on page load.
if (typeof window !== 'undefined') {
  window.CopperHelia = { createEscrowHelia, gatewayUrls, parsePeerOverrides,
    resolvePeerConfig, useHelia, version: '0.1.0' }
}

createApp(App).mount('#app')
