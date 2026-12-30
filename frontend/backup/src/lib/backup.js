// IPFS backup option (browser): CAR export/import, Kubo pin manifest,
// passphrase-encrypted IPNS/ed25519 key backup. Byte-compatible with
// demo/backup.py: same CARv1 shape, same pin-manifest checksum, same key
// envelope (PBKDF2-HMAC-SHA256 -> AES-256-GCM via WebCrypto, header as AAD).
// Plaintext secrets never leave this module except as the caller's explicit
// download/import action; nothing here logs secret material.

export const PIN_MANIFEST_KIND = 'copper-ipfs-pin-manifest'
export const KEY_ENVELOPE_KIND = 'copper-ipfs-key-backup'
export const BUNDLE_KIND = 'copper-ipfs-backup-bundle'
export const PIN_TYPES = ['recursive', 'direct', 'indirect']
export const DEFAULT_KDF_ITERATIONS = 600000
export const MIN_PASSPHRASE_LEN = 12

export class BackupError extends Error {}

const enc = new TextEncoder()
const dec = new TextDecoder()

// ------------------------------------------------------------------ codecs
export function bytesToB64(bytes) {
  let s = ''
  for (const b of bytes) s += String.fromCharCode(b)
  return btoa(s)
}
export function b64ToBytes(b64) {
  if (typeof b64 !== 'string' || !/^[A-Za-z0-9+/]*={0,2}$/.test(b64)) {
    throw new BackupError('invalid base64')
  }
  try {
    return Uint8Array.from(atob(b64), (c) => c.charCodeAt(0))
  } catch {
    throw new BackupError('invalid base64')
  }
}
export function canonicalJson(obj) {
  if (obj === null || typeof obj !== 'object') return JSON.stringify(obj)
  if (Array.isArray(obj)) return `[${obj.map(canonicalJson).join(',')}]`
  const keys = Object.keys(obj).sort()
  return `{${keys.map((k) => `${JSON.stringify(k)}:${canonicalJson(obj[k])}`).join(',')}}`
}
export async function sha256Hex(bytes) {
  const digest = await crypto.subtle.digest('SHA-256', bytes)
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, '0')).join('')
}

const B32 = 'abcdefghijklmnopqrstuvwxyz234567'
export function base32Encode(bytes) {
  let bits = 0, value = 0, out = ''
  for (const b of bytes) {
    value = (value << 8) | b; bits += 8
    while (bits >= 5) { out += B32[(value >>> (bits - 5)) & 31]; bits -= 5 }
  }
  if (bits > 0) out += B32[(value << (5 - bits)) & 31]
  return out
}
export function base32Decode(text) {
  let bits = 0, value = 0
  const out = []
  for (const ch of text.toLowerCase()) {
    const idx = B32.indexOf(ch)
    if (idx < 0) throw new BackupError(`invalid base32 character: ${ch}`)
    value = (value << 5) | idx; bits += 5
    if (bits >= 8) { out.push((value >>> (bits - 8)) & 0xff); bits -= 8 }
  }
  return Uint8Array.from(out)
}

export function encodeVarint(n) {
  const out = []
  do {
    let b = n & 0x7f; n >>>= 7
    if (n) b |= 0x80
    out.push(b)
  } while (n)
  return Uint8Array.from(out)
}
export function readVarint(buf, offset) {
  let shift = 0, result = 0, i = offset
  for (;;) {
    if (i >= buf.length) throw new BackupError('truncated varint')
    const b = buf[i++]
    result |= (b & 0x7f) << shift
    if (!(b & 0x80)) return [result >>> 0, i]
    shift += 7
    if (shift > 28) throw new BackupError('varint too long')
  }
}

export function cidBytes(cid) {
  if (typeof cid !== 'string' || !cid.startsWith('b')) {
    throw new BackupError('only base32 CIDv1 supported')
  }
  return base32Decode(cid.slice(1))
}
export function cidFromBytes(raw) {
  return 'b' + base32Encode(raw)
}
export function parseCid(cid) {
  const raw = cidBytes(cid)
  let [version, i] = readVarint(raw, 0)
  let codec, hashFn, hashLen
  ;[codec, i] = readVarint(raw, i)
  ;[hashFn, i] = readVarint(raw, i)
  ;[hashLen, i] = readVarint(raw, i)
  if (version !== 1 || hashFn !== 0x12 || hashLen !== 32 || i + 32 !== raw.length) {
    throw new BackupError(`unsupported CID: ${cid}`)
  }
  return { version, codec, hashFn, digest: raw.slice(i) }
}
export async function cidv1(codec, data) {
  const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', data))
  const raw = concatBytes([encodeVarint(1), encodeVarint(codec),
    encodeVarint(0x12), encodeVarint(digest.length), digest])
  return cidFromBytes(raw)
}
export const cidv1Raw = (data) => cidv1(0x55, data)

