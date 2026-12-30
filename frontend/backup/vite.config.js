import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import tailwindcss from '@tailwindcss/vite'

// Relative base: portable under any path/subdomain (rule 18 hosting target
// is a copperconsulting.xyz subdomain; deploy is owner-gated).
export default defineConfig({ base: './', plugins: [vue(), tailwindcss()] })
