import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

// Rule 19 mechanical check for THIS shell: every view is a Vue SFC styled
// with Tailwind utilities — no <style> blocks, no inline style=, Tailwind
// imported once in style.css. Seeded-violation control: the assertions
// below fail on the plain demo/marketplace/index.html shape by design
// (it has <style> and no Vue), which is the surface this shell replaces.
const root = join(dirname(fileURLToPath(import.meta.url)), '..')
const vueFiles = [
  join(root, 'src/App.vue'),
  ...readdirSync(join(root, 'src/views')).map((f) => join(root, 'src/views', f)),
]

test('all four views exist and are Vue SFCs with Tailwind classes', () => {
  assert.equal(vueFiles.length, 5) // App + escrow/marketplace/checkout/helia
  for (const f of vueFiles) {
    const src = readFileSync(f, 'utf8')
    assert.match(src, /<template>/, f)
    assert.match(src, /class="[^"]*\b(flex|grid|rounded|border|text-|bg-)/, f)
    assert.doesNotMatch(src, /<style/, `${f}: plain CSS block violates rule 19`)
    assert.doesNotMatch(src, /\sstyle="/, `${f}: inline style violates rule 19`)
  }
})

test('tailwind wired via vite plugin + css import; shell mounts #app', () => {
  assert.match(readFileSync(join(root, 'src/style.css'), 'utf8'), /@import "tailwindcss"/)
  assert.match(readFileSync(join(root, 'vite.config.js'), 'utf8'), /@tailwindcss\/vite/)
  assert.match(readFileSync(join(root, 'index.html'), 'utf8'), /id="app"/)
  const pkg = JSON.parse(readFileSync(join(root, 'package.json'), 'utf8'))
  assert.ok(pkg.dependencies.vue && pkg.devDependencies.tailwindcss && pkg.devDependencies.vite)
})