export function concatBytes(parts) {
  const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0))
  let i = 0
  for (const p of parts) { out.set(p, i); i += p.length }
  return out
}

// ------------------------------------------------- minimal CBOR (CAR header)
function cborHead(major, n) {
  const mt = major << 5
  if (n < 24) return Uint8Array.from([mt | n])
  if (n < 256) return Uint8Array.from([mt | 24, n])
  if (n < 65536) return Uint8Array.from([mt | 25, n >> 8, n & 0xff])
  throw new BackupError('CBOR value too large for CAR header')
}
export function cborEncodeHeader(roots) {
  // {"roots": [tag42(0x00||cidBytes)...], "version": 1} — canonical key order
  // matches demo/ipfs_full.cbor_encode (sorted by encoded key).
  const parts = [cborHead(5, 2), cborHead(3, 5), enc.encode('roots'),
    cborHead(4, roots.length)]
  for (const root of roots) {
    const payload = concatBytes([Uint8Array.from([0]), cidBytes(root)])
    parts.push(Uint8Array.from([0xd8, 0x2a]), cborHead(2, payload.length), payload)
  }
  parts.push(cborHead(3, 7), enc.encode('version'), cborHead(0, 1))
  return concatBytes(parts)
}
export function cborDecode(buf, offset = 0) {
  if (offset >= buf.length) throw new BackupError('truncated CBOR')
  const first = buf[offset]
  const major = first >> 5, ai = first & 0x1f
  let i = offset + 1, n
  if (ai < 24) n = ai
  else if (ai === 24) { n = buf[i]; i += 1 }
  else if (ai === 25) { n = (buf[i] << 8) | buf[i + 1]; i += 2 }
  else if (ai === 26) { n = buf.slice(i, i + 4).reduce((a, b) => a * 256 + b, 0); i += 4 }
  else throw new BackupError(`unsupported CBOR additional info ${ai}`)
  if (major === 0) return [n, i]
  if (major === 1) return [-1 - n, i]
  if (major === 2) return [buf.slice(i, i + n), i + n]
  if (major === 3) return [dec.decode(buf.slice(i, i + n)), i + n]
  if (major === 4) {
    const arr = []
    for (let k = 0; k < n; k++) { const [v, j] = cborDecode(buf, i); arr.push(v); i = j }
    return [arr, i]
  }
  if (major === 5) {
    const obj = {}
    for (let k = 0; k < n; k++) {
      const [key, j] = cborDecode(buf, i)
      const [v, m] = cborDecode(buf, j)
      obj[key] = v; i = m
    }
    return [obj, i]
  }
  if (major === 6) { // tag: only 42 (CID link) is meaningful here
    const [v, j] = cborDecode(buf, i)
    if (n !== 42 || !(v instanceof Uint8Array) || v[0] !== 0) {
      throw new BackupError('unsupported CBOR tag in CAR header')
    }
    return [{ cid: cidFromBytes(v.slice(1)) }, j]
  }
  throw new BackupError(`unsupported CBOR major type ${major}`)
}

// --------------------------------------------------------------------- CAR
function blockEntries(blocks) {
  if (blocks instanceof Map) return [...blocks.entries()]
  if (Array.isArray(blocks)) return blocks
  return Object.entries(blocks)
}
export async function exportCar(blocks, roots) {
  const items = blockEntries(blocks)
  if (!items.length) throw new BackupError('CAR export needs at least one block')
  if (!roots?.length) throw new BackupError('CAR export needs at least one root')
  const cids = items.map(([cid]) => cid)
  if (new Set(cids).size !== cids.length) throw new BackupError('duplicate block CID in CAR export')
  for (const cid of [...cids, ...roots]) parseCid(cid)
  const missing = roots.filter((r) => !cids.includes(r))
  if (missing.length) throw new BackupError(`root block(s) not in CAR export: ${missing}`)
  const header = cborEncodeHeader(roots)
  const parts = [encodeVarint(header.length), header]
  for (const [cid, data] of items) {
    if ((await cidv1(parseCid(cid).codec, data)) !== cid) {
      throw new BackupError(`block bytes do not hash to ${cid}`)
    }
    const section = concatBytes([cidBytes(cid), data])
    parts.push(encodeVarint(section.length), section)
  }
  return concatBytes(parts)
}

