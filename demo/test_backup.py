#!/usr/bin/env python3
"""Tests for demo/backup.py — every public function, incl. negatives:
wrong passphrase, tampered CAR / manifest / envelope / bundle, prune gating.
Run: python3 -m unittest demo.test_backup  (or python3 demo/test_backup.py)
All secrets here are fixed test vectors, never real keys."""
import base64, hashlib, json, os, stat, sys, tempfile, unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import backup as bk
from ipfs_evidence import cidv1_raw
from ipfs_full import cidv1, ed25519_public_key

PASS = "correct horse battery staple"
SEED = bytes(range(32))                      # test vector only
PEM = b"-----BEGIN PRIVATE KEY-----\nTESTVECTORONLY\n-----END PRIVATE KEY-----\n"
BLOCK_A, BLOCK_B = b"evidence-photo-bytes", b"delivery-receipt-bytes"
CID_A, CID_B = cidv1_raw(BLOCK_A), cidv1_raw(BLOCK_B)


def make_car():
    return bk.export_car({CID_A: BLOCK_A, CID_B: BLOCK_B}, [CID_A])


def make_envelope(**kw):
    kw.setdefault("iterations", 100_000)     # floor; prod default is 600k
    return bk.export_key_backup("escrow-ipns", SEED, PASS, **kw)


class TestCar(unittest.TestCase):
    def test_export_import_roundtrip(self):
        imported = bk.import_car(make_car())
        self.assertEqual(imported["roots"], [CID_A])
        self.assertEqual(imported["blocks"], {CID_A: BLOCK_A, CID_B: BLOCK_B})

    def test_export_list_form_and_dag_cbor_codec(self):
        node = b"\xa1ar\x01"                 # arbitrary bytes, codec 0x71
        cid = cidv1(0x71, node)
        car = bk.export_car([(cid, node)], [cid])
        self.assertEqual(bk.import_car(car)["blocks"][cid], node)

    def test_export_rejects_empty_no_root_missing_root_duplicate_bad_cid(self):
        for blocks, roots in [({}, [CID_A]), ({CID_A: BLOCK_A}, []),
                              ({CID_A: BLOCK_A}, [CID_B]),
                              ([(CID_A, BLOCK_A), (CID_A, BLOCK_A)], [CID_A]),
                              ({"not-a-cid": b"x"}, ["not-a-cid"])]:
            with self.assertRaises(bk.BackupError, msg=(blocks, roots)):
                bk.export_car(blocks, roots)

    def test_export_rejects_bytes_not_hashing_to_cid(self):
        with self.assertRaises(bk.BackupError):
            bk.export_car({CID_A: b"different bytes"}, [CID_A])

    def test_import_rejects_tampered_block(self):
        car = bytearray(make_car())
        car[-1] ^= 0xFF                      # flip last block byte
        with self.assertRaises(bk.BackupError):
            bk.import_car(bytes(car))

    def test_import_rejects_truncated_empty_and_garbage(self):
        for bad in [make_car()[:-3], b"", b"not a car at all", None]:
            with self.assertRaises(bk.BackupError, msg=repr(bad)[:30]):
                bk.import_car(bad)

    def test_import_expected_roots_mismatch(self):
        with self.assertRaises(bk.BackupError):
            bk.import_car(make_car(), expected_roots=[CID_B])
        self.assertEqual(bk.import_car(make_car(), [CID_A])["roots"], [CID_A])

    def test_car_manifest_hashes_only_no_contents(self):
        car, manifest = make_car(), bk.car_manifest(make_car())
        self.assertEqual(manifest["car_sha256"], hashlib.sha256(car).hexdigest())
        self.assertEqual(manifest["car_bytes"], len(car))
        self.assertEqual({b["cid"] for b in manifest["blocks"]}, {CID_A, CID_B})
        self.assertNotIn(BLOCK_A.decode(), json.dumps(manifest))


