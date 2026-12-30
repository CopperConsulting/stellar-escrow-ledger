import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import tailwindcss from '@tailwindcss/vite'

// Relative base so the built shell can be hosted under any path/subdomain
// (rule 18 hosting target is a copperconsulting.xyz subdomain; deploy is
// owner-gated, this config only makes the artifact portable).
export default defineConfig({
  base: './',
  plugins: [vue(), tailwindcss()],
})