export async function importCar(car, expectedRoots = null) {
  if (!(car instanceof Uint8Array) || !car.length) {
    throw new BackupError('CAR import needs non-empty bytes')
  }
  let header, i
  try {
    const [hlen, afterLen] = readVarint(car, 0)
    const [decoded, end] = cborDecode(car.slice(afterLen, afterLen + hlen))
    if (end !== hlen || decoded.version !== 1 || !Array.isArray(decoded.roots)) {
      throw new BackupError('BadCarHeader')
    }
    header = decoded; i = afterLen + hlen
  } catch (e) {
    throw e instanceof BackupError ? e : new BackupError('BadCarHeader')
  }
  const roots = header.roots.map((r) => r.cid)
  const blocks = new Map()
  while (i < car.length) {
    const [slen, afterLen] = readVarint(car, i)
    const section = car.slice(afterLen, afterLen + slen)
    if (section.length !== slen) throw new BackupError('TruncatedSection')
    let [, j] = readVarint(section, 0)
    let codec, hashLen
    ;[codec, j] = readVarint(section, j)
    ;[, j] = readVarint(section, j)
    ;[hashLen, j] = readVarint(section, j)
    const cid = cidFromBytes(section.slice(0, j + hashLen))
    const data = section.slice(j + hashLen)
    if ((await cidv1(codec, data)) !== cid) {
      throw new BackupError(`BlockHashMismatch: ${cid}`)
    }
    if (blocks.has(cid)) throw new BackupError(`duplicate block in CAR: ${cid}`)
    blocks.set(cid, data)
    i = afterLen + slen
  }
  const missing = roots.filter((r) => !blocks.has(r))
  if (missing.length) throw new BackupError('RootBlockMissing')
  if (expectedRoots && canonicalJson(expectedRoots) !== canonicalJson(roots)) {
    throw new BackupError('CAR roots do not match expected roots')
  }
  return { roots, blocks }
}

export async function carManifest(car) {
  const { roots, blocks } = await importCar(car)
  return {
    kind: 'copper-ipfs-car-manifest', version: 1,
    car_sha256: await sha256Hex(car), car_bytes: car.length, roots,
    blocks: [...blocks.keys()].sort().map((cid) => ({ cid, bytes: blocks.get(cid).length })),
  }
}

// -------------------------------------------------------------- pin manifest
export function normalizePinEntries(entries) {
  if (entries && !Array.isArray(entries) && typeof entries === 'object' && 'Keys' in entries) {
    entries = Object.entries(entries.Keys).map(([cid, v]) => ({
      cid, type: v?.Type || 'recursive',
    }))
  }
  if (!Array.isArray(entries)) {
    throw new BackupError('pin entries must be a list or Kubo pin/ls object')
  }
  const seen = new Set(), out = []
  for (let entry of entries) {
    if (typeof entry === 'string') entry = { cid: entry, type: 'recursive' }
    if (!entry || typeof entry !== 'object' || !('cid' in entry)) {
      throw new BackupError(`invalid pin entry: ${JSON.stringify(entry)}`)
    }
    const type = entry.type || 'recursive'
    parseCid(entry.cid)
    if (!PIN_TYPES.includes(type)) throw new BackupError(`invalid pin type ${type} for ${entry.cid}`)
    if (seen.has(entry.cid)) throw new BackupError(`duplicate pin CID: ${entry.cid}`)
    seen.add(entry.cid)
    out.push({ cid: entry.cid, type })
  }
  return out.sort((a, b) => a.cid.localeCompare(b.cid))
}

export async function exportPinManifest(entries, { source = null, createdAt = null } = {}) {
  const pins = normalizePinEntries(entries)
  const manifest = {
    kind: PIN_MANIFEST_KIND, version: 1, pins,
    checksum_sha256: await sha256Hex(enc.encode(canonicalJson(pins))),
  }
  if (source) manifest.source = String(source)
  if (createdAt !== null) manifest.created_at = Math.trunc(createdAt)
  return manifest
}

function parseJsonInput(input, what) {
  if (input instanceof Uint8Array) input = dec.decode(input)
  if (typeof input === 'string') {
    try { return JSON.parse(input) } catch { throw new BackupError(`${what} is not valid JSON`) }
  }
  return input
}