class TestPinManifest(unittest.TestCase):
    def test_normalize_kubo_shape_list_and_bare_cids_sorted(self):
        kubo = {"Keys": {CID_B: {"Type": "recursive"}, CID_A: {"Type": "direct"}}}
        self.assertEqual(bk.normalize_pin_entries(kubo),
                         sorted([{"cid": CID_A, "type": "direct"},
                                 {"cid": CID_B, "type": "recursive"}],
                                key=lambda e: e["cid"]))
        self.assertEqual(bk.normalize_pin_entries([CID_A]),
                         [{"cid": CID_A, "type": "recursive"}])

    def test_normalize_rejects_bad_cid_type_duplicate_shape(self):
        for bad in [[{"cid": "junk"}], [{"cid": CID_A, "type": "sometimes"}],
                    [CID_A, CID_A], "nope", [{"type": "recursive"}]]:
            with self.assertRaises(bk.BackupError, msg=repr(bad)):
                bk.normalize_pin_entries(bad)

    def test_export_import_roundtrip_dict_str_bytes(self):
        manifest = bk.export_pin_manifest([CID_B, CID_A], source="node-1",
                                          created_at=123)
        for form in [manifest, json.dumps(manifest), json.dumps(manifest).encode()]:
            got = bk.import_pin_manifest(form)
            self.assertEqual([p["cid"] for p in got["pins"]],
                             sorted([CID_A, CID_B]))

    def test_import_rejects_tampered_checksum_wrong_kind_version_json(self):
        manifest = bk.export_pin_manifest([CID_A])
        tampered = {**manifest, "pins": [{"cid": CID_B, "type": "recursive"}]}
        for bad in [tampered, {**manifest, "kind": "other"},
                    {**manifest, "version": 2}, "{not json",
                    {k: v for k, v in manifest.items() if k != "checksum_sha256"}]:
            with self.assertRaises(bk.BackupError, msg=repr(bad)[:60]):
                bk.import_pin_manifest(bad)

    def test_diff_and_plan(self):
        manifest = bk.export_pin_manifest([CID_A, CID_B])
        self.assertEqual(bk.diff_pin_manifests([CID_A], [CID_A, CID_B]),
                         {"add": [CID_B], "remove": [], "keep": [CID_A]})
        plan = bk.plan_pin_import(manifest, [CID_B])
        self.assertEqual((plan["add"], plan["remove"], plan["writes"]),
                         ([CID_A], [], 1))


class FakeKubo:
    """Kubo-shaped fake: records calls, can be told to fail a CID."""
    def __init__(self, pinned=(), fail=()):
        self.pinned, self.fail, self.calls = set(pinned), set(fail), []

    def pin_ls_all(self):
        return {"ok": True, "result": {"Keys": {c: {"Type": "recursive"}
                                                 for c in self.pinned}}}
    def pin_add(self, cid):
        self.calls.append(("add", cid))
        if cid in self.fail:
            return {"ok": False, "error": "boom"}
        self.pinned.add(cid); return {"ok": True}
    def pin_ls(self, cid):
        return {"ok": cid in self.pinned}
    def pin_rm(self, cid):
        self.calls.append(("rm", cid)); self.pinned.discard(cid)
        return {"ok": True}


class TestApplyPins(unittest.TestCase):
    def test_adds_only_missing_and_never_prunes_by_default(self):
        fake = FakeKubo(pinned={CID_A, cidv1_raw(b"extra")})
        result = bk.apply_pin_manifest(fake, bk.export_pin_manifest([CID_A, CID_B]))
        self.assertTrue(result["ok"])
        self.assertEqual(result["added"], [CID_B])
        self.assertEqual(result["removed"], [])
        self.assertNotIn(("rm", cidv1_raw(b"extra")), fake.calls)

    def test_prune_opt_in_removes_extras(self):
        extra = cidv1_raw(b"extra")
        fake = FakeKubo(pinned={CID_A, extra})
        result = bk.apply_pin_manifest(
            fake, bk.export_pin_manifest([CID_A]), prune=True)
        self.assertEqual(result["removed"], [extra])

    def test_failed_add_reported_not_hidden_others_continue(self):
        fake = FakeKubo(fail={CID_A})
        result = bk.apply_pin_manifest(fake, bk.export_pin_manifest([CID_A, CID_B]))
        self.assertFalse(result["ok"])
        self.assertEqual((result["failed"], result["added"]), ([CID_A], [CID_B]))

    def test_pin_ls_failure_raises(self):
        class Down(FakeKubo):
            def pin_ls_all(self):
                return {"ok": False, "error": "URLError"}
        with self.assertRaises(bk.BackupError):
            bk.apply_pin_manifest(Down(), bk.export_pin_manifest([CID_A]))


