<script setup>
import { ref } from 'vue'
import * as bk from '../lib/backup.js'

// All crypto/CAR/pin logic lives in src/lib/backup.js (unit-tested, and
// byte-compatible with demo/backup.py). This view only wires files, downloads
// and the optional Kubo API. Secrets are never rendered; passphrase fields
// are cleared after each key operation.
const api = ref('http://127.0.0.1:5001')
const status = ref('')
const error = ref('')
const busy = ref(false)

const carFiles = ref([])
const carRoot = ref('')
const carImport = ref(null) // {roots, blocks:Map, bytes, manifest}
const dagExportCid = ref('')

const pinCids = ref('')
const pinManifest = ref(null)
const pinPlan = ref(null)
const prune = ref(false)

const keyName = ref('escrow-ipns')
const keyFormat = ref('ed25519-seed32')
const keySecretFile = ref(null)
const keyPass = ref('')
const keyPassConfirm = ref('')
const envelopeFile = ref(null)
const envelopeSummary = ref(null)
const restored = ref(null) // {name, secretFormat, secret} — never rendered
const confirmKuboKeyImport = ref(false)

function fail(e) { error.value = e?.message ?? String(e); status.value = '' }
function ok(message) { status.value = message; error.value = '' }
async function run(fn) {
  busy.value = true
  try { await fn() } catch (e) { fail(e) } finally { busy.value = false }
}
function download(name, bytes, type = 'application/octet-stream') {
  const url = URL.createObjectURL(new Blob([bytes], { type }))
  const a = document.createElement('a')
  a.href = url; a.download = name; a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
const downloadJson = (name, obj) =>
  download(name, new TextEncoder().encode(JSON.stringify(obj, null, 2)), 'application/json')
async function fileBytes(file) { return new Uint8Array(await file.arrayBuffer()) }
function clearPassphrases() { keyPass.value = ''; keyPassConfirm.value = '' }

// --------------------------------------------------------------------- CAR
async function exportCarFromFiles() {
  await run(async () => {
    if (!carFiles.value.length) throw new bk.BackupError('choose at least one file')
    const blocks = {}
    for (const file of carFiles.value) {
      const bytes = await fileBytes(file)
      blocks[await bk.cidv1Raw(bytes)] = bytes
    }
    const root = carRoot.value.trim() || Object.keys(blocks)[0]
    const car = await bk.exportCar(blocks, [root])
    download('escrow-backup.car', car)
    ok(`CAR exported: ${Object.keys(blocks).length} block(s), root ${root}`)
  })
}
async function importCarFile(event) {
  const file = event.target.files?.[0]
  if (!file) return
  await run(async () => {
    const bytes = await fileBytes(file)
    const imported = await bk.importCar(bytes) // throws on tamper
    carImport.value = { ...imported, bytes, manifest: await bk.carManifest(bytes) }
    ok(`CAR verified: ${imported.blocks.size} block(s), root ${imported.roots.join(', ')}`)
  })
}
async function kuboExportCar() {
  await run(async () => {
    const car = await bk.kuboDagExportCar(api.value, dagExportCid.value.trim())
    const imported = await bk.importCar(car) // verify before saving
    download('kubo-dag-export.car', car)
    ok(`Kubo CAR verified + saved: ${imported.blocks.size} block(s)`)
  })
}
async function kuboImportCar() {
  await run(async () => {
    if (!carImport.value) throw new bk.BackupError('import + verify a CAR first')
    await bk.kuboDagImportCar(api.value, carImport.value.bytes)
    ok('CAR imported to Kubo with roots pinned')
  })
}

// -------------------------------------------------------------------- pins
function pastedPins() {
  return pinCids.value.split(/[\s,]+/).filter(Boolean)
}
async function exportPinsFromPaste() {
  await run(async () => {
    pinManifest.value = await bk.exportPinManifest(pastedPins(),
      { createdAt: Math.floor(Date.now() / 1000) })
    downloadJson('pin-manifest.json', pinManifest.value)
    ok(`Pin manifest exported: ${pinManifest.value.pins.length} pin(s)`)
  })
}
async function exportPinsFromKubo() {
  await run(async () => {
    const listed = await bk.kuboPinLsAll(api.value)
    pinManifest.value = await bk.exportPinManifest(listed,
      { source: api.value, createdAt: Math.floor(Date.now() / 1000) })
    downloadJson('pin-manifest.json', pinManifest.value)
    ok(`Pin manifest exported from Kubo: ${pinManifest.value.pins.length} pin(s)`)
  })
}
async function importPinManifestFile(event) {
  const file = event.target.files?.[0]
  if (!file) return
  await run(async () => {
    pinManifest.value = await bk.importPinManifest(await fileBytes(file))
    pinPlan.value = null
    ok(`Pin manifest verified: ${pinManifest.value.pins.length} pin(s)`)
  })
}
async function planPins() {
  await run(async () => {
    if (!pinManifest.value) throw new bk.BackupError('load or export a pin manifest first')
    const current = await bk.kuboPinLsAll(api.value)
    pinPlan.value = await bk.planPinImport(pinManifest.value, current)
    ok(`Plan vs Kubo: add ${pinPlan.value.add.length}, ` +
       `keep ${pinPlan.value.keep.length}, extra ${pinPlan.value.remove.length}`)
  })
}
async function applyPins() {
  await run(async () => {
    if (!pinManifest.value) throw new bk.BackupError('load or export a pin manifest first')
    const result = await bk.applyPinManifestViaKubo(api.value, pinManifest.value,
      { prune: prune.value })
    if (!result.ok) throw new bk.BackupError(
      `pin restore partial: failed ${result.failed.join(', ')}`)
    ok(`Pins restored: added ${result.added.length}, kept ${result.kept.length}` +
       (prune.value ? `, pruned ${result.removed.length}` : ''))
  })
}

// -------------------------------------------------------------------- keys
function checkedPassphrase() {
  bk.validatePassphrase(keyPass.value)
  if (keyPass.value !== keyPassConfirm.value) {
    throw new bk.BackupError('passphrases do not match')
  }
  return keyPass.value
}
async function exportKeyFromFile() {
  await run(async () => {
    if (!keySecretFile.value) throw new bk.BackupError('choose a secret file')
    const secret = await fileBytes(keySecretFile.value)
    const envelope = await bk.exportKeyBackup({
      name: keyName.value.trim(), secret, passphrase: checkedPassphrase(),
      secretFormat: keyFormat.value,
      createdAt: Math.floor(Date.now() / 1000),
    })
    downloadJson(`${keyName.value.trim()}.key-backup.json`, envelope)
    ok(`Encrypted key backup saved for '${envelope.name}' — plaintext never downloaded`)
  })
  clearPassphrases()
}
async function exportKeyFromKubo() {
  await run(async () => {
    const pem = await bk.kuboKeyExportPem(api.value, keyName.value.trim())
    const envelope = await bk.exportKeyBackup({
      name: keyName.value.trim(), secret: pem, passphrase: checkedPassphrase(),
      secretFormat: 'pem-pkcs8-cleartext',
      createdAt: Math.floor(Date.now() / 1000),
    })
    downloadJson(`${keyName.value.trim()}.key-backup.json`, envelope)
    ok(`Kubo key '${envelope.name}' exported straight into an encrypted backup`)
  })
  clearPassphrases()
}
async function importKeyEnvelope() {
  await run(async () => {
    if (!envelopeFile.value) throw new bk.BackupError('choose a key backup file')
    const envelope = JSON.parse(new TextDecoder().decode(await fileBytes(envelopeFile.value)))
    envelopeSummary.value = bk.envelopeSummary(envelope)
    restored.value = await bk.importKeyBackup(envelope, keyPass.value)
    ok(`Key '${restored.value.name}' decrypted in memory — choose a restore target below`)
  })
  clearPassphrases()
}
function downloadRestoredSecret() {
  if (!restored.value) return
  const ext = restored.value.secretFormat === 'pem-pkcs8-cleartext' ? 'pem' : 'seed.bin'
  download(`${restored.value.name}.${ext}`, restored.value.secret)
  ok('Plaintext secret downloaded — store it offline and delete extra copies')
}
async function importRestoredToKubo() {
  await run(async () => {
    if (!restored.value) throw new bk.BackupError('decrypt a key backup first')
    if (restored.value.secretFormat !== 'pem-pkcs8-cleartext') {
      throw new bk.BackupError('only PEM backups import into Kubo; seed backups restore via demo/backup.py')
    }
    if (!confirmKuboKeyImport.value) {
      throw new bk.BackupError('tick the confirmation to send the decrypted key to your Kubo node')
    }
    await bk.kuboKeyImportPem(api.value, restored.value.name, restored.value.secret)
    ok(`Key '${restored.value.name}' imported into Kubo`)
  })
}
function forgetRestored() {
  restored.value = null; envelopeSummary.value = null
  ok('Decrypted key forgotten from this page')
}

const inputCls = 'min-h-11 w-full rounded-xl border border-line bg-panel2 px-3 py-2 text-sm text-fog placeholder:text-muted focus-visible:outline-3 focus-visible:outline-accent'
const btnCls = 'inline-flex min-h-11 items-center justify-center rounded-full border border-accent bg-accent px-4 text-sm font-bold text-ink transition-opacity disabled:opacity-50 focus-visible:outline-3 focus-visible:outline-accent'
const ghostCls = 'inline-flex min-h-11 items-center justify-center rounded-full border border-line bg-panel2 px-4 text-sm font-bold text-fog transition-colors hover:border-accent hover:text-accent disabled:opacity-50 focus-visible:outline-3 focus-visible:outline-accent'
const labelCls = 'block text-xs font-bold tracking-wide text-muted uppercase'
</script>

<template>
  <div class="grid gap-5">
    <section class="rounded-3xl border border-line bg-panel/90 p-5 shadow-xl sm:p-6">
      <h2 class="text-xl font-extrabold">Backup &amp; restore</h2>
      <p class="mt-1 text-sm text-muted">
        CAR archives, Kubo pin manifests, and passphrase-encrypted IPNS/ed25519
        key backups — verified in your browser, compatible with
        <code class="text-accent2">demo/backup.py</code>. Tampered files fail
        closed. Plaintext secrets are never shown on this page.
      </p>
      <label :class="labelCls" class="mt-4" for="kubo-api">Kubo API (optional)</label>
      <input id="kubo-api" v-model="api" :class="inputCls" inputmode="url"
             autocomplete="off" spellcheck="false">
      <p class="mt-1 text-xs text-muted">
        Browser → Kubo needs CORS allowed for this origin on the node;
        file-only backup/restore works without it.
      </p>
      <p v-if="status" role="status"
         class="mt-4 rounded-2xl border border-ok/50 bg-panel2 px-4 py-3 text-sm text-ok">
        {{ status }}
      </p>
      <p v-if="error" role="alert"
         class="mt-4 rounded-2xl border border-bad/50 bg-panel2 px-4 py-3 text-sm text-bad">
        {{ error }}
      </p>
    </section>

    <section class="rounded-3xl border border-line bg-panel/90 p-5 shadow-xl sm:p-6">
      <h3 class="text-lg font-extrabold">CAR archive</h3>
      <div class="mt-4 grid gap-3">
        <label :class="labelCls" for="car-files">Export: files become raw blocks</label>
        <input id="car-files" type="file" multiple :class="inputCls"
               @change="carFiles = [...$event.target.files]">
        <label :class="labelCls" for="car-root">Root CID (blank = first file)</label>
        <input id="car-root" v-model="carRoot" :class="inputCls" autocomplete="off"
               spellcheck="false" placeholder="bafkrei…">
        <button :class="btnCls" :disabled="busy" @click="exportCarFromFiles">
          Export .car
        </button>
      </div>
      <div class="mt-6 grid gap-3 border-t border-line pt-5">
        <label :class="labelCls" for="car-import">Import: verify a .car</label>
        <input id="car-import" type="file" accept=".car" :class="inputCls"
               @change="importCarFile">
        <div v-if="carImport" class="rounded-2xl bg-panel2 px-4 py-3 text-sm">
          <p class="font-bold text-ok">Verified — every block hash-checked</p>
          <p class="mt-1 break-all text-muted">Roots: {{ carImport.roots.join(', ') }}</p>
          <ul class="mt-2 grid gap-1">
            <li v-for="b in carImport.manifest.blocks" :key="b.cid"
                class="break-all text-muted">{{ b.cid }} · {{ b.bytes }} B</li>
          </ul>
          <div class="mt-3 flex flex-wrap gap-2">
            <button :class="ghostCls" :disabled="busy"
                    @click="downloadJson('car-manifest.json', carImport.manifest)">
              Download manifest
            </button>
            <button :class="ghostCls" :disabled="busy" @click="kuboImportCar">
              Import to Kubo (pin roots)
            </button>
          </div>
        </div>
        <label :class="labelCls" for="dag-cid">Kubo dag/export by CID</label>
        <input id="dag-cid" v-model="dagExportCid" :class="inputCls"
               autocomplete="off" spellcheck="false" placeholder="bafy…">
        <button :class="ghostCls" :disabled="busy" @click="kuboExportCar">
          Export + verify from Kubo
        </button>
      </div>
    </section>

    <section class="rounded-3xl border border-line bg-panel/90 p-5 shadow-xl sm:p-6">
      <h3 class="text-lg font-extrabold">Pin manifest</h3>
      <div class="mt-4 grid gap-3">
        <label :class="labelCls" for="pin-cids">CIDs to back up (one per line)</label>
        <textarea id="pin-cids" v-model="pinCids" rows="4" :class="inputCls"
                  spellcheck="false" placeholder="bafkrei…"></textarea>
        <div class="flex flex-wrap gap-2">
          <button :class="btnCls" :disabled="busy" @click="exportPinsFromPaste">
            Export manifest
          </button>
          <button :class="ghostCls" :disabled="busy" @click="exportPinsFromKubo">
            Export from Kubo pin/ls
          </button>
        </div>
        <label :class="labelCls" for="pin-import">Restore: load manifest</label>
        <input id="pin-import" type="file" accept=".json" :class="inputCls"
               @change="importPinManifestFile">
        <div v-if="pinManifest" class="rounded-2xl bg-panel2 px-4 py-3 text-sm text-muted">
          {{ pinManifest.pins.length }} pin(s) · checksum verified
          <span v-if="pinPlan">
            · plan: add {{ pinPlan.add.length }}, keep {{ pinPlan.keep.length }},
            extra {{ pinPlan.remove.length }}
          </span>
        </div>
        <label class="flex min-h-11 items-center gap-3 text-sm text-fog">
          <input v-model="prune" type="checkbox"
                 class="h-5 w-5 accent-teal-300">
          Prune pins not in the manifest (off by default)
        </label>
        <div class="flex flex-wrap gap-2">
          <button :class="ghostCls" :disabled="busy" @click="planPins">Plan vs Kubo</button>
          <button :class="btnCls" :disabled="busy" @click="applyPins">Restore pins to Kubo</button>
        </div>
      </div>
    </section>

    <section class="rounded-3xl border border-line bg-panel/90 p-5 shadow-xl sm:p-6">
      <h3 class="text-lg font-extrabold">Encrypted key backup</h3>
      <p class="mt-1 text-sm text-muted">
        PBKDF2-HMAC-SHA256 (600k) → AES-256-GCM. Lose the passphrase and the
        backup is unrecoverable — by design.
      </p>
      <div class="mt-4 grid gap-3">
        <label :class="labelCls" for="key-name">Key name</label>
        <input id="key-name" v-model="keyName" :class="inputCls" autocomplete="off">
        <label :class="labelCls" for="key-format">Secret format</label>
        <select id="key-format" v-model="keyFormat" :class="inputCls">
          <option value="ed25519-seed32">ed25519 seed (32 bytes)</option>
          <option value="pem-pkcs8-cleartext">Kubo PEM (pkcs8 cleartext)</option>
        </select>
        <label :class="labelCls" for="key-file">Secret file (encrypt only)</label>
        <input id="key-file" type="file" :class="inputCls"
               @change="keySecretFile = $event.target.files?.[0] ?? null">
        <label :class="labelCls" for="key-pass">Passphrase (12+ chars)</label>
        <input id="key-pass" v-model="keyPass" type="password" :class="inputCls"
               autocomplete="new-password">
        <label :class="labelCls" for="key-pass2">Confirm passphrase</label>
        <input id="key-pass2" v-model="keyPassConfirm" type="password" :class="inputCls"
               autocomplete="new-password">
        <div class="flex flex-wrap gap-2">
          <button :class="btnCls" :disabled="busy" @click="exportKeyFromFile">
            Encrypt + download backup
          </button>
          <button :class="ghostCls" :disabled="busy" @click="exportKeyFromKubo">
            Export from Kubo + encrypt
          </button>
        </div>
      </div>
      <div class="mt-6 grid gap-3 border-t border-line pt-5">
        <label :class="labelCls" for="envelope-file">Restore: key backup file</label>
        <input id="envelope-file" type="file" accept=".json" :class="inputCls"
               @change="envelopeFile = $event.target.files?.[0] ?? null">
        <p class="text-xs text-muted">Uses the passphrase field above.</p>
        <button :class="btnCls" :disabled="busy" @click="importKeyEnvelope">
          Decrypt backup
        </button>
        <div v-if="envelopeSummary" class="rounded-2xl bg-panel2 px-4 py-3 text-sm text-muted">
          {{ envelopeSummary.name }} · {{ envelopeSummary.cipher }} ·
          {{ envelopeSummary.iterations }} KDF iterations
          <span v-if="envelopeSummary.public_key_fingerprint">
            · pubkey fp {{ envelopeSummary.public_key_fingerprint }}
          </span>
        </div>
        <template v-if="restored">
          <label class="flex min-h-11 items-center gap-3 text-sm text-fog">
            <input v-model="confirmKuboKeyImport" type="checkbox"
                   class="h-5 w-5 accent-teal-300">
            Send the decrypted PEM key to my Kubo node at the API URL above
          </label>
          <div class="flex flex-wrap gap-2">
            <button :class="ghostCls" :disabled="busy" @click="downloadRestoredSecret">
              Download plaintext secret
            </button>
            <button :class="ghostCls" :disabled="busy" @click="importRestoredToKubo">
              Import into Kubo
            </button>
            <button :class="ghostCls" :disabled="busy" @click="forgetRestored">
              Forget decrypted key
            </button>
          </div>
        </template>
      </div>
    </section>
  </div>
</template>