export async function importPinManifest(manifest) {
  manifest = parseJsonInput(manifest, 'pin manifest')
  if (!manifest || manifest.kind !== PIN_MANIFEST_KIND) throw new BackupError('not a pin manifest')
  if (manifest.version !== 1) throw new BackupError(`unsupported pin manifest version: ${manifest.version}`)
  const pins = normalizePinEntries(manifest.pins)
  const expected = await sha256Hex(enc.encode(canonicalJson(pins)))
  if (manifest.checksum_sha256 !== expected) {
    throw new BackupError('pin manifest checksum mismatch (tampered or corrupt)')
  }
  return { ...manifest, pins }
}

export function diffPinManifests(currentEntries, desiredEntries) {
  const current = new Set(normalizePinEntries(currentEntries).map((e) => e.cid))
  const desired = new Set(normalizePinEntries(desiredEntries).map((e) => e.cid))
  return {
    add: [...desired].filter((c) => !current.has(c)).sort(),
    remove: [...current].filter((c) => !desired.has(c)).sort(),
    keep: [...current].filter((c) => desired.has(c)).sort(),
  }
}

export async function planPinImport(manifest, currentEntries) {
  const { pins } = await importPinManifest(manifest)
  const plan = diffPinManifests(currentEntries, pins)
  return { ...plan, desired: pins, writes: plan.add.length }
}

// ------------------------------------------------------------ key backup
const NAME_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/
export function validateKeyName(name) {
  if (typeof name !== 'string' || !NAME_RE.test(name)) {
    throw new BackupError('key name must be 1-64 chars of [A-Za-z0-9._-]')
  }
  return name
}
export function validatePassphrase(passphrase) {
  if (typeof passphrase !== 'string' || passphrase.length < MIN_PASSPHRASE_LEN) {
    throw new BackupError(`passphrase must be at least ${MIN_PASSPHRASE_LEN} characters`)
  }
  return passphrase
}
export async function deriveBackupKey(passphrase, salt, iterations) {
  validatePassphrase(passphrase)
  if (salt.length < 16) throw new BackupError('KDF salt must be at least 16 bytes')
  if (!Number.isInteger(iterations) || iterations < 100000) {
    throw new BackupError('KDF iterations must be >= 100000')
  }
  const material = await crypto.subtle.importKey('raw', enc.encode(passphrase), 'PBKDF2', false, ['deriveKey'])
  return crypto.subtle.deriveKey(
    { name: 'PBKDF2', hash: 'SHA-256', salt, iterations }, material,
    { name: 'AES-GCM', length: 256 }, false, ['encrypt', 'decrypt'])
}
function envelopeAad(header) {
  const { kind, version, name, kdf, cipher } = header
  return enc.encode(canonicalJson({ kind, version, name, kdf, cipher }))
}

export async function exportKeyBackup({
  name, secret, passphrase, secretFormat = 'ed25519-seed32', ipnsName = null,
  publicKey = null, iterations = DEFAULT_KDF_ITERATIONS,
  salt = null, nonce = null, createdAt = null,
}) {
  validateKeyName(name); validatePassphrase(passphrase)
  if (!(secret instanceof Uint8Array) || !secret.length) {
    throw new BackupError('key backup needs non-empty secret bytes')
  }
  if (secretFormat === 'ed25519-seed32') {
    if (secret.length !== 32) throw new BackupError('ed25519 seed must be 32 bytes')
  } else if (secretFormat === 'pem-pkcs8-cleartext') {
    if (!dec.decode(secret).includes('PRIVATE KEY')) {
      throw new BackupError('PEM key backup needs a PRIVATE KEY block')
    }
  } else {
    throw new BackupError(`unsupported secret format: ${secretFormat}`)
  }
  salt = salt ?? crypto.getRandomValues(new Uint8Array(16))
  nonce = nonce ?? crypto.getRandomValues(new Uint8Array(12))
  const header = {
    kind: KEY_ENVELOPE_KIND, version: 1, name,
    kdf: { name: 'PBKDF2-HMAC-SHA256', iterations, salt_b64: bytesToB64(salt) },
    cipher: { name: 'AES-256-GCM', nonce_b64: bytesToB64(nonce) },
  }
  const payload = { name, secret_format: secretFormat, secret_b64: bytesToB64(secret) }
  if (publicKey) {
    payload.public_key_b64 = bytesToB64(publicKey)
    header.public_key_fingerprint = (await sha256Hex(publicKey)).slice(0, 16)
  }
  if (ipnsName) payload.ipns_name = String(ipnsName)
  const key = await deriveBackupKey(passphrase, salt, iterations)
  const ciphertext = new Uint8Array(await crypto.subtle.encrypt(
    { name: 'AES-GCM', iv: nonce, additionalData: envelopeAad(header) },
    key, enc.encode(canonicalJson(payload))))
  const envelope = { ...header, ciphertext_b64: bytesToB64(ciphertext) }
  if (createdAt !== null) envelope.created_at = Math.trunc(createdAt)
  return envelope
}

