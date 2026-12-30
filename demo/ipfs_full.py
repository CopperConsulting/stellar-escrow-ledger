#!/usr/bin/env python3
"""Full IPFS/Kubo/libp2p feature surface for Stellar Escrow Ledger.

Scope (honest): a dependency-free client + pure-Python IPLD/CAR layer over
a Kubo node's HTTP API. Every network feature is node-dependent: without a
reachable Kubo node (worker-1 ipfs-kubo, API loopback there) calls return
{"ok": False, "error": ...} -- never a fabricated success. Pure functions
(CAR export/verify, DAG-CBOR receipts, event envelopes, gateway/DNSLink
URLs, MFS paths, topic names, relay/AutoNAT/gossipsub config) work and are
tested offline.

Feature map (owner, Dec 29: full feature set, not subset):
  content addressing  CIDv1 raw/dag-cbor (ipfs_evidence + receipts here)
  UnixFS              add (chunked, any size via node) / cat / ls
  blocks + Bitswap    block put/get/stat, bitswap stat/wantlist
  IPLD DAG            dag-cbor receipt chain linking evidence CID+tx hash
  CAR                 CARv1 export + verify (trustless-gateway evidence)
  pinning             pin add/ls/rm, multi-node replication + quorum report
  MFS                 versioned /escrow/<id>/v<n>/ evidence tree
  IPNS + DNSLink      key gen/list, name publish/resolve, _dnslink TXT
  pubsub/gossipsub    delivery/dispute event topics, per-party ed25519
                      signed envelopes (pure-Python RFC 8032; legacy HMAC
                      envelopes still verify, labeled hmac-sha256),
                      topic validator rules, peer-scoring config
  DHT                 routing provide / findprovs / findpeer, dht query
  libp2p identify     id: peer id, agent version, protocols, listen addrs
  swarm               peers / connect / addrs
  relay + AutoNAT     circuit-relay v2 + autonat config generation,
                      reachability check from id/swarm state
  gateway             path + subdomain gateway URLs, trustless CAR fetch URL
  repo                stat / gc (gc is explicit, never automatic)
Browser side (Helia + js-libp2p in Vue) lives in frontend/helia/.
No mainnet, no submit: this module moves evidence bytes only.
"""
import base64, hashlib, hmac, json, os, time, urllib.parse, urllib.request

from ipfs_evidence import cidv1_raw, parse_cid

# ---------------------------------------------------------------- varint/CID
def _varint(n):
    out = bytearray()
    while True:
        b = n & 0x7F; n >>= 7
        if n: out.append(b | 0x80)
        else: out.append(b); return bytes(out)

def _read_varint(buf, i):
    shift = result = 0
    while True:
        if i >= len(buf): raise ValueError("truncated varint")
        b = buf[i]; i += 1; result |= (b & 0x7F) << shift
        if not b & 0x80: return result, i
        shift += 7
        if shift > 63: raise ValueError("varint too long")

CODEC_RAW, CODEC_DAG_CBOR, CODEC_DAG_PB = 0x55, 0x71, 0x70

def cid_bytes(cid: str) -> bytes:
    if not cid.startswith("b"): raise ValueError("only base32 CIDv1 supported")
    return base64.b32decode(cid[1:].upper() + "=" * (-len(cid[1:]) % 8))

def cid_from_bytes(raw: bytes) -> str:
    return "b" + base64.b32encode(raw).decode().lower().rstrip("=")

def cidv1(codec: int, data: bytes) -> str:
    digest = hashlib.sha256(data).digest()
    return cid_from_bytes(_varint(1) + _varint(codec) + _varint(0x12)
                          + _varint(len(digest)) + digest)

