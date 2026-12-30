import json, sys
sys.path.insert(0, "demo")
from ipfs_evidence import cidv1_raw
from ipfs_full import *

KEY = b"test-topic-key"

# --- DAG-CBOR / receipts ---
def test_cbor_roundtrip_scalars():
    for v in [0, 23, 24, 255, 65536, -1, -1000, "escrow", b"\x00\x01", True, False, None, [1, "a"], {"b": 1, "a": [2]}]:
        out, end = cbor_decode(cbor_encode(v))
        assert out == v and end == len(cbor_encode(v))

def test_cbor_canonical_key_order():
    assert cbor_encode({"b": 1, "a": 2}) == cbor_encode({"a": 2, "b": 1})

def test_cbor_rejects_float_and_trailing():
    try: cbor_encode(1.5); assert False
    except TypeError: pass
    r = verify_receipt(cbor_encode({"x": 1}) + b"\x00",
                       cidv1(CODEC_DAG_CBOR, cbor_encode({"x": 1}) + b"\x00"))
    assert r["ok"] is False

def test_receipt_links_evidence_and_prev():
    ev = cidv1_raw(b"photo")
    r1 = receipt_node(7, 0, ev, "ab" * 32, "Delivered", ts=1)
    r2 = receipt_node(7, 0, ev, "cd" * 32, "Released", prev_receipt_cid=r1["cid"], ts=2)
    v = verify_receipt(r2["bytes"], r2["cid"])
    assert v["ok"] and v["node"]["evidence"].cid == ev
    assert v["node"]["prev"].cid == r1["cid"]
    assert parse_cid(r1["cid"])["codec"] == CODEC_DAG_CBOR

def test_receipt_tamper_rejected():
    r = receipt_node(7, 0, cidv1_raw(b"photo"), "ab" * 32, "Delivered", ts=1)
    bad = bytearray(r["bytes"]); bad[-1] ^= 1
    assert verify_receipt(bytes(bad), r["cid"])["ok"] is False

def test_receipt_chain_ok_and_broken():
    ev = cidv1_raw(b"photo")
    r1 = receipt_node(7, 0, ev, "ab" * 32, "Delivered", ts=1)
    r2 = receipt_node(7, 1, ev, "cd" * 32, "Released", prev_receipt_cid=r1["cid"], ts=2)
    assert receipt_chain([(r1["cid"], r1["bytes"]), (r2["cid"], r2["bytes"])])["ok"]
    assert receipt_chain([(r2["cid"], r2["bytes"]), (r1["cid"], r1["bytes"])])["ok"] is False

# --- CAR ---
def test_car_roundtrip_evidence_receipt():
    ev = b"parcel photo bytes"
    r = receipt_node(7, 0, cidv1_raw(ev), "ab" * 32, "Delivered", ts=1)
    v = car_verify(evidence_car(ev, r))
    assert v["ok"] and v["roots"] == [r["cid"]] and len(v["blocks"]) == 2

def test_car_tamper_and_truncation_rejected():
    ev = b"parcel photo bytes"
    r = receipt_node(7, 0, cidv1_raw(ev), "ab" * 32, "Delivered", ts=1)
    car = bytearray(evidence_car(ev, r)); car[-1] ^= 1
    assert car_verify(bytes(car))["ok"] is False
    assert car_verify(evidence_car(ev, r)[:-3])["ok"] is False
    assert car_verify(b"")["ok"] is False

def test_car_export_refuses_mismatched_block():
    try: car_export([(cidv1_raw(b"a"), b"b")], [cidv1_raw(b"a")]); assert False
    except ValueError: pass

def test_car_missing_root_flagged():
    ev = b"x"
    car = car_export([(cidv1_raw(ev), ev)], [cidv1_raw(b"other")])
    v = car_verify(car)
    assert v["ok"] is False and v["error"] == "RootBlockMissing"

# --- events / gossipsub ---
def test_event_envelope_verify_and_topic():
    env = event_envelope(7, "delivery", {"cid": cidv1_raw(b"p")}, seq=3, key=KEY, ts=1)
    assert env["topic"] == "copper-escrow/7/delivery"
    assert verify_event(env, KEY, last_seq=2)["ok"]

def test_event_replay_wrong_key_tamper_rejected():
    env = event_envelope(7, "dispute", {"reason": "damaged"}, seq=3, key=KEY, ts=1)
    assert verify_event(env, KEY, last_seq=3)["error"] == "ReplayOrStaleSeq"
    assert verify_event(env, b"wrong", last_seq=0)["error"] == "BadSignature"
    env2 = dict(env, payload={"reason": "forged"})
    assert verify_event(env2, KEY, last_seq=0)["ok"] is False