export function parseEnvelope(envelope) {
  envelope = parseJsonInput(envelope, 'key backup')
  if (!envelope || envelope.kind !== KEY_ENVELOPE_KIND) throw new BackupError('not a key backup envelope')
  if (envelope.version !== 1) throw new BackupError(`unsupported key backup version: ${envelope.version}`)
  validateKeyName(envelope.name ?? '')
  if (envelope.kdf?.name !== 'PBKDF2-HMAC-SHA256' || envelope.cipher?.name !== 'AES-256-GCM') {
    throw new BackupError('unsupported KDF or cipher in key backup')
  }
  b64ToBytes(envelope.kdf.salt_b64); b64ToBytes(envelope.cipher.nonce_b64)
  b64ToBytes(envelope.ciphertext_b64)
  return envelope
}

export async function importKeyBackup(envelope, passphrase) {
  envelope = parseEnvelope(envelope)
  validatePassphrase(passphrase)
  const key = await deriveBackupKey(
    passphrase, b64ToBytes(envelope.kdf.salt_b64), envelope.kdf.iterations)
  let plaintext
  try {
    plaintext = await crypto.subtle.decrypt(
      { name: 'AES-GCM', iv: b64ToBytes(envelope.cipher.nonce_b64),
        additionalData: envelopeAad(envelope) },
      key, b64ToBytes(envelope.ciphertext_b64))
  } catch {
    throw new BackupError('decryption failed (wrong passphrase or tampered backup)')
  }
  let payload
  try { payload = JSON.parse(dec.decode(plaintext)) } catch {
    throw new BackupError('decryption failed (wrong passphrase or tampered backup)')
  }
  if (payload.name !== envelope.name) {
    throw new BackupError('decryption failed (wrong passphrase or tampered backup)')
  }
  const result = {
    name: payload.name, secretFormat: payload.secret_format,
    secret: b64ToBytes(payload.secret_b64),
  }
  if (payload.public_key_b64) result.publicKey = b64ToBytes(payload.public_key_b64)
  if (payload.ipns_name) result.ipnsName = payload.ipns_name
  return result
}

export function envelopeSummary(envelope) {
  envelope = parseEnvelope(envelope)
  return {
    kind: envelope.kind, version: envelope.version, name: envelope.name,
    kdf: envelope.kdf.name, iterations: envelope.kdf.iterations,
    cipher: envelope.cipher.name,
    public_key_fingerprint: envelope.public_key_fingerprint ?? null,
    created_at: envelope.created_at ?? null,
  }
}

// ------------------------------------------------------------------- bundle
export async function createBackupBundle({ car = null, pinManifest = null, keyEnvelope = null, createdAt = null } = {}) {
  const artifacts = {}
  if (car) artifacts.car = await carManifest(car)
  if (pinManifest) artifacts.pins = await importPinManifest(pinManifest)
  if (keyEnvelope) artifacts.key = parseEnvelope(keyEnvelope)
  if (!Object.keys(artifacts).length) throw new BackupError('backup bundle needs at least one artifact')
  const bundle = { kind: BUNDLE_KIND, version: 1, artifacts }
  if (createdAt !== null) bundle.created_at = Math.trunc(createdAt)
  bundle.checksum_sha256 = await sha256Hex(enc.encode(canonicalJson(artifacts)))
  return bundle
}