class TestKuboBackupClient(unittest.TestCase):
    def client(self, seen):
        def transport(path, data, headers):
            seen.append((path, data))
            if "pin/ls" in path:
                return json.dumps({"Keys": {CID_A: {"Type": "recursive"}}}).encode()
            if "key/export" in path:
                return PEM
            return json.dumps({"ok": True}).encode()
        return bk.KuboBackupClient("http://127.0.0.1:5001", transport=transport)

    def test_pin_ls_all_and_type_validation(self):
        seen = []
        self.assertTrue(self.client(seen).pin_ls_all()["ok"])
        self.assertIn("/api/v0/pin/ls?type=recursive", seen[0][0])
        with self.assertRaises(bk.BackupError):
            self.client([]).pin_ls_all("sometimes")

    def test_dag_import_refuses_tampered_car_before_upload(self):
        seen, car = [], bytearray(make_car()); car[-1] ^= 1
        with self.assertRaises(bk.BackupError):
            self.client(seen).dag_import_car(bytes(car))
        self.assertEqual(seen, [])           # nothing was uploaded
        self.assertTrue(self.client(seen).dag_import_car(make_car())["ok"])
        self.assertIn("/api/v0/dag/import?pin-roots=true", seen[0][0])

    def test_key_export_import_pem_paths_and_validation(self):
        seen, client = [], self.client([])
        self.assertEqual(client.key_export_pem("escrow-ipns")["bytes"], PEM)
        with self.assertRaises(bk.BackupError):
            client.key_export_pem("../escape")
        with self.assertRaises(bk.BackupError):
            client.key_import_pem("escrow-ipns", b"not a pem")
        self.assertTrue(client.key_import_pem("escrow-ipns", PEM)["ok"])


class TestAesGcm(unittest.TestCase):
    def test_nist_vector_aes256_gcm_zero_key_nonce_plaintext(self):
        # NIST GCM test vector: K=0^256, IV=0^96, P=0^128, no AAD.
        out = bk.aes256_gcm_encrypt(bytes(32), bytes(12), bytes(16))
        self.assertEqual(out.hex(),
                         "cea7403d4d606b6e074ec5d3baf39d18"
                         "d0d1c8a799996bf0265b98b5d48ab919")
        self.assertEqual(bk.aes256_gcm_decrypt(bytes(32), bytes(12), out),
                         bytes(16))

    def test_empty_plaintext_and_aad_roundtrip(self):
        key, nonce = bytes(range(32)), bytes(range(12))
        for pt, aad in [(b"", b""), (b"hello", b"header"), (bytes(100), b"a" * 33)]:
            ct = bk.aes256_gcm_encrypt(key, nonce, pt, aad)
            self.assertEqual(bk.aes256_gcm_decrypt(key, nonce, ct, aad), pt)

    def test_tamper_wrong_key_wrong_aad_short_input_all_fail(self):
        key, nonce = bytes(range(32)), bytes(range(12))
        ct = bytearray(bk.aes256_gcm_encrypt(key, nonce, b"secret-data", b"hdr"))
        flipped = bytes(ct[:-1]) + bytes([ct[-1] ^ 1])
        for args in [(key, nonce, flipped, b"hdr"),
                     (bytes(32), nonce, bytes(ct), b"hdr"),
                     (key, nonce, bytes(ct), b"other"),
                     (key, nonce, b"short", b"hdr")]:
            with self.assertRaises(bk.BackupError):
                bk.aes256_gcm_decrypt(*args)

    def test_bad_key_and_nonce_lengths(self):
        with self.assertRaises(bk.BackupError):
            bk.aes256_gcm_encrypt(b"short", bytes(12), b"x")
        with self.assertRaises(bk.BackupError):
            bk.aes256_gcm_encrypt(bytes(32), b"short", b"x")
        with self.assertRaises(bk.BackupError):
            bk._aes_encrypt_block(bk._aes256_round_keys(bytes(32)), b"short")

    def test_sbox_spot_values(self):
        self.assertEqual((bk._SBOX[0x00], bk._SBOX[0x53], bk._SBOX[0xFF]),
                         (0x63, 0xED, 0x16))


