#!/usr/bin/env python3
"""IPFS backup option for Stellar Escrow Ledger: CAR, pins, keys.

Three backup/restore surfaces, dependency-free (stdlib only), offline-first:

  CAR     export_car / import_car / car_manifest over CARv1 (reuses the
          verified ipfs_full.car_export/car_verify; every block is
          hash-checked on import, so a tampered CAR fails closed).
  Pins    Kubo `pin/ls` -> portable pin manifest JSON (canonical, checksummed)
          -> import plan (add/remove/keep diff) -> apply via an injectable
          Kubo client (prune is opt-in, never default).
  Keys    IPNS/ed25519 key backup as a passphrase-encrypted envelope:
          PBKDF2-HMAC-SHA256 -> AES-256-GCM (pure Python below, NIST-vector
          pinned in test_backup.py; byte-compatible with the browser
          WebCrypto implementation in frontend/backup/src/lib/backup.js).
          Plaintext secret material exists only inside the encrypted payload
          and in the caller's memory: it is never printed, logged, or put in
          a manifest/summary (envelope_summary is redacted by construction).

Honest scope: no live Kubo node is contacted by the pure functions. The
KuboBackupClient methods are transport-injectable and unit-tested against a
fake transport; live-node behaviour (incl. browser CORS to the Kubo API and
`key/export` format support on the deployed Kubo version) is NOT proven here.
No mainnet, no submit: this module moves backup bytes only.

CLI (passphrase via BACKUP_PASSPHRASE env or getpass prompt, never argv):
  backup.py car-export OUT.car ROOT_CID FILE...   # FILE bytes = raw blocks;
                                                  # ROOT_CID must be one of them
  backup.py car-import IN.car [--extract DIR]     # verify; list roots/blocks
  backup.py pin-export OUT.json [--api URL]       # Kubo pin/ls -> manifest
  backup.py pin-plan MANIFEST.json [--api URL]    # diff vs node, no writes
  backup.py key-export --name NAME --seed-file F|--pem-file F OUT.json
  backup.py key-import ENVELOPE.json OUT.secret   # 0600, refuses overwrite
Fail mode: any verification failure exits 2 with a generic error on stderr;
secret bytes are never echoed. Disable: delete this file + frontend/backup/;
nothing here runs automatically (no cron/hook/service).
"""
import argparse, base64, getpass, hashlib, hmac, json, os, re, sys, time
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ipfs_evidence import cidv1_raw, parse_cid          # noqa: E402
from ipfs_full import (Kubo, car_export, car_verify,    # noqa: E402
                       cidv1, ed25519_public_key)

PIN_MANIFEST_KIND = "copper-ipfs-pin-manifest"
KEY_ENVELOPE_KIND = "copper-ipfs-key-backup"
BUNDLE_KIND = "copper-ipfs-backup-bundle"
PIN_TYPES = ("recursive", "direct", "indirect")
DEFAULT_KDF_ITERATIONS = 600_000     # OWASP PBKDF2-HMAC-SHA256 guidance
MIN_PASSPHRASE_LEN = 12
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


class BackupError(ValueError):
    """Any backup verification/format failure. Messages never carry secrets."""


# --------------------------------------------------------------------- CAR
def export_car(blocks, roots) -> bytes:
    """blocks: {cid: bytes} or [(cid, bytes)]; roots: [cid] subset of blocks.

    Raises BackupError on empty input, duplicate CID, root not in blocks, or
    bytes that do not hash to their CID (checked inside car_export)."""
    items = list(blocks.items()) if isinstance(blocks, dict) else list(blocks)
    if not items:
        raise BackupError("CAR export needs at least one block")
    if not roots:
        raise BackupError("CAR export needs at least one root")
    cids = [c for c, _ in items]
    if len(set(cids)) != len(cids):
        raise BackupError("duplicate block CID in CAR export")
    for cid in cids + list(roots):
        try:
            parse_cid(cid)
        except Exception:
            raise BackupError(f"invalid CID: {cid!r}") from None
    missing = [r for r in roots if r not in set(cids)]
    if missing:
        raise BackupError(f"root block(s) not in CAR export: {missing}")
    try:
        return car_export(items, list(roots))
    except ValueError as e:
        raise BackupError(str(e)) from None