# ---------------------------------------------------------------- DAG-CBOR
# Minimal canonical CBOR for receipt nodes: int, str, bytes, bool, None,
# list, dict(str keys sorted), CID link (tag 42, 0x00-prefixed CID bytes).
def cbor_encode(v) -> bytes:
    if v is None: return b"\xf6"
    if v is True: return b"\xf5"
    if v is False: return b"\xf4"
    if isinstance(v, CidLink):
        payload = b"\x00" + cid_bytes(v.cid)
        return b"\xd8\x2a" + _cbor_head(2, len(payload)) + payload
    if isinstance(v, int):
        return _cbor_head(0, v) if v >= 0 else _cbor_head(1, -1 - v)
    if isinstance(v, bytes): return _cbor_head(2, len(v)) + v
    if isinstance(v, str):
        b = v.encode(); return _cbor_head(3, len(b)) + b
    if isinstance(v, (list, tuple)):
        return _cbor_head(4, len(v)) + b"".join(cbor_encode(x) for x in v)
    if isinstance(v, dict):
        items = sorted(v.items(), key=lambda kv: cbor_encode(kv[0]))
        return _cbor_head(5, len(items)) + b"".join(
            cbor_encode(k) + cbor_encode(val) for k, val in items)
    raise TypeError(f"unsupported CBOR type {type(v).__name__}")

def _cbor_head(major, n):
    mt = major << 5
    if n < 24: return bytes([mt | n])
    if n < 256: return bytes([mt | 24, n])
    if n < 65536: return bytes([mt | 25]) + n.to_bytes(2, "big")
    if n < 2**32: return bytes([mt | 26]) + n.to_bytes(4, "big")
    return bytes([mt | 27]) + n.to_bytes(8, "big")

class CidLink:
    def __init__(self, cid): parse_cid(cid); self.cid = cid
    def __eq__(self, other): return isinstance(other, CidLink) and other.cid == self.cid
    def __repr__(self): return f"CidLink({self.cid})"

def cbor_decode(buf, i=0):
    if i >= len(buf): raise ValueError("truncated CBOR")
    first = buf[i]; i += 1; major, ai = first >> 5, first & 0x1F
    if major == 7:
        if ai == 20: return False, i
        if ai == 21: return True, i
        if ai == 22: return None, i
        raise ValueError(f"unsupported CBOR simple {ai}")
    if ai < 24: n = ai
    elif ai == 24: n = buf[i]; i += 1
    elif ai == 25: n = int.from_bytes(buf[i:i+2], "big"); i += 2
    elif ai == 26: n = int.from_bytes(buf[i:i+4], "big"); i += 4
    elif ai == 27: n = int.from_bytes(buf[i:i+8], "big"); i += 8
    elif major == 7 and ai == 20: return False, i
    elif major == 7 and ai == 21: return True, i
    elif major == 7 and ai == 22: return None, i
    else: raise ValueError(f"unsupported CBOR ai={ai} major={major}")
    if major == 0: return n, i
    if major == 1: return -1 - n, i
    if major == 2: return buf[i:i+n], i + n
    if major == 3: return buf[i:i+n].decode(), i + n
    if major == 4:
        out = []
        for _ in range(n):
            v, i = cbor_decode(buf, i); out.append(v)
        return out, i
    if major == 5:
        out = {}
        for _ in range(n):
            k, i = cbor_decode(buf, i); v, i = cbor_decode(buf, i); out[k] = v
        return out, i
    if major == 6:
        if n != 42: raise ValueError(f"unsupported CBOR tag {n}")
        payload, i = cbor_decode(buf, i)
        if not payload or payload[0] != 0: raise ValueError("bad CID link prefix")
        return CidLink(cid_from_bytes(payload[1:])), i
    raise ValueError(f"unsupported CBOR major {major}")

# ---------------------------------------------------------------- receipts
def receipt_node(escrow_id, milestone, evidence_cid, tx_hash, state,
                 prev_receipt_cid=None, ts=None):
    """IPLD DAG receipt: links evidence CID + previous receipt (hash chain)."""
    node = {"escrow_id": int(escrow_id), "milestone": int(milestone),
            "evidence": CidLink(evidence_cid), "tx_hash": tx_hash,
            "state": state, "ts": int(ts if ts is not None else time.time()),
            "prev": CidLink(prev_receipt_cid) if prev_receipt_cid else None}
    encoded = cbor_encode(node)
    return {"cid": cidv1(CODEC_DAG_CBOR, encoded), "bytes": encoded, "node": node}

def verify_receipt(encoded: bytes, expected_cid: str) -> dict:
    if cidv1(CODEC_DAG_CBOR, encoded) != expected_cid:
        return {"ok": False, "error": "ReceiptCidMismatch"}
    node, end = cbor_decode(encoded)
    if end != len(encoded): return {"ok": False, "error": "TrailingBytes"}
    return {"ok": True, "node": node}