export async function verifyBackupBundle(bundle, car = null) {
  bundle = parseJsonInput(bundle, 'backup bundle')
  if (!bundle || bundle.kind !== BUNDLE_KIND) throw new BackupError('not a backup bundle')
  if (bundle.version !== 1) throw new BackupError(`unsupported bundle version: ${bundle.version}`)
  const artifacts = bundle.artifacts ?? {}
  const expected = await sha256Hex(enc.encode(canonicalJson(artifacts)))
  if (bundle.checksum_sha256 !== expected) {
    throw new BackupError('backup bundle checksum mismatch (tampered or corrupt)')
  }
  if (artifacts.pins) await importPinManifest(artifacts.pins)
  if (artifacts.key) parseEnvelope(artifacts.key)
  if (car) {
    if (!artifacts.car) throw new BackupError('bundle has no CAR artifact to verify against')
    if ((await sha256Hex(car)) !== artifacts.car.car_sha256) {
      throw new BackupError('CAR bytes do not match bundle hash')
    }
    await importCar(car, artifacts.car.roots)
  }
  return { ok: true, artifacts: Object.keys(artifacts).sort() }
}

// ------------------------------------------------------------- Kubo helpers
// Browser -> Kubo HTTP API usually needs Kubo CORS configured for this
// origin; failures surface as BackupError with the endpoint named, never as
// fabricated success. fetchFn is injectable for tests.
async function kuboCall(api, path, { fetchFn = fetch, body = null, raw = false } = {}) {
  let response
  try {
    response = await fetchFn(`${String(api).replace(/\/$/, '')}${path}`,
      { method: 'POST', body: body ?? undefined })
  } catch (e) {
    throw new BackupError(`Kubo unreachable at ${api} (${path}): ${e.message} — check node + CORS`)
  }
  if (!response.ok) throw new BackupError(`Kubo ${path} failed: HTTP ${response.status}`)
  return raw ? new Uint8Array(await response.arrayBuffer()) : response.json()
}
export function kuboPinLsAll(api, opts = {}) {
  const type = opts.pinType ?? 'recursive'
  if (!PIN_TYPES.includes(type)) throw new BackupError(`invalid pin type: ${type}`)
  return kuboCall(api, `/api/v0/pin/ls?type=${type}`, opts)
}
export function kuboDagExportCar(api, cid, opts = {}) {
  parseCid(cid)
  return kuboCall(api, `/api/v0/dag/export?arg=${encodeURIComponent(cid)}`,
    { ...opts, raw: true })
}
export async function kuboDagImportCar(api, car, opts = {}) {
  await importCar(car) // never upload an unverified/tampered CAR
  const form = new FormData()
  form.append('file', new Blob([car], { type: 'application/octet-stream' }), 'backup.car')
  return kuboCall(api, `/api/v0/dag/import?pin-roots=${opts.pinRoots !== false}`,
    { ...opts, body: form })
}
export function kuboKeyExportPem(api, name, opts = {}) {
  // SECRET return value: encrypt immediately, never log/store plaintext.
  validateKeyName(name)
  return kuboCall(api,
    `/api/v0/key/export?arg=${encodeURIComponent(name)}&format=pem-pkcs8-cleartext`,
    { ...opts, raw: true })
}
export function kuboKeyImportPem(api, name, pem, opts = {}) {
  validateKeyName(name)
  if (!dec.decode(pem).includes('PRIVATE KEY')) {
    throw new BackupError('key import needs a PEM private key')
  }
  const form = new FormData()
  form.append('file', new Blob([pem], { type: 'application/octet-stream' }), 'key.pem')
  return kuboCall(api,
    `/api/v0/key/import?arg=${encodeURIComponent(name)}&format=pem-pkcs8-cleartext`,
    { ...opts, body: form })
}
export async function applyPinManifestViaKubo(api, manifest, { prune = false, fetchFn = fetch } = {}) {
  const { pins } = await importPinManifest(manifest)
  const current = await kuboPinLsAll(api, { fetchFn })
  const plan = diffPinManifests(current, pins)
  const added = [], removed = [], failed = []
  for (const cid of plan.add) {
    try {
      await kuboCall(api, `/api/v0/pin/add?arg=${encodeURIComponent(cid)}`, { fetchFn })
      await kuboCall(api, `/api/v0/pin/ls?arg=${encodeURIComponent(cid)}&type=recursive`, { fetchFn })
      added.push(cid)
    } catch { failed.push(cid) }
  }
  if (prune) {
    for (const cid of plan.remove) {
      try {
        await kuboCall(api, `/api/v0/pin/rm?arg=${encodeURIComponent(cid)}`, { fetchFn })
        removed.push(cid)
      } catch { failed.push(cid) }
    }
  }
  return { added, removed, kept: plan.keep, failed, pruned: prune, ok: !failed.length }
}