def import_car(car: bytes, expected_roots=None) -> dict:
    """Verify a CARv1 and return {roots, blocks:{cid:bytes}}.

    Fail-closed: tampered block bytes (hash mismatch), truncation, bad
    header, missing root block, duplicate block, or expected_roots mismatch
    all raise BackupError; partial contents are never returned."""
    if not isinstance(car, (bytes, bytearray)) or not car:
        raise BackupError("CAR import needs non-empty bytes")
    result = car_verify(bytes(car))
    if not result["ok"]:
        raise BackupError(f"CAR verification failed: {result['error']}")
    blocks = {}
    for cid, data in result["blocks"]:
        if cid in blocks:
            raise BackupError(f"duplicate block in CAR: {cid}")
        blocks[cid] = data
    if expected_roots is not None and list(expected_roots) != result["roots"]:
        raise BackupError("CAR roots do not match expected roots")
    return {"roots": result["roots"], "blocks": blocks}


def car_manifest(car: bytes) -> dict:
    """Redacted CAR summary (hashes/sizes only, no block contents)."""
    imported = import_car(car)
    return {
        "kind": "copper-ipfs-car-manifest", "version": 1,
        "car_sha256": hashlib.sha256(bytes(car)).hexdigest(),
        "car_bytes": len(car), "roots": imported["roots"],
        "blocks": [{"cid": c, "bytes": len(imported["blocks"][c])}
                   for c in sorted(imported["blocks"])],
    }


# -------------------------------------------------------------- pin manifest
def _canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()


def normalize_pin_entries(entries) -> list:
    """Normalize pin entries to sorted [{cid, type}] with validation.

    Accepts Kubo pin/ls shape {"Keys": {cid: {"Type": t}}}, a list of
    {cid,type} dicts, or a list of bare CID strings (type=recursive)."""
    if isinstance(entries, dict) and "Keys" in entries:
        entries = [{"cid": c, "type": (v or {}).get("Type", "recursive")}
                   for c, v in entries["Keys"].items()]
    if not isinstance(entries, (list, tuple)):
        raise BackupError("pin entries must be a list or Kubo pin/ls object")
    out, seen = [], set()
    for entry in entries:
        if isinstance(entry, str):
            entry = {"cid": entry, "type": "recursive"}
        if not isinstance(entry, dict) or "cid" not in entry:
            raise BackupError(f"invalid pin entry: {entry!r}")
        cid, ptype = entry["cid"], entry.get("type", "recursive")
        try:
            parse_cid(cid)
        except Exception:
            raise BackupError(f"invalid pin CID: {cid!r}") from None
        if ptype not in PIN_TYPES:
            raise BackupError(f"invalid pin type {ptype!r} for {cid}")
        if cid in seen:
            raise BackupError(f"duplicate pin CID: {cid}")
        seen.add(cid)
        out.append({"cid": cid, "type": ptype})
    return sorted(out, key=lambda e: e["cid"])


def export_pin_manifest(entries, source=None, created_at=None) -> dict:
    """Portable, checksummed pin manifest from pin entries / Kubo pin/ls."""
    pins = normalize_pin_entries(entries)
    manifest = {"kind": PIN_MANIFEST_KIND, "version": 1, "pins": pins,
                "checksum_sha256": hashlib.sha256(_canonical(pins)).hexdigest()}
    if source:
        manifest["source"] = str(source)
    if created_at is not None:
        manifest["created_at"] = int(created_at)
    return manifest