class TestKeyBackup(unittest.TestCase):
    def test_seed_roundtrip_derives_public_key(self):
        restored = bk.import_key_backup(make_envelope(ipns_name="k51-test"), PASS)
        self.assertEqual(restored["secret"], SEED)
        self.assertEqual(restored["public_key"], ed25519_public_key(SEED))
        self.assertEqual(restored["ipns_name"], "k51-test")

    def test_pem_roundtrip(self):
        env = bk.export_key_backup("kubo-self", PEM, PASS,
                                   secret_format="pem-pkcs8-cleartext",
                                   iterations=100_000)
        self.assertEqual(bk.import_key_backup(env, PASS)["secret"], PEM)

    def test_envelope_and_summary_contain_no_plaintext_secret(self):
        env = make_envelope()
        blob = json.dumps(env)
        self.assertNotIn(base64.b64encode(SEED).decode(), blob)
        self.assertNotIn(SEED.hex(), blob)
        summary = bk.envelope_summary(env)
        self.assertEqual(summary["name"], "escrow-ipns")
        self.assertNotIn("ciphertext_b64", summary)
        self.assertEqual(summary["public_key_fingerprint"],
                         hashlib.sha256(ed25519_public_key(SEED)).hexdigest()[:16])

    def test_wrong_passphrase_fails_generic(self):
        with self.assertRaises(bk.BackupError) as ctx:
            bk.import_key_backup(make_envelope(), "wrong passphrase here")
        self.assertIn("decryption failed", str(ctx.exception))
        self.assertNotIn(SEED.hex(), str(ctx.exception))

    def test_tampered_ciphertext_and_header_aad_fail(self):
        env = make_envelope()
        raw = bytearray(base64.b64decode(env["ciphertext_b64"])); raw[0] ^= 1
        bad_ct = {**env, "ciphertext_b64": base64.b64encode(raw).decode()}
        bad_name = {**env, "name": "other-name"}       # AAD-bound header
        bad_iter = json.loads(json.dumps(env))
        bad_iter["kdf"]["iterations"] = 100_001
        for bad in [bad_ct, bad_name, bad_iter]:
            with self.assertRaises(bk.BackupError, msg=str(bad)[:50]):
                bk.import_key_backup(bad, PASS)

    def test_export_validation(self):
        cases = [
            lambda: bk.export_key_backup("../x", SEED, PASS),
            lambda: bk.export_key_backup("ok", SEED, "short"),
            lambda: bk.export_key_backup("ok", b"31-bytes" + bytes(23), PASS),
            lambda: bk.export_key_backup("ok", b"", PASS),
            lambda: bk.export_key_backup("ok", b"no pem here", PASS,
                                         secret_format="pem-pkcs8-cleartext"),
            lambda: bk.export_key_backup("ok", SEED, PASS, secret_format="raw"),
            lambda: bk.export_key_backup("ok", SEED, PASS, iterations=1_000),
        ]
        for fn in cases:
            with self.assertRaises(bk.BackupError):
                fn()

    def test_import_validation(self):
        env = make_envelope()
        for bad in [{**env, "kind": "x"}, {**env, "version": 9},
                    "{bad json", {**env, "ciphertext_b64": "!!!"},
                    json.loads(json.dumps(env)) | {"kdf": {"name": "scrypt"}}]:
            with self.assertRaises(bk.BackupError, msg=str(bad)[:50]):
                bk.import_key_backup(bad, PASS)
        with self.assertRaises(bk.BackupError):
            bk.import_key_backup(env, "short")

    def test_derive_backup_key_deterministic_and_salt_sensitive(self):
        a = bk.derive_backup_key(PASS, bytes(16), 100_000)
        self.assertEqual(a, bk.derive_backup_key(PASS, bytes(16), 100_000))
        self.assertNotEqual(a, bk.derive_backup_key(PASS, bytes([1]) * 16, 100_000))
        with self.assertRaises(bk.BackupError):
            bk.derive_backup_key(PASS, b"tiny", 100_000)

    def test_browser_envelope_decrypts_in_python(self):
        # Fixture from frontend/backup/src/lib/backup.js (WebCrypto AES-GCM,
        # deterministic salt/nonce, test vector only): cross-language proof.
        env = {"kind": "copper-ipfs-key-backup", "version": 1,
               "name": "escrow-ipns",
               "kdf": {"name": "PBKDF2-HMAC-SHA256", "iterations": 100000,
                       "salt_b64": "AAECAwQFBgcICQoLDA0ODw=="},
               "cipher": {"name": "AES-256-GCM",
                          "nonce_b64": "AAECAwQFBgcICQoL"},
               "ciphertext_b64": "GE6kNMYWWep/TSJ4WBM9JOSjFqDGO0JrS36fExcJottl6xeuq8nz8EqagiqHhNWa6OfWBc2lhSGbP9lsMUVDoGYKJ7/GBTg5kNP7FaJpNk1S/luM4LlxLZM5Ob66/qrDNkzmiqUazEy2b6EfyDE1XO8gq0zt7ECve1ag/9Cz1H4Mdyk="}
        self.assertEqual(bk.import_key_backup(env, PASS)["secret"], SEED)
        with self.assertRaises(bk.BackupError):
            bk.import_key_backup(env, "wrong passphrase here")

    def test_random_salt_nonce_make_distinct_envelopes(self):
        self.assertNotEqual(make_envelope()["ciphertext_b64"],
                            make_envelope()["ciphertext_b64"])


