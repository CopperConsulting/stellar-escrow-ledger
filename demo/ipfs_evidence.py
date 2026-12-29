#!/usr/bin/env python3
"""IPFS content-addressed delivery evidence for Stellar Escrow Ledger.

Honest scope: computes a real IPFS CIDv1 (raw codec, sha2-256 multihash,
base32) for evidence bytes in pure Python -- the same sha256 digest the
escrow contract records via deliver_milestone(id, n, hash), so the on-chain
hash and the IPFS CID bind to identical content. Pinning uses a local Kubo
node HTTP API when one is running; without a node/pinning service the CID is
still valid content addressing, but retrieval depends on someone pinning it
(gateway fallback URLs are provided, availability is NOT guaranteed).
No network call is made unless pin() is invoked explicitly. Limit: single
raw block CID, at most 1 MiB. Kubo's default chunker splits at 256 KiB and
would mint a different UnixFS DAG CID for larger payloads, so pin() forces
``chunker=size-1048576`` and verifies the node-returned CID equals the
locally computed CID before reporting success. Payloads over 1 MiB are
refused by pin() (no network call): they cannot be this single raw block.
"""
import base64, hashlib, json, os, urllib.request

GATEWAYS = ["https://ipfs.io/ipfs/", "https://dweb.link/ipfs/",
            "https://gateway.pinata.cloud/ipfs/"]

def _varint(n):
    out = bytearray()
    while True:
        b = n & 0x7F; n >>= 7
        if n: out.append(b | 0x80)
        else: out.append(b); return bytes(out)

def cidv1_raw(data: bytes) -> str:
    digest = hashlib.sha256(data).digest()
    multihash = _varint(0x12) + _varint(len(digest)) + digest  # sha2-256
    cid_bytes = _varint(1) + _varint(0x55) + multihash         # v1, raw codec
    return "b" + base64.b32encode(cid_bytes).decode().lower().rstrip("=")

def parse_cid(cid: str) -> dict:
    if not cid.startswith("b"): raise ValueError("only base32 CIDv1 supported")
    raw = base64.b32decode(cid[1:].upper() + "=" * (-len(cid[1:]) % 8))
    def read_varint(buf, i):
        shift = result = 0
        while True:
            b = buf[i]; i += 1; result |= (b & 0x7F) << shift
            if not b & 0x80: return result, i
            shift += 7
    version, i = read_varint(raw, 0)
    codec, i = read_varint(raw, i)
    hash_fn, i = read_varint(raw, i)
    hash_len, i = read_varint(raw, i)
    digest = raw[i:i + hash_len]
    if version != 1 or len(digest) != hash_len: raise ValueError("malformed CID")
    return {"version": version, "codec": codec, "hash_fn": hash_fn,
            "digest_hex": digest.hex()}

def evidence_manifest(data: bytes, label: str = "") -> dict:
    """Bind escrow evidence hash to IPFS CID (identical sha256 digest)."""
    digest = hashlib.sha256(data).hexdigest()
    cid = cidv1_raw(data)
    assert parse_cid(cid)["digest_hex"] == digest
    return {"label": label, "sha256": digest, "cid": cid, "bytes": len(data),
            "gateways": [g + cid for g in GATEWAYS],
            "contract_arg": f"deliver_milestone(id, n, 0x{digest})"}

def verify(data: bytes, manifest: dict) -> bool:
    return (hashlib.sha256(data).hexdigest() == manifest["sha256"]
            and cidv1_raw(data) == manifest["cid"])

MAX_SINGLE_RAW_BLOCK = 1048576  # 1 MiB; chunker size proven for demo.mp4

def pin(data: bytes, api: str = None, timeout: float = 5.0) -> dict:
    """Pin via local Kubo HTTP API if reachable; honest failure otherwise.

    Success means pinned under exactly ``cidv1_raw(data)``: the add forces
    a 1 MiB chunker (Kubo defaults to 256 KiB, which would chunk e.g. the
    823,394-byte demo video into a UnixFS DAG with a different CID) and
    the node-returned CID is compared against the expected CID. A mismatch
    is reported as not pinned under the expected CID, never as success.
    """
    api = api or os.environ.get("IPFS_API", "http://127.0.0.1:5001")
    expected_cid = cidv1_raw(data)
    if len(data) > MAX_SINGLE_RAW_BLOCK:
        return {"pinned": False, "cid_match": False, "api": api,
                "expected_cid": expected_cid, "node_cid": None,
                "error": "PayloadTooLargeForSingleRawBlock",
                "note": f"{len(data)} bytes exceeds the "
                        f"{MAX_SINGLE_RAW_BLOCK}-byte single-raw-block limit; "
                        "not sent to the node, where default chunking would "
                        "mint a different DAG CID"}
    boundary = "----copperipfs"
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
            f"filename=\"evidence\"\r\nContent-Type: application/octet-stream\r\n\r\n"
            ).encode() + data + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(
        f"{api}/api/v0/add?cid-version=1&raw-leaves=true&pin=true"
        f"&chunker=size-{MAX_SINGLE_RAW_BLOCK}&hash=sha2-256", data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            result = json.loads(r.read().decode())
        node_cid = result.get("Hash")
        if node_cid != expected_cid:
            return {"pinned": False, "cid_match": False, "api": api,
                    "expected_cid": expected_cid, "node_cid": node_cid,
                    "error": "NodeCidMismatch",
                    "note": "node returned a different CID than the manifest "
                            "CID (chunking/DAG difference); do not record "
                            "the manifest CID as pinned"}
        return {"pinned": True, "cid_match": True, "api": api,
                "expected_cid": expected_cid, "node_cid": node_cid}
    except Exception as e:  # node absent is expected, not fatal
        return {"pinned": False, "cid_match": False, "api": api,
                "expected_cid": expected_cid, "node_cid": None,
                "error": type(e).__name__,
                "note": "no local Kubo node reachable; CID remains valid, "
                        "retrieval requires a pinner"}

if __name__ == "__main__":
    import sys
    data = open(sys.argv[1], "rb").read() if len(sys.argv) > 1 else b"delivery evidence demo"
    m = evidence_manifest(data, sys.argv[1] if len(sys.argv) > 1 else "demo")
    m["pin"] = pin(data)
    print(json.dumps(m, indent=2))