def import_pin_manifest(manifest) -> dict:
    """Validate a pin manifest (dict, JSON str, or JSON bytes).

    Rejects wrong kind/version, malformed pins, and checksum mismatch
    (tampered manifest) with BackupError."""
    if isinstance(manifest, (bytes, bytearray)):
        manifest = bytes(manifest).decode()
    if isinstance(manifest, str):
        try:
            manifest = json.loads(manifest)
        except ValueError:
            raise BackupError("pin manifest is not valid JSON") from None
    if not isinstance(manifest, dict) or manifest.get("kind") != PIN_MANIFEST_KIND:
        raise BackupError("not a pin manifest")
    if manifest.get("version") != 1:
        raise BackupError(f"unsupported pin manifest version: {manifest.get('version')!r}")
    pins = normalize_pin_entries(manifest.get("pins"))
    expected = hashlib.sha256(_canonical(pins)).hexdigest()
    if not hmac.compare_digest(str(manifest.get("checksum_sha256", "")), expected):
        raise BackupError("pin manifest checksum mismatch (tampered or corrupt)")
    return {**manifest, "pins": pins}


def diff_pin_manifests(current_entries, desired_entries) -> dict:
    """{add, remove, keep} CID lists to move current -> desired pin set."""
    current = {e["cid"] for e in normalize_pin_entries(current_entries)}
    desired = {e["cid"] for e in normalize_pin_entries(desired_entries)}
    return {"add": sorted(desired - current),
            "remove": sorted(current - desired),
            "keep": sorted(current & desired)}


def plan_pin_import(manifest, current_entries) -> dict:
    """Dry-run restore plan for a manifest against a node's current pins."""
    pins = import_pin_manifest(manifest)["pins"]
    plan = diff_pin_manifests(current_entries, pins)
    return {**plan, "desired": pins, "writes": len(plan["add"])}


def apply_pin_manifest(client, manifest, current_entries=None, prune=False) -> dict:
    """Restore pins via client.pin_add/pin_ls/pin_rm (Kubo-shaped).

    Adds only missing pins and verifies each with pin_ls; removes extras
    only when prune=True. Returns per-CID outcomes; a failed add is reported,
    never hidden, and does not stop the remaining adds."""
    pins = import_pin_manifest(manifest)["pins"]
    if current_entries is None:
        listed = client.pin_ls_all()
        if not listed.get("ok"):
            raise BackupError(f"pin/ls failed: {listed.get('error')}")
        current_entries = listed["result"]
    plan = diff_pin_manifests(current_entries, pins)
    added, failed, removed = [], [], []
    for cid in plan["add"]:
        if client.pin_add(cid).get("ok") and client.pin_ls(cid).get("ok"):
            added.append(cid)
        else:
            failed.append(cid)
    if prune:
        for cid in plan["remove"]:
            if client.pin_rm(cid).get("ok"):
                removed.append(cid)
            else:
                failed.append(cid)
    return {"added": added, "removed": removed, "kept": plan["keep"],
            "failed": failed, "pruned": bool(prune),
            "ok": not failed}


class KuboBackupClient(Kubo):
    """Kubo client + the backup endpoints ipfs_full.Kubo does not wrap.

    Transport-injectable like Kubo. Endpoint shapes follow the Kubo HTTP API
    (pin/ls, dag/import, key/export, key/import); live-node proof is a gap
    until run against a real node (see module docstring)."""

    def pin_ls_all(self, pin_type="recursive"):
        if pin_type not in PIN_TYPES:
            raise BackupError(f"invalid pin type: {pin_type!r}")
        return self._call(f"/api/v0/pin/ls?type={pin_type}")

    def dag_import_car(self, car: bytes, pin_roots=True):
        import_car(car)  # never upload an unverified/tampered CAR
        body, hdr = self._multipart(bytes(car), "backup.car")
        return self._call(
            f"/api/v0/dag/import?pin-roots={str(pin_roots).lower()}", body, hdr)

    def key_export_pem(self, name):
        """Raw PEM bytes from Kubo. SECRET: caller must encrypt immediately
        (export_key_backup) and never log/store the return value."""
        _validate_key_name(name)
        return self._call("/api/v0/key/export?arg="
                          + urllib.parse.quote(name, safe="")
                          + "&format=pem-pkcs8-cleartext", raw=True)

    def key_import_pem(self, name, pem: bytes):
        """Import a PEM key into Kubo. SECRET input: never logged here."""
        _validate_key_name(name)
        if b"PRIVATE KEY" not in pem:
            raise BackupError("key import needs a PEM private key")
        body, hdr = self._multipart(bytes(pem), "key.pem")
        return self._call("/api/v0/key/import?arg="
                          + urllib.parse.quote(name, safe="")
                          + "&format=pem-pkcs8-cleartext", body, hdr)


