# IPFS Backup — Stellar Escrow Ledger

Backup/restore option for the IPFS evidence layer, in two byte-compatible
implementations (same CARv1, same pin-manifest checksum, same key envelope):

| Surface | Browser (Vue + Tailwind, rule 19) | Python (stdlib only) |
|---|---|---|
| CAR export/import | `src/lib/backup.js` `exportCar`/`importCar`/`carManifest` | `demo/backup.py` `export_car`/`import_car`/`car_manifest` |
| Kubo pin backup | `exportPinManifest`/`importPinManifest`/`planPinImport`/`applyPinManifestViaKubo` | `export_pin_manifest`/`import_pin_manifest`/`plan_pin_import`/`apply_pin_manifest` |
| Encrypted key backup | `exportKeyBackup`/`importKeyBackup` (WebCrypto) | `export_key_backup`/`import_key_backup` (pure-Python AES-256-GCM, NIST-vector pinned) |
| Bundle index | `createBackupBundle`/`verifyBackupBundle` | `create_backup_bundle`/`verify_backup_bundle` |

## What it does

- **CAR**: export blocks + roots to CARv1; import hash-verifies every block
  and requires root blocks present. A tampered/truncated CAR fails closed —
  partial contents are never returned, and an unverified CAR is never
  uploaded to Kubo (`dag/import` verifies first).
- **Pins**: Kubo `pin/ls` (or a pasted CID list) → canonical, SHA-256
  checksummed pin manifest JSON → restore plan (add/remove/keep) → apply
  adds only missing pins, verifying each with `pin/ls`. Pruning extras is
  opt-in (`prune` checkbox / `prune=True`), never the default.
- **Keys**: IPNS/ed25519 secret (32-byte seed or Kubo `key/export`
  PEM-pkcs8-cleartext) → passphrase-encrypted envelope:
  PBKDF2-HMAC-SHA256, 600,000 iterations, random 16-byte salt →
  AES-256-GCM, random 12-byte nonce, header bound as AAD. Wrong passphrase,
  tampered ciphertext, and tampered header all fail with one generic error.
  Plaintext secret material exists only inside the encrypted payload and in
  caller memory: it is never rendered in the UI, logged, or included in
  manifests/summaries (`envelopeSummary` is redacted by construction).
  Python additionally derives the ed25519 public key from a seed and records
  a fingerprint; the browser records a fingerprint only if a public key is
  supplied (no ed25519 derivation in the browser bundle — see Gaps).

## Run

```sh
# Browser UI (dev)
cd frontend/backup && npm install && npm run dev
npm test          # node --test test/*.test.mjs
npm run build     # vite build -> dist/ (relative base, any subdomain/path)

# Python CLI (passphrase via BACKUP_PASSPHRASE env or prompt, never argv)
python3 demo/backup.py car-export out.car <root-cid> file...
python3 demo/backup.py car-import out.car [--extract DIR]
python3 demo/backup.py pin-export pins.json [--api http://127.0.0.1:5001]
python3 demo/backup.py pin-plan pins.json [--api ...]     # dry-run diff
python3 demo/backup.py key-export --name escrow-ipns --seed-file seed.bin key.json
python3 demo/backup.py key-export --name escrow-ipns --pem-file key.pem key.json
python3 demo/backup.py key-import key.json restored.secret  # 0600, no overwrite
python3 -m unittest demo.test_backup
```

## Fail mode / disable / evidence

- Verification failure → `BackupError` (Python CLI exits 2; UI shows the
  error, downloads nothing). Secret bytes are never echoed in errors.
- Nothing runs automatically: no cron, hook, or service. Disable by deleting
  `frontend/backup/` and `demo/backup.py` + `demo/test_backup.py`.
- Negative controls (seeded violations must fail): tampered CAR byte,
  tampered pin-manifest checksum, tampered envelope ciphertext/header,
  wrong passphrase, prune-off-by-default — all asserted in
  `demo/test_backup.py` and `test/backup.test.mjs`, including cross-language
  fixtures (Python CAR byte-identical to JS export; each side decrypts the
  other's key envelope).

## Gaps (honest)

- **No live Kubo proof**: Kubo endpoints (`pin/ls`, `dag/export`,
  `dag/import`, `key/export`, `key/import`) are tested against fake
  transports only. Browser → Kubo also needs CORS allowed for the app origin
  on the node, and `key/export` PEM format support depends on the deployed
  Kubo version. Verify against worker-1's node before claiming live.
- Browser seed backups carry no public-key fingerprint (Python derives it);
  seed restore into Kubo is not offered in the UI (PEM only) — use
  `demo/backup.py key-import` for seeds.
- Not yet wired into `frontend/app` navigation or hosted on a subdomain
  (rule 18); this is a standalone surface so it does not disturb other lanes.
  Integration = mount `BackupView` in the app shell + deploy, owner-gated.
- Pure-Python AES-GCM is not constant-time; it protects backup files at
  rest, it is not a side-channel-hardened signer.