class TestBundle(unittest.TestCase):
    def test_bundle_roundtrip_and_car_hash_check(self):
        car = make_car()
        bundle = bk.create_backup_bundle(
            car=car, pin_manifest=bk.export_pin_manifest([CID_A]),
            key_envelope=make_envelope(), created_at=7)
        self.assertEqual(bk.verify_backup_bundle(bundle, car=car),
                         {"ok": True, "artifacts": ["car", "key", "pins"]})
        with self.assertRaises(bk.BackupError):       # wrong CAR bytes
            bk.verify_backup_bundle(bundle, car=bk.export_car(
                {CID_B: BLOCK_B}, [CID_B]))

    def test_bundle_rejects_empty_tampered_wrong_kind(self):
        with self.assertRaises(bk.BackupError):
            bk.create_backup_bundle()
        bundle = bk.create_backup_bundle(pin_manifest=bk.export_pin_manifest([CID_A]))
        tampered = json.loads(json.dumps(bundle))
        tampered["artifacts"]["pins"]["pins"] = []
        for bad in [tampered, {**bundle, "kind": "x"}, "{nope"]:
            with self.assertRaises(bk.BackupError):
                bk.verify_backup_bundle(bad)


class TestCli(unittest.TestCase):
    def test_car_and_key_cli_roundtrip_no_secret_echoed(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "evidence.bin")
            with open(src, "wb") as f:
                f.write(BLOCK_A)
            car_path = os.path.join(tmp, "out.car")
            self.assertEqual(bk.main(["car-export", car_path, CID_A, src]), 0)
            extract = os.path.join(tmp, "blocks")
            self.assertEqual(bk.main(["car-import", car_path,
                                      "--extract", extract]), 0)
            with open(os.path.join(extract, CID_A), "rb") as f:
                self.assertEqual(f.read(), BLOCK_A)

            seed_path, env_path = (os.path.join(tmp, n) for n in
                                   ("seed.bin", "key.json"))
            with open(seed_path, "wb") as f:
                f.write(SEED)
            os.environ["BACKUP_PASSPHRASE"] = PASS
            try:
                # CLI uses the production 600k iterations.
                self.assertEqual(bk.main(["key-export", "--name", "escrow-ipns",
                                          "--seed-file", seed_path, env_path]), 0)
                out = os.path.join(tmp, "restored.bin")
                self.assertEqual(bk.main(["key-import", env_path, out]), 0)
                with open(out, "rb") as f:
                    self.assertEqual(f.read(), SEED)
                self.assertEqual(stat.S_IMODE(os.stat(out).st_mode), 0o600)
                # Refuses overwrite; wrong passphrase exits 2, writes nothing.
                self.assertEqual(bk.main(["key-import", env_path, out]), 2)
                os.environ["BACKUP_PASSPHRASE"] = "wrong passphrase here"
                out2 = os.path.join(tmp, "restored2.bin")
                self.assertEqual(bk.main(["key-import", env_path, out2]), 2)
                self.assertFalse(os.path.exists(out2))
            finally:
                del os.environ["BACKUP_PASSPHRASE"]

    def test_cli_tampered_car_exits_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "bad.car")
            car = bytearray(make_car()); car[-1] ^= 1
            with open(path, "wb") as f:
                f.write(car)
            self.assertEqual(bk.main(["car-import", path]), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
