import hashlib, pathlib, sys
sys.path.insert(0, "demo")
from ipfs_evidence import cidv1_raw, parse_cid, evidence_manifest, verify, pin, GATEWAYS

def test_cid_format():
    cid = cidv1_raw(b"hello")
    assert cid.startswith("bafkrei") and cid == cid.lower()
def test_cid_deterministic():
    assert cidv1_raw(b"evidence") == cidv1_raw(b"evidence")
def test_cid_content_sensitive():
    assert cidv1_raw(b"evidence") != cidv1_raw(b"evidencf")
def test_cid_empty_input():
    assert parse_cid(cidv1_raw(b""))["digest_hex"] == hashlib.sha256(b"").hexdigest()
def test_cid_roundtrip_digest_matches_sha256():
    for data in [b"x", b"tracking-photo-bytes", bytes(range(256)) * 40]:
        assert parse_cid(cidv1_raw(data))["digest_hex"] == hashlib.sha256(data).hexdigest()
def test_cid_fields():
    p = parse_cid(cidv1_raw(b"x"))
    assert p["version"] == 1 and p["codec"] == 0x55 and p["hash_fn"] == 0x12
def test_parse_rejects_garbage():
    for bad in ["", "QmNotBase32CidV1", "b!!!"]:
        try: parse_cid(bad); assert False, bad
        except Exception: pass
def test_manifest_binds_contract_hash_to_cid():
    m = evidence_manifest(b"parcel photo", "milestone-0")
    assert m["sha256"] in m["contract_arg"] and m["bytes"] == 12
    assert parse_cid(m["cid"])["digest_hex"] == m["sha256"]
def test_manifest_gateway_fallbacks():
    m = evidence_manifest(b"x")
    assert len(m["gateways"]) == len(GATEWAYS) >= 3
    assert all(g.endswith(m["cid"]) and g.startswith("https://") for g in m["gateways"])
def test_verify_accepts_original_rejects_tamper():
    m = evidence_manifest(b"original")
    assert verify(b"original", m) and not verify(b"tampered", m)
def test_pin_without_node_fails_honestly():
    r = pin(b"x", api="http://127.0.0.1:59999", timeout=1.0)
    assert r["pinned"] is False and "pinner" in r["note"]
def test_docs_ipfs_section_honest():
    docs = pathlib.Path("docs/index.html").read_text()
    assert "IPFS" in docs and "pin" in docs.lower()
    assert "availability is not guaranteed" in docs.lower() or "not guaranteed" in docs.lower()

# --- pin() chunker / CID-comparison regression tests (fake Kubo API) ---
import json
from unittest import mock
import ipfs_evidence
from ipfs_evidence import MAX_SINGLE_RAW_BLOCK

class _FakeResp:
    def __init__(self, payload): self._b = json.dumps(payload).encode()
    def read(self): return self._b
    def __enter__(self): return self
    def __exit__(self, *a): return False

def _fake_kubo(returned_hash, captured):
    def fake_urlopen(req, timeout=None):
        captured["url"] = req.full_url
        captured["body"] = req.data
        return _FakeResp({"Hash": returned_hash})
    return mock.patch.object(ipfs_evidence.urllib.request, "urlopen", fake_urlopen)

def test_pin_forces_1mib_chunker_for_payload_over_256kib():
    # Regression: Kubo's default 256 KiB chunker minted a DAG CID != the
    # manifest CID for the 823,394-byte demo video.
    data = b"d" * 823394
    captured = {}
    with _fake_kubo(cidv1_raw(data), captured):
        r = pin(data, api="http://127.0.0.1:5001")
    assert "chunker=size-1048576" in captured["url"]
    assert "cid-version=1" in captured["url"] and "raw-leaves=true" in captured["url"]
    assert r["pinned"] is True and r["cid_match"] is True
    assert r["node_cid"] == r["expected_cid"] == cidv1_raw(data)

def test_pin_node_cid_mismatch_is_not_success():
    # Negative control: node returns some other (e.g. chunked DAG) CID.
    data = b"e" * 300000
    captured = {}
    with _fake_kubo(cidv1_raw(b"different content"), captured):
        r = pin(data, api="http://127.0.0.1:5001")
    assert r["pinned"] is False and r["cid_match"] is False
    assert r["error"] == "NodeCidMismatch"
    assert r["expected_cid"] == cidv1_raw(data) and r["node_cid"] != r["expected_cid"]

def test_pin_missing_node_hash_is_not_success():
    captured = {}
    with _fake_kubo(None, captured):
        r = pin(b"small", api="http://127.0.0.1:5001")
    assert r["pinned"] is False and r["cid_match"] is False

def test_pin_over_1mib_refused_without_network():
    def boom(req, timeout=None): raise AssertionError("network must not be called")
    with mock.patch.object(ipfs_evidence.urllib.request, "urlopen", boom):
        r = pin(b"x" * (MAX_SINGLE_RAW_BLOCK + 1), api="http://127.0.0.1:5001")
    assert r["pinned"] is False
    assert r["error"] == "PayloadTooLargeForSingleRawBlock"

def test_pin_exactly_1mib_allowed():
    data = b"y" * MAX_SINGLE_RAW_BLOCK
    captured = {}
    with _fake_kubo(cidv1_raw(data), captured):
        r = pin(data, api="http://127.0.0.1:5001")
    assert r["pinned"] is True and "chunker=size-1048576" in captured["url"]

def test_pinned_demo_cid_digest_matches_manifest():
    # Previous cut pinned on Kubo 2026-12-29 (823,394 bytes).
    prev = "bafkreifdknjy2vjfg2rch3ccpyravwxysp5jr4qyzaunyanrotooaxyg6q"
    assert parse_cid(prev)["digest_hex"] == \
        "a353538d552536a223ec427e220adaf893fa98f218c828dc01b174dce05f06f4"
    manifest = json.loads(pathlib.Path(
        "docs/stellar-demo-evidence-manifest.json").read_text())
    assert manifest["previous_pinned"]["cid"] == prev
    assert manifest["previous_pinned"]["bytes"] == 823394
    # Manifest top level must describe the CURRENT (narrated) demo.mp4,
    # pinned recursive on two Kubo nodes (chunked UnixFS CID) with
    # IPNS/DNSLink resolving to it. The on-chain
    # attestation binding + gateway verification belong to the previous
    # silent cut and must stay labeled as such.
    data = pathlib.Path("demo.mp4").read_bytes()
    assert manifest["bytes"] == len(data)
    assert manifest["sha256"] == hashlib.sha256(data).hexdigest()
    assert parse_cid(manifest["cid"])["digest_hex"] == manifest["sha256"]
    assert manifest["unixfs_cid"] == \
        "bafybeigzy7zj6bqttz4uzhsd4ymdte2h45cbwdi7wyzjxeey3nvokzmcle"
    assert "PINNED" in manifest["pin_status"]
    assert manifest["ipns"].startswith("k51qzi5")
    prev_cut = manifest["previous_bound_cut"]
    assert prev_cut["sha256"] != manifest["sha256"]
    assert parse_cid(prev_cut["cid"])["digest_hex"] == prev_cut["sha256"]
    assert "PINNED" in prev_cut["pin_status"]
    assert prev_cut["onchain_binding"]["tracking_hash"] == prev_cut["sha256"]