def receipt_chain(receipts):
    """Verify prev-link chain order; receipts = [(cid, encoded), ...]."""
    prev = None
    for cid, encoded in receipts:
        r = verify_receipt(encoded, cid)
        if not r["ok"]: return r
        link = r["node"].get("prev")
        if (link.cid if link else None) != prev:
            return {"ok": False, "error": "ChainLinkMismatch", "at": cid}
        prev = cid
    return {"ok": True, "head": prev, "length": len(receipts)}

# ---------------------------------------------------------------- CARv1
def car_export(blocks, roots):
    """blocks: [(cid, bytes)]; roots: [cid]. Returns CARv1 bytes."""
    header = cbor_encode({"roots": [CidLink(r) for r in roots], "version": 1})
    out = _varint(len(header)) + header
    for cid, data in blocks:
        if cidv1(parse_cid(cid)["codec"], data) != cid:
            raise ValueError(f"block bytes do not hash to {cid}")
        section = cid_bytes(cid) + data
        out += _varint(len(section)) + section
    return out

def car_verify(car: bytes) -> dict:
    try:
        hlen, i = _read_varint(car, 0)
        header, end = cbor_decode(car[i:i+hlen])
        if end != hlen or header.get("version") != 1:
            return {"ok": False, "error": "BadCarHeader"}
        roots = [r.cid for r in header["roots"]]
        i += hlen; blocks = []
        while i < len(car):
            slen, i = _read_varint(car, i)
            section = car[i:i+slen]
            if len(section) != slen: return {"ok": False, "error": "TruncatedSection"}
            # CID: version, codec, hashfn, hashlen, digest
            _, j = _read_varint(section, 0); codec, j = _read_varint(section, j)
            _, j = _read_varint(section, j); hlen2, j = _read_varint(section, j)
            cid = cid_from_bytes(section[:j+hlen2]); data = section[j+hlen2:]
            if cidv1(codec, data) != cid:
                return {"ok": False, "error": "BlockHashMismatch", "cid": cid}
            blocks.append((cid, data)); i += slen
        missing = [r for r in roots if r not in {c for c, _ in blocks}]
        return {"ok": not missing, "roots": roots, "blocks": blocks,
                "error": "RootBlockMissing" if missing else None}
    except Exception as e:
        return {"ok": False, "error": type(e).__name__}

def evidence_car(evidence: bytes, receipt: dict) -> bytes:
    """One CAR carrying evidence block + DAG receipt root."""
    return car_export([(cidv1_raw(evidence), evidence),
                       (receipt["cid"], receipt["bytes"])], [receipt["cid"]])

# ---------------------------------------------------------------- events
EVENT_KINDS = {"delivery", "dispute", "approve", "refund", "milestone", "challenge"}
def escrow_topic(escrow_id, kind="events"):
    if kind not in EVENT_KINDS and kind != "events":
        raise ValueError(f"unknown topic kind {kind}")
    return f"copper-escrow/{int(escrow_id)}/{kind}"

