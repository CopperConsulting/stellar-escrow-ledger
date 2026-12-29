# Vendored frontend dependency

- `vue.global.prod.js` — Vue 3.5.22 production global build (MIT, see
  `LICENSE.vue`), from the npm `vue@3.5.22` tarball
  (`package/dist/vue.global.prod.js`), vendored 2026-12-29.
- sha256: `dae9c178e86e09240e58721cdb46a81ac96ae1dc6a870d1b1bb9ffaee3c6d3fe`
- Why vendored: pinned, no CDN, no build step; the judge page stays
  framework-free static HTML and this app is a separate coherent Vue app.
- Update: `npm pack vue@<version>`, replace the file + license, update
  the version and sha256 here, rerun `node --test tests/frontend/`.