def test_event_bad_kind_and_topic_rejected():
    try: event_envelope(7, "spam", {}, 1, KEY); assert False
    except ValueError: pass
    env = event_envelope(7, "delivery", {}, 1, KEY, ts=1)
    env["topic"] = "copper-escrow/8/delivery"
    assert verify_event(env, KEY)["error"] == "TopicMismatch"

def test_gossipsub_config_router():
    assert gossipsub_config()["Pubsub"]["Router"] == "gossipsub"
    assert "ed25519" in gossipsub_config()["topic_validator"]

# --- ed25519 (RFC 8032, pure python) ---
# RFC 8032 section 7.1 TEST 1: interop pin, not self-consistency only.
RFC_SEED = bytes.fromhex(
    "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
RFC_PUB = bytes.fromhex(
    "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
RFC_SIG_EMPTY = bytes.fromhex(
    "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
    "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b")

def test_ed25519_rfc8032_vector():
    assert ed25519_public_key(RFC_SEED) == RFC_PUB
    assert ed25519_sign(RFC_SEED, b"") == RFC_SIG_EMPTY
    assert ed25519_verify(RFC_PUB, b"", RFC_SIG_EMPTY) is True

def test_ed25519_keygen_deterministic_and_random():
    kp = ed25519_keygen(RFC_SEED)
    assert kp["seed"] == RFC_SEED and kp["public_key"] == RFC_PUB
    a, b = ed25519_keygen(), ed25519_keygen()
    assert len(a["seed"]) == 32 and len(a["public_key"]) == 32
    assert a["seed"] != b["seed"] and a["public_key"] != b["public_key"]
    assert ed25519_public_key(a["seed"]) == a["public_key"]
    for bad in [b"short", b"x" * 33, "not-bytes"]:
        try: ed25519_keygen(bad); assert False, bad
        except (ValueError, TypeError): pass

def test_ed25519_sign_verify_roundtrip_and_determinism():
    kp = ed25519_keygen(b"\x01" * 32)
    sig = ed25519_sign(kp["seed"], b"delivery evidence")
    assert len(sig) == 64
    assert sig == ed25519_sign(kp["seed"], b"delivery evidence")
    assert ed25519_verify(kp["public_key"], b"delivery evidence", sig) is True

def test_ed25519_verify_rejects_tamper_wrong_key_malleable():
    kp, other = ed25519_keygen(b"\x01" * 32), ed25519_keygen(b"\x02" * 32)
    sig = ed25519_sign(kp["seed"], b"msg")
    assert ed25519_verify(kp["public_key"], b"msg!", sig) is False
    assert ed25519_verify(other["public_key"], b"msg", sig) is False
    flipped = bytearray(sig); flipped[10] ^= 1
    assert ed25519_verify(kp["public_key"], b"msg", bytes(flipped)) is False
    # S + L malleability: same equation, must still reject.
    s = int.from_bytes(sig[32:], "little")
    malleable = sig[:32] + (s + 2**252 + 27742317777372353535851937790883648493) \
        .to_bytes(32, "little")
    assert ed25519_verify(kp["public_key"], b"msg", malleable) is False
    # Identity pubkey (small order) can never verify, even self-signed shape.
    assert ed25519_verify(b"\x01" + b"\x00" * 31, b"msg", sig) is False

def test_ed25519_verify_malformed_never_raises():
    kp = ed25519_keygen(b"\x03" * 32)
    sig = ed25519_sign(kp["seed"], b"m")
    for pub, s in [(b"", sig), (kp["public_key"], b""),
                   (b"\xff" * 32, sig), (kp["public_key"], b"\xff" * 64),
                   (None, sig), (kp["public_key"], None)]:
        assert ed25519_verify(pub, b"m", s) is False

def test_event_envelope_ed25519_pinned_verify():
    seller = ed25519_keygen(b"\x11" * 32)
    env = event_envelope_ed25519(7, "delivery", {"cid": cidv1_raw(b"p")},
                                 seq=3, seed=seller["seed"],
                                 signer="seller", ts=1)
    assert env["alg"] == "ed25519" and env["topic"] == "copper-escrow/7/delivery"
    assert env["pubkey"] == seller["public_key"].hex()
    assert len(bytes.fromhex(env["sig"])) == 64
    json.dumps(env)  # wire-serializable as published to gossipsub
    r = verify_event_ed25519(env, seller["public_key"], last_seq=2)
    assert r["ok"] and r["pinned"] is True and r["signer"] == "seller"
    # Hex form of the pinned key accepted too.
    assert verify_event_ed25519(env, seller["public_key"].hex(), 2)["ok"]

def test_event_ed25519_tamper_replay_wrong_signer_rejected():
    seller, attacker = ed25519_keygen(b"\x11" * 32), ed25519_keygen(b"\x22" * 32)
    env = event_envelope_ed25519(7, "dispute", {"reason": "damaged"},
                                 seq=3, seed=seller["seed"], signer="seller", ts=1)
    assert verify_event_ed25519(env, seller["public_key"], 3)["error"] \
        == "ReplayOrStaleSeq"
    assert verify_event_ed25519(env, attacker["public_key"], 0)["error"] \
        == "WrongSigner"
    for mutate in [lambda e: e.update(payload={"reason": "forged"}),
                   lambda e: e.update(seq=99),
                   lambda e: e.update(signer="buyer"),
                   lambda e: e.update(escrow_id=8),
                   lambda e: e.update(ts=2)]:
        bad = dict(env); mutate(bad)
        assert verify_event_ed25519(bad, seller["public_key"], 0)["ok"] is False
    bad_topic = dict(env, topic="copper-escrow/7/delivery")
    assert verify_event_ed25519(bad_topic, seller["public_key"], 0)["error"] \
        == "TopicMismatch"
    # Attacker re-signs with own key and swaps pubkey: pinned verify rejects;
    # unpinned accepts but is labeled pinned=False (not party authentication).
    forged = event_envelope_ed25519(7, "dispute", {"reason": "damaged"},
                                    seq=4, seed=attacker["seed"],
                                    signer="seller", ts=1)
    assert verify_event_ed25519(forged, seller["public_key"], 0)["error"] \
        == "WrongSigner"
    r = verify_event_ed25519(forged, None, 0)
    assert r["ok"] and r["pinned"] is False

def test_event_ed25519_bad_kind_signer_and_malformed():
    kp = ed25519_keygen(b"\x33" * 32)
    try: event_envelope_ed25519(7, "spam", {}, 1, kp["seed"]); assert False
    except ValueError: pass
    try: event_envelope_ed25519(7, "delivery", {}, 1, kp["seed"], signer=7)
    except ValueError: pass
    else: assert False
    env = event_envelope_ed25519(7, "delivery", {}, 1, kp["seed"], ts=1)
    for bad in [dict(env, sig="zz"), dict(env, sig="ab"),
                dict(env, pubkey="zz"), {k: v for k, v in env.items()
                                         if k != "payload"},
                dict(env, seq="1"), dict(env, alg="hmac-sha256")]:
        assert verify_event_ed25519(bad, kp["public_key"], 0)["ok"] is False

def test_hmac_legacy_labeled_and_unlabeled_still_verify():
    env = event_envelope(7, "delivery", {}, 1, KEY, ts=1)
    assert env["alg"] == "hmac-sha256" and verify_event(env, KEY)["ok"]
    legacy = {k: v for k, v in env.items() if k != "alg"}  # pre-label wire
    assert verify_event(legacy, KEY)["ok"]
    assert verify_event(dict(env, alg="ed25519"), KEY)["error"] == "BadAlg"
    assert verify_event({"kind": "delivery"}, KEY)["ok"] is False

def test_verify_event_any_dispatch_fails_closed():
    kp = ed25519_keygen(b"\x44" * 32)
    ed = event_envelope_ed25519(7, "approve", {}, 1, kp["seed"], ts=1)
    hm = event_envelope(7, "approve", {}, 1, KEY, ts=1)
    assert verify_event_any(ed, expected_pubkey=kp["public_key"])["ok"]
    assert verify_event_any(hm, hmac_key=KEY)["ok"]
    # No downgrade/cross-path: ed envelope with only an HMAC key, HMAC
    # envelope with no key, and unknown alg all fail closed.
    assert verify_event_any(ed, hmac_key=KEY)["error"] \
        == "MissingPinnedPubkey"
    assert verify_event_any(hm)["error"] == "MissingHmacKey"
    assert verify_event_any(dict(hm, alg="none"), hmac_key=KEY)["error"] \
        == "BadAlg"
    assert verify_event_any(ed, expected_pubkey=kp["public_key"],
                            last_seq=1)["error"] == "ReplayOrStaleSeq"

# --- gateway / dnslink / mfs ---
def test_gateway_urls_subdomain_and_trustless():
    cid = cidv1_raw(b"x"); u = gateway_urls(cid)
    assert u["subdomain"] == f"https://{cid}.ipfs.escrow.copperconsulting.xyz/"
    assert u["trustless_car"].endswith("?format=car")
    assert len(u["public_fallbacks"]) == 2

def test_dnslink_txt():
    cid = cidv1_raw(b"x")
    assert dnslink_txt(cid)["value"] == f"dnslink=/ipfs/{cid}"
    assert dnslink_txt("/ipns/k51example")["name"] == "_dnslink.escrow.copperconsulting.xyz"

def test_mfs_path_versioned_and_safe():
    assert mfs_path(7, 2, "photo.jpg") == "/escrow/7/v2/photo.jpg"
    for bad in ["../etc", "a/b", "", ".."]:
        try: mfs_path(7, 1, bad); assert False, bad
        except ValueError: pass

# --- relay/autonat/reachability ---
def test_relay_autonat_config():
    c = relay_autonat_config()
    assert c["Swarm"]["RelayClient"]["Enabled"] is True
    assert c["AutoNAT"]["ServiceMode"] == "enabled"
    assert c["Routing"]["Type"] == "dhtclient"

def test_reachability_honest():
    r = reachability({"Addresses": ["/ip4/127.0.0.1/tcp/4001",
                                    "/ip4/1.2.3.4/tcp/4001/p2p-circuit"]},
                     {"Peers": [{}, {}]})
    assert r["reachable"] is False and r["via_relay_only"] is True and r["peer_count"] == 2
    r2 = reachability({"Addresses": ["/ip4/203.0.113.120/tcp/4001"]}, {"Peers": []})
    assert r2["reachable"] is True

# --- Kubo client (fake transport) ---
class FakeKubo:
    def __init__(self): self.calls = []
    def __call__(self, path, data, headers):
        self.calls.append(path)
        if "pubsub/pub" in path: return b"{}"
        if "block/get" in path or "/cat" in path or "dag/export" in path: return b"rawbytes"
        return json.dumps({"ok": path}).encode()

def test_kubo_client_paths():
    fake = FakeKubo(); node = Kubo("http://worker1:5001", transport=fake)
    cid = cidv1_raw(b"x")
    for call in [node.identify, node.swarm_peers, node.bitswap_stat,
                 node.bitswap_wantlist, node.repo_stat, node.pubsub_ls,
                 node.key_list]:
        assert call()["ok"]
    assert node.pin_add(cid)["ok"] and node.pin_ls(cid)["ok"]
    assert node.dht_provide(cid)["ok"] and node.dht_findprovs(cid)["ok"]
    assert node.name_publish(cid, "escrow")["ok"]
    assert node.mfs_write(mfs_path(7, 1, "photo"), b"bytes")["ok"]
    assert node.block_get(cid)["bytes"] == b"rawbytes"
    joined = " ".join(fake.calls)
    for frag in ["/id", "swarm/peers", "bitswap/stat", "bitswap/wantlist",
                 "pin/add", "routing/provide", "routing/findprovs",
                 "name/publish", "files/write"]:
        assert frag in joined, frag

def test_kubo_unreachable_honest_failure():
    node = Kubo("http://127.0.0.1:59999", timeout=1.0)
    r = node.identify()
    assert r["ok"] is False and "not proven live" in r["note"]

def test_replicate_pin_quorum():
    cid = cidv1_raw(b"x")
    def factory(api):
        if "worker2" in api:
            def dead(path, data, headers): raise ConnectionError("down")
            return dead
        return FakeKubo()
    r = replicate_pin(cid, ["http://worker1:5001", "http://worker2:5001"],
                      quorum=2, transport_factory=factory)
    assert r["verified_copies"] == 1 and r["quorum_met"] is False
    r2 = replicate_pin(cid, ["http://worker1:5001", "http://worker2:5001"],
                       quorum=1, transport_factory=factory)
    assert r2["quorum_met"] is True

def test_publish_event_uses_topic():
    fake = FakeKubo(); node = Kubo(transport=fake)
    env = event_envelope(7, "delivery", {}, 1, KEY, ts=1)
    assert publish_event(node, env)["ok"]
    assert "pubsub/pub" in fake.calls[-1] and "copper-escrow" in fake.calls[-1]