# ------------------------------------------------- ed25519 (RFC 8032)
# Pure Python, no new dependency (cryptography/nacl absent in this env;
# checked Dec 29). Extended twisted-Edwards coordinates; signatures are
# standard RFC 8032 (test-vector pinned in tests/test_ipfs_full.py), so
# they verify under any conforming library. Not constant-time: fine for
# signing demo/testnet events, not a side-channel-hardened signer.
_ED_Q = 2**255 - 19
_ED_L = 2**252 + 27742317777372353535851937790883648493
_ED_D = (-121665 * pow(121666, _ED_Q - 2, _ED_Q)) % _ED_Q
_ED_I = pow(2, (_ED_Q - 1) // 4, _ED_Q)
_ED_IDENTITY = (0, 1, 1, 0)

def _ed_xrecover(y):
    xx = (y * y - 1) * pow(_ED_D * y * y + 1, _ED_Q - 2, _ED_Q) % _ED_Q
    x = pow(xx, (_ED_Q + 3) // 8, _ED_Q)
    if (x * x - xx) % _ED_Q != 0: x = x * _ED_I % _ED_Q
    if (x * x - xx) % _ED_Q != 0: raise ValueError("point not on curve")
    return x

_ED_BY = 4 * pow(5, _ED_Q - 2, _ED_Q) % _ED_Q
_ED_BX = _ed_xrecover(_ED_BY)
if _ED_BX & 1: _ED_BX = _ED_Q - _ED_BX
_ED_B = (_ED_BX, _ED_BY, 1, _ED_BX * _ED_BY % _ED_Q)

def _ed_add(P, Q):
    # Hisil et al. extended-coordinate addition, a = -1.
    A = (P[1] - P[0]) * (Q[1] - Q[0]) % _ED_Q
    B = (P[1] + P[0]) * (Q[1] + Q[0]) % _ED_Q
    C = 2 * _ED_D * P[3] * Q[3] % _ED_Q
    D = 2 * P[2] * Q[2] % _ED_Q
    E, F, G, H = B - A, D - C, D + C, B + A
    return (E * F % _ED_Q, G * H % _ED_Q, F * G % _ED_Q, E * H % _ED_Q)

def _ed_scalarmult(P, e):
    Q = _ED_IDENTITY
    while e > 0:
        if e & 1: Q = _ed_add(Q, P)
        P = _ed_add(P, P); e >>= 1
    return Q

def _ed_encode_point(P):
    zinv = pow(P[2], _ED_Q - 2, _ED_Q)
    x, y = P[0] * zinv % _ED_Q, P[1] * zinv % _ED_Q
    return (y | ((x & 1) << 255)).to_bytes(32, "little")

def _ed_decode_point(raw: bytes):
    if len(raw) != 32: raise ValueError("point must be 32 bytes")
    bits = int.from_bytes(raw, "little")
    y, sign = bits & (2**255 - 1), bits >> 255
    if y >= _ED_Q: raise ValueError("y out of range")
    x = _ed_xrecover(y)
    if x == 0 and sign: raise ValueError("invalid sign bit for x=0")
    if (x & 1) != sign: x = _ED_Q - x
    return (x, y, 1, x * y % _ED_Q)

def _ed_is_small_order(P):
    # Prime-order subgroup points are never killed by the cofactor 8;
    # identity/small-order points are (and would allow forgery as A or R).
    return _ed_encode_point(_ed_scalarmult(P, 8)) == _ed_encode_point(_ED_IDENTITY)

def _ed_clamped_scalar(seed: bytes):
    if not isinstance(seed, (bytes, bytearray)) or len(seed) != 32:
        raise ValueError("ed25519 seed must be 32 bytes")
    h = hashlib.sha512(bytes(seed)).digest()
    a = bytearray(h[:32]); a[0] &= 248; a[31] &= 63; a[31] |= 64
    return int.from_bytes(a, "little"), h

def ed25519_public_key(seed: bytes) -> bytes:
    a, _ = _ed_clamped_scalar(seed)
    return _ed_encode_point(_ed_scalarmult(_ED_B, a))

def ed25519_keygen(seed: bytes = None) -> dict:
    """Per-party keypair. seed defaults to os.urandom(32); keep it secret,
    publish public_key (pin it verifier-side -- see verify_event_ed25519)."""
    seed = os.urandom(32) if seed is None else bytes(seed)
    return {"seed": seed, "public_key": ed25519_public_key(seed)}

def ed25519_sign(seed: bytes, message: bytes) -> bytes:
    a, h = _ed_clamped_scalar(seed)
    pub = _ed_encode_point(_ed_scalarmult(_ED_B, a))
    r = int.from_bytes(hashlib.sha512(h[32:] + message).digest(), "little") % _ED_L
    r_enc = _ed_encode_point(_ed_scalarmult(_ED_B, r))
    k = int.from_bytes(hashlib.sha512(r_enc + pub + message).digest(), "little")
    s = (r + k * a) % _ED_L
    return r_enc + s.to_bytes(32, "little")

def ed25519_verify(public_key: bytes, message: bytes, signature: bytes) -> bool:
    """True iff signature is a valid RFC 8032 signature by public_key.
    Malformed keys/signatures return False, never raise."""
    try:
        if len(public_key) != 32 or len(signature) != 64: return False
        A = _ed_decode_point(bytes(public_key))
        R = _ed_decode_point(bytes(signature[:32]))
        s = int.from_bytes(signature[32:], "little")
        if s >= _ED_L: return False  # malleable S rejected
        if _ed_is_small_order(A) or _ed_is_small_order(R): return False
        k = int.from_bytes(hashlib.sha512(
            bytes(signature[:32]) + bytes(public_key) + message).digest(), "little")
        return _ed_encode_point(_ed_scalarmult(_ED_B, s)) == \
            _ed_encode_point(_ed_add(R, _ed_scalarmult(A, k)))
    except Exception:
        return False

# ------------------------------------------------- signed event envelopes
_EVENT_DOMAIN = b"copper-escrow-event-v1\x00"

def _event_canon(body) -> bytes:
    return _EVENT_DOMAIN + json.dumps(
        body, sort_keys=True, separators=(",", ":")).encode()

def event_envelope_ed25519(escrow_id, kind, payload, seq, seed: bytes,
                           signer=None, ts=None):
    """Per-party ed25519-signed gossipsub event. Envelope carries alg,
    signer label, pubkey and sig (hex); topic is inside the signed body.
    Verifiers MUST pin the expected pubkey (verify_event_ed25519
    expected_pubkey=) -- an unpinned envelope only proves whoever holds
    the matching seed signed it, not that they are the escrow party."""
    if kind not in EVENT_KINDS: raise ValueError(f"unknown event kind {kind}")
    if signer is not None and not isinstance(signer, str):
        raise ValueError("signer label must be a string or None")
    body = {"alg": "ed25519", "escrow_id": int(escrow_id), "kind": kind,
            "payload": payload, "seq": int(seq), "signer": signer,
            "topic": escrow_topic(escrow_id, kind),
            "ts": int(ts if ts is not None else time.time())}
    body["pubkey"] = ed25519_public_key(seed).hex()
    body["sig"] = ed25519_sign(seed, _event_canon(body)).hex()
    return body

def _pubkey_bytes(value):
    if isinstance(value, str): return bytes.fromhex(value)
    return bytes(value)

def verify_event_ed25519(env, expected_pubkey=None, last_seq=-1):
    """Verify an ed25519 envelope: kind/topic, seq > last_seq (replay),
    pinned signer key when expected_pubkey (bytes or hex) is given, and
    the signature over the canonical body. Result names pinned= so an
    unpinned accept is never mistaken for party authentication."""
    try:
        if env.get("alg") != "ed25519": return {"ok": False, "error": "BadAlg"}
        if env.get("kind") not in EVENT_KINDS: return {"ok": False, "error": "BadKind"}
        if env.get("topic") != escrow_topic(env["escrow_id"], env["kind"]):
            return {"ok": False, "error": "TopicMismatch"}
        if not isinstance(env.get("seq"), int) or env["seq"] <= last_seq:
            return {"ok": False, "error": "ReplayOrStaleSeq"}
        pub = _pubkey_bytes(env.get("pubkey", ""))
        if expected_pubkey is not None and \
                not hmac.compare_digest(pub, _pubkey_bytes(expected_pubkey)):
            return {"ok": False, "error": "WrongSigner"}
        body = {k: env[k] for k in ("alg", "escrow_id", "kind", "payload",
                                    "pubkey", "seq", "signer", "topic", "ts")}
        sig = bytes.fromhex(env.get("sig", ""))
        if not ed25519_verify(pub, _event_canon(body), sig):
            return {"ok": False, "error": "BadSignature"}
        return {"ok": True, "alg": "ed25519", "pubkey": pub.hex(),
                "signer": env.get("signer"), "pinned": expected_pubkey is not None}
    except Exception:
        return {"ok": False, "error": "MalformedEnvelope"}

def event_envelope(escrow_id, kind, payload, seq, key: bytes, ts=None):
    """LEGACY HMAC-signed gossipsub event (party-shared topic key), kept
    backward-compatible for existing envelopes/tests. Prefer
    event_envelope_ed25519: HMAC proves only shared-key possession, so
    any key holder can forge any party's event."""
    if kind not in EVENT_KINDS: raise ValueError(f"unknown event kind {kind}")
    body = {"escrow_id": int(escrow_id), "kind": kind, "payload": payload,
            "seq": int(seq), "ts": int(ts if ts is not None else time.time())}
    canon = json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
    body["sig"] = hmac.new(key, canon, hashlib.sha256).hexdigest()
    body["topic"] = escrow_topic(escrow_id, kind)
    body["alg"] = "hmac-sha256"
    return body

def verify_event(env, key: bytes, last_seq=-1):
    """Legacy HMAC verify. Envelopes predating the alg label (no alg
    field) still verify; an envelope labeled for another alg is refused
    here so ed25519 events cannot be downgraded into the HMAC path."""
    if env.get("alg", "hmac-sha256") != "hmac-sha256":
        return {"ok": False, "error": "BadAlg"}
    if env.get("kind") not in EVENT_KINDS: return {"ok": False, "error": "BadKind"}
    try:
        if env.get("topic") != escrow_topic(env["escrow_id"], env["kind"]):
            return {"ok": False, "error": "TopicMismatch"}
    except Exception:
        return {"ok": False, "error": "MalformedEnvelope"}
    if env.get("seq", -1) <= last_seq: return {"ok": False, "error": "ReplayOrStaleSeq"}
    try:
        body = {k: env[k] for k in ("escrow_id", "kind", "payload", "seq", "ts")}
    except KeyError:
        return {"ok": False, "error": "MalformedEnvelope"}
    canon = json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
    expect = hmac.new(key, canon, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expect, env.get("sig", "")):
        return {"ok": False, "error": "BadSignature"}
    return {"ok": True, "alg": "hmac-sha256"}

def verify_event_any(env, hmac_key=None, expected_pubkey=None, last_seq=-1):
    """Dispatch on the envelope alg label (unlabeled = legacy HMAC).
    Unknown alg, or the credential for the labeled alg not supplied,
    fails closed instead of trying the other path. Ed25519 here requires
    a pinned expected_pubkey: unpinned acceptance is only available via
    an explicit verify_event_ed25519(env, None) call, never by omission."""
    alg = env.get("alg", "hmac-sha256")
    if alg == "ed25519":
        if expected_pubkey is None:
            return {"ok": False, "error": "MissingPinnedPubkey"}
        return verify_event_ed25519(env, expected_pubkey, last_seq)
    if alg == "hmac-sha256":
        if hmac_key is None: return {"ok": False, "error": "MissingHmacKey"}
        return verify_event(env, hmac_key, last_seq)
    return {"ok": False, "error": "BadAlg"}

def gossipsub_config():
    """Kubo Pubsub config: gossipsub router + escrow topic validation note."""
    return {"Pubsub": {"Enabled": True, "Router": "gossipsub"},
            "topic_validator": "verify_event_any() per-party ed25519 "
                               "(pinned pubkey) + seq replay check before "
                               "acting; legacy HMAC only where labeled; "
                               "unsigned events dropped",
            "peer_scoring": "Kubo defaults; app-level: only accept events "
                            "whose evidence CID resolves and hash-matches "
                            "the on-chain deliver hash"}

# ---------------------------------------------------------------- gateway
def gateway_urls(cid, subdomain_host="escrow.copperconsulting.xyz"):
    return {"path": f"https://{subdomain_host}/ipfs/{cid}",
            "subdomain": f"https://{cid}.ipfs.{subdomain_host}/",
            "trustless_car": f"https://{subdomain_host}/ipfs/{cid}?format=car",
            "public_fallbacks": [f"https://ipfs.io/ipfs/{cid}",
                                 f"https://dweb.link/ipfs/{cid}"]}

def dnslink_txt(cid_or_ipns, host="escrow.copperconsulting.xyz"):
    target = cid_or_ipns if cid_or_ipns.startswith(("/ipfs/", "/ipns/")) \
        else f"/ipfs/{cid_or_ipns}"
    return {"name": f"_dnslink.{host}", "type": "TXT",
            "value": f"dnslink={target}"}

def mfs_path(escrow_id, version, name):
    if "/" in name or name in ("", ".", ".."): raise ValueError("bad MFS name")
    return f"/escrow/{int(escrow_id)}/v{int(version)}/{name}"

# ---------------------------------------------------------------- libp2p cfg
def relay_autonat_config():
    """Circuit-relay v2 client + AutoNAT + identify + DHT client config
    for a Kubo node behind NAT (worker nodes). Apply via `ipfs config`."""
    return {"Swarm": {"RelayClient": {"Enabled": True},
                      "Transports": {"Network": {"Websocket": True,
                                                 "QUIC": True, "TCP": True}}},
            "AutoNAT": {"ServiceMode": "enabled"},
            "Routing": {"Type": "dhtclient"},
            "identify": "libp2p identify runs by default; read via id API",
            "bitswap": "enabled by default; wantlist/stat via API",
            "note": "relay reservations need a public relay peer; AutoNAT "
                    "reachability is observed, not assumed"}

def reachability(id_result, swarm_peers_result):
    """Honest reachability from observed node state, never assumed."""
    addrs = (id_result or {}).get("Addresses") or []
    public = [a for a in addrs if "/ip4/127." not in a and "/ip4/10." not in a
              and "/ip4/192.168." not in a and "/p2p-circuit" not in a]
    relayed = [a for a in addrs if "/p2p-circuit" in a]
    peers = len((swarm_peers_result or {}).get("Peers") or [])
    return {"public_addrs": public, "relay_addrs": relayed, "peer_count": peers,
            "reachable": bool(public), "via_relay_only": bool(relayed and not public)}

# ---------------------------------------------------------------- Kubo client
class Kubo:
    """Thin Kubo HTTP API client. transport injectable for tests."""
    def __init__(self, api=None, timeout=10.0, transport=None):
        self.api = (api or os.environ.get("IPFS_API", "http://127.0.0.1:5001")).rstrip("/")
        self.timeout = timeout
        self._transport = transport or self._http

    def _http(self, path, data=None, headers=None):
        req = urllib.request.Request(self.api + path, data=data or b"",
                                     headers=headers or {}, method="POST")
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return r.read()

    def _call(self, path, data=None, headers=None, raw=False):
        try:
            out = self._transport(path, data, headers)
            if raw: return {"ok": True, "bytes": out}
            # pubsub sub / routing stream NDJSON; take last JSON line set
            lines = [ln for ln in out.decode().splitlines() if ln.strip()]
            parsed = [json.loads(ln) for ln in lines] if lines else [{}]
            return {"ok": True, "result": parsed[0] if len(parsed) == 1 else parsed}
        except Exception as e:
            return {"ok": False, "error": type(e).__name__, "api": self.api,
                    "note": "Kubo node unreachable; feature not proven live"}

    def _multipart(self, data: bytes, filename="evidence"):
        boundary = "----copperipfsfull"
        body = (f"--{boundary}\r\nContent-Disposition: form-data; "
                f"name=\"file\"; filename=\"{filename}\"\r\n"
                "Content-Type: application/octet-stream\r\n\r\n").encode() \
            + data + f"\r\n--{boundary}--\r\n".encode()
        return body, {"Content-Type": f"multipart/form-data; boundary={boundary}"}

    # identify / swarm / bitswap / repo
    def identify(self): return self._call("/api/v0/id")
    def swarm_peers(self): return self._call("/api/v0/swarm/peers")
    def swarm_connect(self, addr):
        return self._call(f"/api/v0/swarm/connect?arg={urllib.parse.quote(addr, safe='')}")
    def bitswap_stat(self): return self._call("/api/v0/bitswap/stat")
    def bitswap_wantlist(self): return self._call("/api/v0/bitswap/wantlist")
    def repo_stat(self): return self._call("/api/v0/repo/stat")
    def repo_gc(self): return self._call("/api/v0/repo/gc")  # explicit only

    # UnixFS / blocks / DAG
    def add_unixfs(self, data: bytes, pin=True):
        body, hdr = self._multipart(data)
        return self._call(f"/api/v0/add?cid-version=1&pin={str(pin).lower()}"
                          "&chunker=size-262144&hash=sha2-256", body, hdr)
    def cat(self, cid): return self._call(f"/api/v0/cat?arg={cid}", raw=True)
    def block_put(self, data: bytes, codec="raw"):
        body, hdr = self._multipart(data, "block")
        return self._call(f"/api/v0/block/put?cid-codec={codec}&mhtype=sha2-256", body, hdr)
    def block_get(self, cid): return self._call(f"/api/v0/block/get?arg={cid}", raw=True)
    def block_stat(self, cid): return self._call(f"/api/v0/block/stat?arg={cid}")
    def dag_put(self, encoded: bytes):
        body, hdr = self._multipart(encoded, "node")
        return self._call("/api/v0/dag/put?store-codec=dag-cbor&input-codec=dag-cbor",
                          body, hdr)
    def dag_get(self, cid): return self._call(f"/api/v0/dag/get?arg={cid}")
    def dag_export_car(self, cid):
        return self._call(f"/api/v0/dag/export?arg={cid}", raw=True)

    # pinning
    def pin_add(self, cid): return self._call(f"/api/v0/pin/add?arg={cid}")
    def pin_ls(self, cid): return self._call(f"/api/v0/pin/ls?arg={cid}&type=recursive")
    def pin_rm(self, cid): return self._call(f"/api/v0/pin/rm?arg={cid}")

    # MFS versioning
    def mfs_mkdir(self, path):
        return self._call(f"/api/v0/files/mkdir?arg={urllib.parse.quote(path)}&parents=true")
    def mfs_write(self, path, data: bytes):
        body, hdr = self._multipart(data)
        return self._call(f"/api/v0/files/write?arg={urllib.parse.quote(path)}"
                          "&create=true&parents=true&truncate=true", body, hdr)
    def mfs_ls(self, path):
        return self._call(f"/api/v0/files/ls?arg={urllib.parse.quote(path)}&long=true")
    def mfs_stat(self, path):
        return self._call(f"/api/v0/files/stat?arg={urllib.parse.quote(path)}")
    def mfs_cp(self, src_cid, path):
        return self._call(f"/api/v0/files/cp?arg=/ipfs/{src_cid}"
                          f"&arg={urllib.parse.quote(path)}")

    # IPNS
    def key_gen(self, name):
        return self._call(f"/api/v0/key/gen?arg={urllib.parse.quote(name)}&type=ed25519")
    def key_list(self): return self._call("/api/v0/key/list")
    def name_publish(self, cid, key="self"):
        return self._call(f"/api/v0/name/publish?arg=/ipfs/{cid}"
                          f"&key={urllib.parse.quote(key)}")
    def name_resolve(self, name):
        return self._call(f"/api/v0/name/resolve?arg={urllib.parse.quote(name)}")

    # pubsub / gossipsub
    def pubsub_pub(self, topic, message: bytes):
        body, hdr = self._multipart(message, "msg")
        return self._call(f"/api/v0/pubsub/pub?arg={urllib.parse.quote(topic)}", body, hdr)
    def pubsub_ls(self): return self._call("/api/v0/pubsub/ls")
    def pubsub_peers(self, topic):
        return self._call(f"/api/v0/pubsub/peers?arg={urllib.parse.quote(topic)}")

    # DHT provider records
    def dht_provide(self, cid): return self._call(f"/api/v0/routing/provide?arg={cid}")
    def dht_findprovs(self, cid): return self._call(f"/api/v0/routing/findprovs?arg={cid}")
    def dht_findpeer(self, peer_id):
        return self._call(f"/api/v0/routing/findpeer?arg={urllib.parse.quote(peer_id)}")

def replicate_pin(cid, apis, quorum=2, transport_factory=None):
    """Pin CID on every node (worker-1 + worker-2 + ...), verify pin/ls on
    each, report quorum honestly. transport_factory(api)->transport for tests."""
    results = {}
    for api in apis:
        node = Kubo(api, transport=transport_factory(api) if transport_factory else None)
        added = node.pin_add(cid)
        listed = node.pin_ls(cid) if added["ok"] else {"ok": False}
        results[api] = {"pin_add": added["ok"], "pin_ls_verified": listed["ok"]}
    verified = sum(1 for r in results.values() if r["pin_ls_verified"])
    return {"cid": cid, "nodes": results, "verified_copies": verified,
            "quorum": quorum, "quorum_met": verified >= quorum}

def publish_event(node: Kubo, env: dict):
    return node.pubsub_pub(env["topic"],
                           json.dumps(env, sort_keys=True).encode())

if __name__ == "__main__":
    demo = b"delivery evidence demo"
    receipt = receipt_node(1, 0, cidv1_raw(demo), "0" * 64, "Delivered", ts=0)
    car = evidence_car(demo, receipt)
    print(json.dumps({"evidence_cid": cidv1_raw(demo),
                      "receipt_cid": receipt["cid"],
                      "car_bytes": len(car), "car_ok": car_verify(car)["ok"],
                      "gateways": gateway_urls(cidv1_raw(demo)),
                      "dnslink": dnslink_txt(cidv1_raw(demo))}, indent=2))