# ------------------------------------------------- AES-256-GCM (pure Python)
# Encrypt-only AES (GCM never decrypts blocks) + GHASH. S-box generated
# algorithmically (GF(2^8) inverse + affine transform) so there is no
# 256-entry table to typo. Pinned by NIST GCM test vectors in the tests.
def _gf_mul(a, b):
    p = 0
    for _ in range(8):
        if b & 1:
            p ^= a
        a = ((a << 1) ^ 0x11B) & 0xFF if a & 0x80 else a << 1
        b >>= 1
    return p


def _gf_pow(a, e):
    result = 1
    while e:
        if e & 1:
            result = _gf_mul(result, a)
        a = _gf_mul(a, a)
        e >>= 1
    return result


def _build_sbox():
    box = []
    for x in range(256):
        inv = 0 if x == 0 else _gf_pow(x, 254)
        s = inv
        for shift in (1, 2, 3, 4):
            s ^= ((inv << shift) | (inv >> (8 - shift))) & 0xFF
        box.append((s ^ 0x63) & 0xFF)
    return box


_SBOX = _build_sbox()
_RCON = [0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40]


def _aes256_round_keys(key: bytes) -> list:
    if len(key) != 32:
        raise BackupError("AES-256 key must be 32 bytes")
    words = [list(key[i:i + 4]) for i in range(0, 32, 4)]
    for i in range(8, 60):
        temp = list(words[i - 1])
        if i % 8 == 0:
            temp = [_SBOX[temp[1]] ^ _RCON[i // 8 - 1], _SBOX[temp[2]],
                    _SBOX[temp[3]], _SBOX[temp[0]]]
        elif i % 8 == 4:
            temp = [_SBOX[b] for b in temp]
        words.append([words[i - 8][j] ^ temp[j] for j in range(4)])
    return [[b for word in words[r * 4:(r + 1) * 4] for b in word]
            for r in range(15)]


def _aes_encrypt_block(round_keys, block: bytes) -> bytes:
    if len(block) != 16:
        raise BackupError("AES block must be 16 bytes")
    state = [block[i] ^ round_keys[0][i] for i in range(16)]  # column-major
    for rnd in range(1, 15):
        state = [_SBOX[b] for b in state]
        # ShiftRows: row r rotates left by r (state index = col*4 + row)
        state = [state[((i // 4 + i % 4) % 4) * 4 + i % 4] for i in range(16)]
        if rnd < 14:  # MixColumns (skipped in final round)
            mixed = [0] * 16
            for col in range(4):
                a = state[col * 4:col * 4 + 4]
                mixed[col * 4 + 0] = _gf_mul(a[0], 2) ^ _gf_mul(a[1], 3) ^ a[2] ^ a[3]
                mixed[col * 4 + 1] = a[0] ^ _gf_mul(a[1], 2) ^ _gf_mul(a[2], 3) ^ a[3]
                mixed[col * 4 + 2] = a[0] ^ a[1] ^ _gf_mul(a[2], 2) ^ _gf_mul(a[3], 3)
                mixed[col * 4 + 3] = _gf_mul(a[0], 3) ^ a[1] ^ a[2] ^ _gf_mul(a[3], 2)
            state = mixed
        state = [state[i] ^ round_keys[rnd][i] for i in range(16)]
    return bytes(state)


def _ghash(h: bytes, data: bytes) -> bytes:
    """GHASH over data (multiple of 16 bytes) with hash subkey h."""
    hint = int.from_bytes(h, "big")

    def mul(x, y):
        z, v = 0, y
        for i in range(128):
            if (x >> (127 - i)) & 1:
                z ^= v
            v = (v >> 1) ^ (0xE1000000000000000000000000000000 if v & 1 else 0)
        return z

    acc = 0
    for i in range(0, len(data), 16):
        acc = mul(acc ^ int.from_bytes(data[i:i + 16], "big"), hint)
    return acc.to_bytes(16, "big")


def _pad16(data: bytes) -> bytes:
    return data + b"\x00" * (-len(data) % 16)


def aes256_gcm_encrypt(key: bytes, nonce: bytes, plaintext: bytes,
                       aad: bytes = b"") -> bytes:
    """Return ciphertext||tag(16). Nonce must be 12 bytes (WebCrypto shape)."""
    if len(nonce) != 12:
        raise BackupError("AES-GCM nonce must be 12 bytes")
    round_keys = _aes256_round_keys(key)
    h = _aes_encrypt_block(round_keys, b"\x00" * 16)
    j0 = nonce + b"\x00\x00\x00\x01"
    ciphertext = bytearray()
    for i in range(0, len(plaintext), 16):
        counter = nonce + (2 + i // 16).to_bytes(4, "big")
        keystream = _aes_encrypt_block(round_keys, counter)
        chunk = plaintext[i:i + 16]
        ciphertext += bytes(a ^ b for a, b in zip(chunk, keystream))
    lengths = (len(aad) * 8).to_bytes(8, "big") + (len(plaintext) * 8).to_bytes(8, "big")
    s = _ghash(h, _pad16(aad) + _pad16(bytes(ciphertext)) + lengths)
    tag = bytes(a ^ b for a, b in zip(s, _aes_encrypt_block(round_keys, j0)))
    return bytes(ciphertext) + tag


def aes256_gcm_decrypt(key: bytes, nonce: bytes, ciphertext_and_tag: bytes,
                       aad: bytes = b"") -> bytes:
    """Verify tag (constant-time compare) then decrypt. Any tamper or wrong
    key raises BackupError with a generic message; no partial plaintext."""
    if len(ciphertext_and_tag) < 16:
        raise BackupError("decryption failed")
    ciphertext, tag = ciphertext_and_tag[:-16], ciphertext_and_tag[-16:]
    # Re-encrypting the recovered plaintext is avoided: recompute tag over
    # the received ciphertext directly, verify, only then decrypt.
    if len(nonce) != 12:
        raise BackupError("decryption failed")
    round_keys = _aes256_round_keys(key)
    h = _aes_encrypt_block(round_keys, b"\x00" * 16)
    lengths = (len(aad) * 8).to_bytes(8, "big") + (len(ciphertext) * 8).to_bytes(8, "big")
    s = _ghash(h, _pad16(aad) + _pad16(ciphertext) + lengths)
    expected = bytes(a ^ b for a, b in
                     zip(s, _aes_encrypt_block(round_keys, nonce + b"\x00\x00\x00\x01")))
    if not hmac.compare_digest(expected, tag):
        raise BackupError("decryption failed (wrong passphrase or tampered backup)")
    plaintext = bytearray()
    for i in range(0, len(ciphertext), 16):
        counter = nonce + (2 + i // 16).to_bytes(4, "big")
        keystream = _aes_encrypt_block(round_keys, counter)
        chunk = ciphertext[i:i + 16]
        plaintext += bytes(a ^ b for a, b in zip(chunk, keystream))
    return bytes(plaintext)


# ------------------------------------------------------------ key backup
def _validate_key_name(name):
    if not isinstance(name, str) or not _NAME_RE.match(name):
        raise BackupError("key name must be 1-64 chars of [A-Za-z0-9._-]")
    return name


def _validate_passphrase(passphrase):
    if not isinstance(passphrase, str) or len(passphrase) < MIN_PASSPHRASE_LEN:
        raise BackupError(
            f"passphrase must be at least {MIN_PASSPHRASE_LEN} characters")
    return passphrase


def derive_backup_key(passphrase: str, salt: bytes, iterations: int) -> bytes:
    _validate_passphrase(passphrase)
    if len(salt) < 16:
        raise BackupError("KDF salt must be at least 16 bytes")
    if not isinstance(iterations, int) or iterations < 100_000:
        raise BackupError("KDF iterations must be >= 100000")
    return hashlib.pbkdf2_hmac("sha256", passphrase.encode(), salt,
                               iterations, dklen=32)


def _envelope_aad(header: dict) -> bytes:
    return _canonical({k: header[k] for k in
                       ("kind", "version", "name", "kdf", "cipher")})


def export_key_backup(name, secret: bytes, passphrase: str,
                      secret_format="ed25519-seed32", ipns_name=None,
                      iterations=DEFAULT_KDF_ITERATIONS, salt=None,
                      nonce=None, created_at=None) -> dict:
    """Encrypt an IPNS/ed25519 secret into a portable JSON envelope.

    secret_format: "ed25519-seed32" (32-byte seed; public key derived and a
    fingerprint recorded) or "pem-pkcs8-cleartext" (Kubo key/export PEM).
    salt/nonce are injectable ONLY for test vectors; production calls leave
    them None for fresh randomness. The returned dict contains no plaintext
    secret (asserted in tests)."""
    _validate_key_name(name)
    _validate_passphrase(passphrase)
    if not isinstance(secret, (bytes, bytearray)) or not secret:
        raise BackupError("key backup needs non-empty secret bytes")
    secret = bytes(secret)
    public_key = None
    if secret_format == "ed25519-seed32":
        if len(secret) != 32:
            raise BackupError("ed25519 seed must be 32 bytes")
        public_key = ed25519_public_key(secret)
    elif secret_format == "pem-pkcs8-cleartext":
        if b"PRIVATE KEY" not in secret:
            raise BackupError("PEM key backup needs a PRIVATE KEY block")
    else:
        raise BackupError(f"unsupported secret format: {secret_format!r}")
    salt = os.urandom(16) if salt is None else bytes(salt)
    nonce = os.urandom(12) if nonce is None else bytes(nonce)
    header = {
        "kind": KEY_ENVELOPE_KIND, "version": 1, "name": name,
        "kdf": {"name": "PBKDF2-HMAC-SHA256", "iterations": iterations,
                "salt_b64": base64.b64encode(salt).decode()},
        "cipher": {"name": "AES-256-GCM",
                   "nonce_b64": base64.b64encode(nonce).decode()},
    }
    payload = {"name": name, "secret_format": secret_format,
               "secret_b64": base64.b64encode(secret).decode()}
    if public_key:
        payload["public_key_b64"] = base64.b64encode(public_key).decode()
        header["public_key_fingerprint"] = \
            hashlib.sha256(public_key).hexdigest()[:16]
    if ipns_name:
        payload["ipns_name"] = str(ipns_name)
    key = derive_backup_key(passphrase, salt, iterations)
    ciphertext = aes256_gcm_encrypt(key, nonce, _canonical(payload),
                                    aad=_envelope_aad(header))
    envelope = {**header,
                "ciphertext_b64": base64.b64encode(ciphertext).decode()}
    if created_at is not None:
        envelope["created_at"] = int(created_at)
    return envelope


def _parse_envelope(envelope) -> dict:
    if isinstance(envelope, (bytes, bytearray)):
        envelope = bytes(envelope).decode()
    if isinstance(envelope, str):
        try:
            envelope = json.loads(envelope)
        except ValueError:
            raise BackupError("key backup is not valid JSON") from None
    if not isinstance(envelope, dict) or envelope.get("kind") != KEY_ENVELOPE_KIND:
        raise BackupError("not a key backup envelope")
    if envelope.get("version") != 1:
        raise BackupError(f"unsupported key backup version: {envelope.get('version')!r}")
    _validate_key_name(envelope.get("name", ""))
    kdf, cipher = envelope.get("kdf") or {}, envelope.get("cipher") or {}
    if kdf.get("name") != "PBKDF2-HMAC-SHA256" or cipher.get("name") != "AES-256-GCM":
        raise BackupError("unsupported KDF or cipher in key backup")
    try:
        base64.b64decode(kdf["salt_b64"], validate=True)
        base64.b64decode(cipher["nonce_b64"], validate=True)
        base64.b64decode(envelope["ciphertext_b64"], validate=True)
    except Exception:
        raise BackupError("key backup envelope has invalid base64") from None
    return envelope


def import_key_backup(envelope, passphrase: str) -> dict:
    """Decrypt an envelope -> {name, secret_format, secret(bytes), ...}.

    Wrong passphrase, tampered ciphertext, or tampered header (AAD) all
    raise the same generic BackupError. SECRET return value: caller owns it;
    never log it."""
    envelope = _parse_envelope(envelope)
    _validate_passphrase(passphrase)
    salt = base64.b64decode(envelope["kdf"]["salt_b64"])
    nonce = base64.b64decode(envelope["cipher"]["nonce_b64"])
    key = derive_backup_key(passphrase, salt, envelope["kdf"]["iterations"])
    plaintext = aes256_gcm_decrypt(
        key, nonce, base64.b64decode(envelope["ciphertext_b64"]),
        aad=_envelope_aad(envelope))
    try:
        payload = json.loads(plaintext)
        secret = base64.b64decode(payload["secret_b64"], validate=True)
    except Exception:
        raise BackupError("decryption failed (wrong passphrase or tampered backup)") from None
    if payload.get("name") != envelope["name"]:
        raise BackupError("decryption failed (wrong passphrase or tampered backup)")
    result = {"name": payload["name"], "secret_format": payload["secret_format"],
              "secret": secret}
    if payload.get("public_key_b64"):
        result["public_key"] = base64.b64decode(payload["public_key_b64"])
        # A seed that no longer derives the recorded public key is corrupt.
        if (result["secret_format"] == "ed25519-seed32"
                and ed25519_public_key(secret) != result["public_key"]):
            raise BackupError("restored seed does not match recorded public key")
    if payload.get("ipns_name"):
        result["ipns_name"] = payload["ipns_name"]
    return result


def envelope_summary(envelope) -> dict:
    """Redacted envelope summary for logs/UI: no secret, no ciphertext."""
    envelope = _parse_envelope(envelope)
    return {"kind": envelope["kind"], "version": envelope["version"],
            "name": envelope["name"],
            "kdf": envelope["kdf"]["name"],
            "iterations": envelope["kdf"]["iterations"],
            "cipher": envelope["cipher"]["name"],
            "public_key_fingerprint": envelope.get("public_key_fingerprint"),
            "created_at": envelope.get("created_at")}


# ------------------------------------------------------------------- bundle
def create_backup_bundle(car=None, pin_manifest=None, key_envelope=None,
                         created_at=None) -> dict:
    """One checksummed index over the three backup artifacts (any subset,
    at least one). Artifact bytes/secrets are referenced by hash, never
    embedded except the already-encrypted key envelope / pin manifest."""
    artifacts = {}
    if car is not None:
        artifacts["car"] = car_manifest(car)
    if pin_manifest is not None:
        artifacts["pins"] = import_pin_manifest(pin_manifest)
    if key_envelope is not None:
        artifacts["key"] = _parse_envelope(key_envelope)
    if not artifacts:
        raise BackupError("backup bundle needs at least one artifact")
    bundle = {"kind": BUNDLE_KIND, "version": 1, "artifacts": artifacts}
    if created_at is not None:
        bundle["created_at"] = int(created_at)
    bundle["checksum_sha256"] = hashlib.sha256(_canonical(artifacts)).hexdigest()
    return bundle


def verify_backup_bundle(bundle, car=None) -> dict:
    """Verify bundle checksum (+ CAR bytes against the recorded hash)."""
    if isinstance(bundle, (str, bytes, bytearray)):
        try:
            bundle = json.loads(bundle)
        except ValueError:
            raise BackupError("backup bundle is not valid JSON") from None
    if not isinstance(bundle, dict) or bundle.get("kind") != BUNDLE_KIND:
        raise BackupError("not a backup bundle")
    if bundle.get("version") != 1:
        raise BackupError(f"unsupported bundle version: {bundle.get('version')!r}")
    artifacts = bundle.get("artifacts") or {}
    expected = hashlib.sha256(_canonical(artifacts)).hexdigest()
    if not hmac.compare_digest(str(bundle.get("checksum_sha256", "")), expected):
        raise BackupError("backup bundle checksum mismatch (tampered or corrupt)")
    if "pins" in artifacts:
        import_pin_manifest(artifacts["pins"])
    if "key" in artifacts:
        _parse_envelope(artifacts["key"])
    if car is not None:
        if "car" not in artifacts:
            raise BackupError("bundle has no CAR artifact to verify against")
        if hashlib.sha256(bytes(car)).hexdigest() != artifacts["car"]["car_sha256"]:
            raise BackupError("CAR bytes do not match bundle hash")
        import_car(car, expected_roots=artifacts["car"]["roots"])
    return {"ok": True, "artifacts": sorted(artifacts)}


# ---------------------------------------------------------------------- CLI
def _passphrase_from_env_or_prompt():
    return os.environ.get("BACKUP_PASSPHRASE") or getpass.getpass(
        "Backup passphrase: ")


def _write_json(path, obj):
    with open(path, "w") as f:
        json.dump(obj, f, indent=2, sort_keys=True)
        f.write("\n")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("car-export"); p.add_argument("out"); p.add_argument("root_cid")
    p.add_argument("files", nargs="+")
    p = sub.add_parser("car-import"); p.add_argument("car")
    p.add_argument("--extract", metavar="DIR")
    p = sub.add_parser("pin-export"); p.add_argument("out")
    p.add_argument("--api", default=None)
    p = sub.add_parser("pin-plan"); p.add_argument("manifest")
    p.add_argument("--api", default=None)
    p = sub.add_parser("key-export"); p.add_argument("--name", required=True)
    p.add_argument("--seed-file"); p.add_argument("--pem-file"); p.add_argument("out")
    p = sub.add_parser("key-import"); p.add_argument("envelope"); p.add_argument("out")
    args = parser.parse_args(argv)
    try:
        if args.command == "car-export":
            blocks = {}
            for path in args.files:
                with open(path, "rb") as f:
                    data = f.read()
                blocks[cidv1_raw(data)] = data
            car = export_car(blocks, [args.root_cid])
            with open(args.out, "wb") as f:
                f.write(car)
            print(json.dumps(car_manifest(car), indent=2))
        elif args.command == "car-import":
            with open(args.car, "rb") as f:
                car = f.read()
            imported = import_car(car)
            print(json.dumps(car_manifest(car), indent=2))
            if args.extract:
                os.makedirs(args.extract, exist_ok=True)
                for cid, data in imported["blocks"].items():
                    with open(os.path.join(args.extract, cid), "wb") as f:
                        f.write(data)
        elif args.command in ("pin-export", "pin-plan"):
            client = KuboBackupClient(args.api)
            listed = client.pin_ls_all()
            if not listed.get("ok"):
                raise BackupError(f"pin/ls failed: {listed.get('error')} "
                                  "(is a Kubo node reachable at the API URL?)")
            if args.command == "pin-export":
                manifest = export_pin_manifest(
                    listed["result"], source=client.api,
                    created_at=int(time.time()))
                _write_json(args.out, manifest)
                print(f"wrote {len(manifest['pins'])} pins to {args.out}")
            else:
                with open(args.manifest) as f:
                    manifest = json.load(f)
                print(json.dumps(plan_pin_import(manifest, listed["result"]),
                                 indent=2))
        elif args.command == "key-export":
            if bool(args.seed_file) == bool(args.pem_file):
                raise BackupError("pass exactly one of --seed-file / --pem-file")
            path = args.seed_file or args.pem_file
            with open(path, "rb") as f:
                secret = f.read()
            envelope = export_key_backup(
                args.name, secret, _passphrase_from_env_or_prompt(),
                secret_format="ed25519-seed32" if args.seed_file
                else "pem-pkcs8-cleartext",
                created_at=int(time.time()))
            _write_json(args.out, envelope)
            print(json.dumps(envelope_summary(envelope), indent=2))
        elif args.command == "key-import":
            if os.path.exists(args.out):
                raise BackupError(f"refusing to overwrite {args.out}")
            with open(args.envelope) as f:
                envelope = json.load(f)
            restored = import_key_backup(
                envelope, _passphrase_from_env_or_prompt())
            fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(restored["secret"])
            print(f"restored key '{restored['name']}' "
                  f"({restored['secret_format']}) to {args.out} (mode 0600)")
        return 0
    except (BackupError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
