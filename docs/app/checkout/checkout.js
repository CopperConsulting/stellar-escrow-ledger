/* Stellar Escrow Ledger — marketplace onchain checkout core.
 *
 * Dependency-free Soroban transaction building/signing for the escrow
 * contract, shared by the Vue checkout page (browser) and the Node live
 * driver (scripts/marketplace_onchain_live.cjs). No SDK, no CDN: XDR,
 * ScVal, strkey, SHA-256/512 and Ed25519 are implemented here and unit
 * tested (tests/frontend/checkout.test.cjs) against RFC 8032 vectors,
 * Node's crypto verifier, and captured-shape RPC fixtures.
 *
 * Signing modes, both testnet-only in this UI:
 *  - Freighter: the wallet signs the transaction envelope (and auth
 *    entries when asked); keys never touch this page.
 *  - Ephemeral test keys: generated in memory, friendbot-funded, used
 *    to sign locally. Testnet only — never import a mainnet secret.
 *
 * Honest scope: demo listing, no real merchant/order/money. The escrow
 * contract is the deployed current-source testnet contract below;
 * amounts are native XLM (SAC) by default so friendbot keys can fund.
 */
(function (global) {
  "use strict";

  var RPC_URL = "https://soroban-testnet.stellar.org";
  var HORIZON_URL = "https://horizon-testnet.stellar.org";
  var FRIENDBOT_URL = "https://friendbot.stellar.org";
  var NETWORK_PASSPHRASE = "Test SDF Network ; September 2015";
  var EXPLORER = "https://stellar.expert/explorer/testnet";
  /* Current-source escrow (deployed 2026-12-29; smart-account live proof
   * ran on it). Earlier lifecycle-proof contracts are not current source. */
  var ESCROW_CONTRACT = "CBOJUYK3TVM2TRALRX6Z32IARENUMWYCLKTXXIGATYRTJF36PL3GFQZ2";
  var NATIVE_SAC = "CDLZFC3SYJYDZT7K67VZ75HPJVIEUVNIXF47ZG2FB2RMQQVU2HHGCYSC";
  var USDC_SAC = "CBIELTK6YBZJU5UP2WWQEUCYKLPU6AUNZ2BQ4WWFEIE3USCIHMXQDAMA";
  var MILESTONE_PCTS = [30, 40, 30];
  var MILESTONE_LABELS = ["Shipped", "Delivered", "Inspected & accepted"];
  var INCLUSION_FEE = 100; /* stroops, on top of the resource fee */
  /* contracts/escrow/src/lib.rs Error enum, codes 1..22. */
  var ERROR_NAMES = {
    1: "NotFound", 2: "InvalidAmount", 3: "InvalidState",
    4: "TimelockNotReached", 5: "RefundNotAvailable", 6: "SameParty",
    7: "InvalidMilestones", 8: "NoArbitrator", 9: "NotArbitrator",
    10: "InvalidSplit", 11: "ChallengeWindowOpen", 12: "NotParty",
    13: "ZkNotEnabled", 14: "InvalidProof", 15: "ZkAlreadyEnabled",
    16: "InvalidVerifyingKey", 17: "AttestationNotEnabled",
    18: "AttestationAlreadyEnabled", 19: "InvalidAttestation",
    20: "AttestationReplayed", 21: "AttestationStale",
    22: "AttestationRequired"
  };

  /* ---------------- bytes / hex / base64 ---------------- */
  function utf8(s) { return new TextEncoder().encode(String(s)); }
  function concatBytes(parts) {
    var len = parts.reduce(function (a, p) { return a + p.length; }, 0);
    var out = new Uint8Array(len), off = 0;
    parts.forEach(function (p) { out.set(p, off); off += p.length; });
    return out;
  }
  function bytesToHex(bytes) {
    return Array.from(bytes).map(function (b) {
      return b.toString(16).padStart(2, "0");
    }).join("");
  }
  function hexToBytes(hex) {
    var s = String(hex).trim().toLowerCase().replace(/^0x/, "");
    if (s.length % 2 || /[^0-9a-f]/.test(s)) throw new Error("invalid hex: " + hex);
    var out = new Uint8Array(s.length / 2);
    for (var i = 0; i < out.length; i++) out[i] = parseInt(s.substr(i * 2, 2), 16);
    return out;
  }
  function bytesToBase64(bytes) {
    if (typeof Buffer !== "undefined") return Buffer.from(bytes).toString("base64");
    var s = ""; bytes.forEach(function (b) { s += String.fromCharCode(b); });
    return btoa(s);
  }
  function base64ToBytes(b64) {
    if (typeof Buffer !== "undefined") return new Uint8Array(Buffer.from(String(b64), "base64"));
    var s = atob(String(b64)), out = new Uint8Array(s.length);
    for (var i = 0; i < s.length; i++) out[i] = s.charCodeAt(i);
    return out;
  }
  function bytesEqual(a, b) {
    if (a.length !== b.length) return false;
    var d = 0;
    for (var i = 0; i < a.length; i++) d |= a[i] ^ b[i];
    return d === 0;
  }

  /* ---------------- SHA-256 (pure JS, FIPS 180-4) ---------------- */
  var SHA256_K = [
    0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,
    0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,
    0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,
    0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,
    0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,
    0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,
    0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,
    0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2];
  function sha256(msg) {
    var H = [0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,
             0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19];
    var bitLen = msg.length * 8;
    var padded = new Uint8Array((((msg.length + 9 + 63) >> 6) << 6));
    padded.set(msg); padded[msg.length] = 0x80;
    var dv = new DataView(padded.buffer);
    dv.setUint32(padded.length - 4, bitLen >>> 0);
    dv.setUint32(padded.length - 8, Math.floor(bitLen / 4294967296));
    var w = new Uint32Array(64);
    function rr(x, n) { return (x >>> n) | (x << (32 - n)); }
    for (var off = 0; off < padded.length; off += 64) {
      for (var i = 0; i < 16; i++) w[i] = dv.getUint32(off + i * 4);
      for (i = 16; i < 64; i++) {
        var s0 = rr(w[i-15],7) ^ rr(w[i-15],18) ^ (w[i-15] >>> 3);
        var s1 = rr(w[i-2],17) ^ rr(w[i-2],19) ^ (w[i-2] >>> 10);
        w[i] = (w[i-16] + s0 + w[i-7] + s1) >>> 0;
      }
      var a=H[0],b=H[1],c=H[2],d=H[3],e=H[4],f=H[5],g=H[6],h=H[7];
      for (i = 0; i < 64; i++) {
        var S1 = rr(e,6) ^ rr(e,11) ^ rr(e,25);
        var ch = (e & f) ^ (~e & g);
        var t1 = (h + S1 + ch + SHA256_K[i] + w[i]) >>> 0;
        var S0 = rr(a,2) ^ rr(a,13) ^ rr(a,22);
        var mj = (a & b) ^ (a & c) ^ (b & c);
        var t2 = (S0 + mj) >>> 0;
        h=g; g=f; f=e; e=(d+t1)>>>0; d=c; c=b; b=a; a=(t1+t2)>>>0;
      }
      H = [(H[0]+a)>>>0,(H[1]+b)>>>0,(H[2]+c)>>>0,(H[3]+d)>>>0,
           (H[4]+e)>>>0,(H[5]+f)>>>0,(H[6]+g)>>>0,(H[7]+h)>>>0];
    }
    var out = new Uint8Array(32), odv = new DataView(out.buffer);
    H.forEach(function (v, i) { odv.setUint32(i * 4, v); });
    return out;
  }

  /* ---------------- SHA-512 (pure JS, BigInt words) ---------------- */
  var SHA512_K = [
    "428a2f98d728ae22","7137449123ef65cd","b5c0fbcfec4d3b2f","e9b5dba58189dbbc",
    "3956c25bf348b538","59f111f1b605d019","923f82a4af194f9b","ab1c5ed5da6d8118",
    "d807aa98a3030242","12835b0145706fbe","243185be4ee4b28c","550c7dc3d5ffb4e2",
    "72be5d74f27b896f","80deb1fe3b1696b1","9bdc06a725c71235","c19bf174cf692694",
    "e49b69c19ef14ad2","efbe4786384f25e3","0fc19dc68b8cd5b5","240ca1cc77ac9c65",
    "2de92c6f592b0275","4a7484aa6ea6e483","5cb0a9dcbd41fbd4","76f988da831153b5",
    "983e5152ee66dfab","a831c66d2db43210","b00327c898fb213f","bf597fc7beef0ee4",
    "c6e00bf33da88fc2","d5a79147930aa725","06ca6351e003826f","142929670a0e6e70",
    "27b70a8546d22ffc","2e1b21385c26c926","4d2c6dfc5ac42aed","53380d139d95b3df",
    "650a73548baf63de","766a0abb3c77b2a8","81c2c92e47edaee6","92722c851482353b",
    "a2bfe8a14cf10364","a81a664bbc423001","c24b8b70d0f89791","c76c51a30654be30",
    "d192e819d6ef5218","d69906245565a910","f40e35855771202a","106aa07032bbd1b8",
    "19a4c116b8d2d0c8","1e376c085141ab53","2748774cdf8eeb99","34b0bcb5e19b48a8",
    "391c0cb3c5c95a63","4ed8aa4ae3418acb","5b9cca4f7763e373","682e6ff3d6b2b8a3",
    "748f82ee5defb2fc","78a5636f43172f60","84c87814a1f0ab72","8cc702081a6439ec",
    "90befffa23631e28","a4506cebde82bde9","bef9a3f7b2c67915","c67178f2e372532b",
    "ca273eceea26619c","d186b8c721c0c207","eada7dd6cde0eb1e","f57d4f7fee6ed178",
    "06f067aa72176fba","0a637dc5a2c898a6","113f9804bef90dae","1b710b35131c471b",
    "28db77f523047d84","32caab7b40c72493","3c9ebe0a15c9bebc","431d67c49c100d4c",
    "4cc5d4becb3e42b6","597f299cfc657e2a","5fcb6fab3ad6faec","6c44198c4a475817"
  ].map(function (h) { return BigInt("0x" + h); });
  var M64 = (1n << 64n) - 1n;
  function sha512(msg) {
    var H = ["6a09e667f3bcc908","bb67ae8584caa73b","3c6ef372fe94f82b","a54ff53a5f1d36f1",
             "510e527fade682d1","9b05688c2b3e6c1f","1f83d9abfb41bd6b","5be0cd19137e2179"]
      .map(function (h) { return BigInt("0x" + h); });
    var bitLen = BigInt(msg.length) * 8n;
    var total = ((msg.length + 17 + 127) >> 7) << 7;
    var padded = new Uint8Array(total);
    padded.set(msg); padded[msg.length] = 0x80;
    var dv = new DataView(padded.buffer);
    dv.setBigUint64(total - 8, bitLen & M64);
    dv.setBigUint64(total - 16, bitLen >> 64n);
    var w = new Array(80);
    function rr(x, n) { n = BigInt(n); return ((x >> n) | (x << (64n - n))) & M64; }
    for (var off = 0; off < total; off += 128) {
      for (var i = 0; i < 16; i++) w[i] = dv.getBigUint64(off + i * 8);
      for (i = 16; i < 80; i++) {
        var s0 = rr(w[i-15],1) ^ rr(w[i-15],8) ^ (w[i-15] >> 7n);
        var s1 = rr(w[i-2],19) ^ rr(w[i-2],61) ^ (w[i-2] >> 6n);
        w[i] = (w[i-16] + s0 + w[i-7] + s1) & M64;
      }
      var a=H[0],b=H[1],c=H[2],d=H[3],e=H[4],f=H[5],g=H[6],h=H[7];
      for (i = 0; i < 80; i++) {
        var S1 = rr(e,14) ^ rr(e,18) ^ rr(e,41);
        var ch = (e & f) ^ (~e & g);
        var t1 = (h + S1 + ch + SHA512_K[i] + w[i]) & M64;
        var S0 = rr(a,28) ^ rr(a,34) ^ rr(a,39);
        var mj = (a & b) ^ (a & c) ^ (b & c);
        var t2 = (S0 + mj) & M64;
        h=g; g=f; f=e; e=(d+t1)&M64; d=c; c=b; b=a; a=(t1+t2)&M64;
      }
      H = H.map(function (v, i) { return (v + [a,b,c,d,e,f,g,h][i]) & M64; });
    }
    var out = new Uint8Array(64), odv = new DataView(out.buffer);
    H.forEach(function (v, i) { odv.setBigUint64(i * 8, v); });
    return out;
  }

  /* ---------------- strkey (base32 + CRC16-XMODEM) ---------------- */
  var B32 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  function base32Decode(s) {
    var bits = 0, val = 0, out = [];
    var clean = String(s).replace(/=+$/, "").toUpperCase();
    for (var i = 0; i < clean.length; i++) {
      var idx = B32.indexOf(clean[i]);
      if (idx < 0) throw new Error("invalid base32 character: " + clean[i]);
      val = (val << 5) | idx; bits += 5;
      if (bits >= 8) { out.push((val >>> (bits - 8)) & 255); bits -= 8; }
    }
    return new Uint8Array(out);
  }
  function base32Encode(bytes) {
    var bits = 0, val = 0, out = "";
    for (var i = 0; i < bytes.length; i++) {
      val = (val << 8) | bytes[i]; bits += 8;
      while (bits >= 5) { out += B32[(val >>> (bits - 5)) & 31]; bits -= 5; }
    }
    if (bits > 0) out += B32[(val << (5 - bits)) & 31];
    return out;
  }
  function crc16(bytes) {
    var crc = 0;
    for (var i = 0; i < bytes.length; i++) {
      crc ^= bytes[i] << 8;
      for (var j = 0; j < 8; j++)
        crc = (crc & 0x8000) ? ((crc << 1) ^ 0x1021) & 0xffff : (crc << 1) & 0xffff;
    }
    return crc;
  }
  var VERSION = { account: 48, contract: 16, secret: 144 }; /* 6<<3, 2<<3, 18<<3 */
  function strkeyEncode(kind, payload32) {
    if (!VERSION.hasOwnProperty(kind)) throw new Error("unknown strkey kind " + kind);
    if (payload32.length !== 32) throw new Error("strkey payload must be 32 bytes");
    var body = new Uint8Array(33); body[0] = VERSION[kind]; body.set(payload32, 1);
    var crc = crc16(body);
    var full = new Uint8Array(35); full.set(body);
    full[33] = crc & 255; full[34] = crc >>> 8;
    return base32Encode(full);
  }
  function strkeyDecode(s) {
    var raw = base32Decode(s);
    if (raw.length !== 35) throw new Error("strkey must decode to 35 bytes, got " + raw.length);
    var expect = crc16(raw.subarray(0, 33));
    var got = raw[33] | (raw[34] << 8);
    if (expect !== got) throw new Error("strkey checksum mismatch");
    var kind = raw[0] === VERSION.account ? "account"
      : raw[0] === VERSION.contract ? "contract"
      : raw[0] === VERSION.secret ? "secret" : "unknown";
    return { kind: kind, version: raw[0], payload: raw.slice(1, 33) };
  }
  function isStrkey(s, kind) {
    try {
      return typeof s === "string" && s.length === 56 && strkeyDecode(s).kind === kind;
    } catch (e) { return false; }
  }
  function isAccountId(s) { return isStrkey(s, "account"); }
  function isContractId(s) { return isStrkey(s, "contract"); }
  function isSecretSeed(s) { return isStrkey(s, "secret"); }

  /* ---------------- Ed25519 (RFC 8032, extended coordinates) ---------------- */
  var ED_P = (1n << 255n) - 19n;
  var ED_L = (1n << 252n) + 27742317777372353535851937790883648493n;
  var ED_D = 37095705934669439343138083508754565189542113879843219016388785533085940283555n;
  var ED_I = 19681161376707505956807079304988542015446066515923890162744021073123829784752n;
  function edMod(a) { var r = a % ED_P; return r < 0n ? r + ED_P : r; }
  function edPow(a, e) {
    var r = 1n, base = edMod(a);
    while (e > 0n) { if (e & 1n) r = (r * base) % ED_P; base = (base * base) % ED_P; e >>= 1n; }
    return r;
  }
  function edInv(a) { return edPow(a, ED_P - 2n); }
  function leToBig(bytes) {
    var v = 0n;
    for (var i = bytes.length - 1; i >= 0; i--) v = (v << 8n) | BigInt(bytes[i]);
    return v;
  }
  function bigToLe(v, len) {
    var out = new Uint8Array(len);
    for (var i = 0; i < len; i++) { out[i] = Number(v & 255n); v >>= 8n; }
    return out;
  }
  /* Extended twisted-Edwards point {X,Y,Z,T}, a=-1 (Hisil et al.). */
  function edBasePoint() {
    var y = (4n * edInv(5n)) % ED_P;
    return edRecover(y, 0);
  }
  function edRecover(y, sign) {
    var yy = (y * y) % ED_P;
    var xx = edMod((yy - 1n) * edInv(edMod(ED_D * yy + 1n)));
    var x = edPow(xx, (ED_P + 3n) / 8n);
    if (edMod(x * x - xx) !== 0n) x = (x * ED_I) % ED_P;
    if (edMod(x * x - xx) !== 0n) throw new Error("point is not on the Ed25519 curve");
    if (Number(x & 1n) !== sign) x = ED_P - x;
    return { X: x, Y: y, Z: 1n, T: (x * y) % ED_P };
  }
  function edDecodePoint(bytes32) {
    if (bytes32.length !== 32) throw new Error("encoded point must be 32 bytes");
    var sign = bytes32[31] >> 7;
    var yBytes = bytes32.slice(); yBytes[31] &= 0x7f;
    var y = leToBig(yBytes);
    if (y >= ED_P) throw new Error("encoded y is not canonical");
    return edRecover(y, sign);
  }
  function edEncodePoint(pt) {
    var zi = edInv(pt.Z);
    var x = (pt.X * zi) % ED_P, y = (pt.Y * zi) % ED_P;
    var out = bigToLe(y, 32);
    if (x & 1n) out[31] |= 0x80;
    return out;
  }
  function edAdd(p, q) {
    var A = edMod((p.Y - p.X) * (q.Y - q.X));
    var B = edMod((p.Y + p.X) * (q.Y + q.X));
    var C = (2n * ED_D * p.T * q.T) % ED_P;
    var D = (2n * p.Z * q.Z) % ED_P;
    var E = edMod(B - A), F = edMod(D - C), G = (D + C) % ED_P, H = (B + A) % ED_P;
    return { X: (E * F) % ED_P, Y: (G * H) % ED_P, T: (E * H) % ED_P, Z: (F * G) % ED_P };
  }
  function edScalarMult(pt, scalar) {
    var r = { X: 0n, Y: 1n, Z: 1n, T: 0n }; /* identity */
    var addend = pt, s = scalar;
    while (s > 0n) {
      if (s & 1n) r = edAdd(r, addend);
      addend = edAdd(addend, addend);
      s >>= 1n;
    }
    return r;
  }
  function edClamp(hash32) {
    var a = hash32.slice();
    a[0] &= 248; a[31] &= 63; a[31] |= 64;
    return leToBig(a);
  }
  function ed25519PublicKey(seed32) {
    if (seed32.length !== 32) throw new Error("Ed25519 seed must be 32 bytes");
    var h = sha512(seed32);
    return edEncodePoint(edScalarMult(edBasePoint(), edClamp(h.subarray(0, 32))));
  }
  function ed25519Sign(seed32, message) {
    if (seed32.length !== 32) throw new Error("Ed25519 seed must be 32 bytes");
    var h = sha512(seed32);
    var a = edClamp(h.subarray(0, 32));
    var pub = edEncodePoint(edScalarMult(edBasePoint(), a));
    var r = leToBig(sha512(concatBytes([h.subarray(32, 64), message]))) % ED_L;
    var rEnc = edEncodePoint(edScalarMult(edBasePoint(), r));
    var k = leToBig(sha512(concatBytes([rEnc, pub, message]))) % ED_L;
    var s = (r + k * a) % ED_L;
    return concatBytes([rEnc, bigToLe(s, 32)]);
  }
  function ed25519Verify(publicKey32, message, signature64) {
    try {
      if (publicKey32.length !== 32 || signature64.length !== 64) return false;
      var s = leToBig(signature64.subarray(32, 64));
      if (s >= ED_L) return false;
      var aPt = edDecodePoint(publicKey32);
      var rEnc = signature64.subarray(0, 32);
      edDecodePoint(rEnc); /* R must be a valid point */
      var k = leToBig(sha512(concatBytes([rEnc, publicKey32, message]))) % ED_L;
      var lhs = edEncodePoint(edScalarMult(edBasePoint(), s));
      var rhs = edEncodePoint(edAdd(edDecodePoint(rEnc), edScalarMult(aPt, k)));
      return bytesEqual(lhs, rhs);
    } catch (e) { return false; }
  }
  function keypairFromSeed(seed32) {
    var pub = ed25519PublicKey(seed32);
    return {
      seed: seed32.slice(), publicKey: pub,
      address: strkeyEncode("account", pub),
      secret: strkeyEncode("secret", seed32)
    };
  }
  function keypairFromSecretSeed(secret) {
    var decoded = strkeyDecode(String(secret).trim());
    if (decoded.kind !== "secret") throw new Error("not a Stellar secret seed (S…)");
    return keypairFromSeed(decoded.payload);
  }
  /* randomBytes(n) injected: crypto.getRandomValues in browser/Node. */
  function generateTestKeypair(randomBytes) {
    if (typeof randomBytes !== "function") throw new Error("randomBytes function required");
    var seed = randomBytes(32);
    if (!seed || seed.length !== 32) throw new Error("randomBytes(32) must return 32 bytes");
    return keypairFromSeed(new Uint8Array(seed));
  }
  function defaultRandomBytes(n) {
    var out = new Uint8Array(n);
    if (global.crypto && global.crypto.getRandomValues) {
      global.crypto.getRandomValues(out); return out;
    }
    throw new Error("no secure random source available");
  }
  function generateRoleKeys(randomBytes) {
    var rnd = randomBytes || defaultRandomBytes;
    return {
      buyer: generateTestKeypair(rnd),
      seller: generateTestKeypair(rnd),
      arbitrator: generateTestKeypair(rnd)
    };
  }

  /* ---------------- XDR writer / reader ---------------- */
  function Writer() { this.parts = []; }
  Writer.prototype.i32 = function (n) {
    var b = new Uint8Array(4); new DataView(b.buffer).setInt32(0, n);
    this.parts.push(b); return this;
  };
  Writer.prototype.u32 = function (n) {
    if (!Number.isInteger(n) || n < 0 || n > 4294967295)
      throw new Error("u32 out of range: " + n);
    var b = new Uint8Array(4); new DataView(b.buffer).setUint32(0, n);
    this.parts.push(b); return this;
  };
  Writer.prototype.u64 = function (n) {
    var v = BigInt(n);
    if (v < 0n || v > 18446744073709551615n) throw new Error("u64 out of range: " + n);
    var b = new Uint8Array(8); new DataView(b.buffer).setBigUint64(0, v);
    this.parts.push(b); return this;
  };
  Writer.prototype.i64 = function (n) {
    var v = BigInt(n);
    if (v < -9223372036854775808n || v > 9223372036854775807n)
      throw new Error("i64 out of range: " + n);
    var b = new Uint8Array(8); new DataView(b.buffer).setBigInt64(0, v);
    this.parts.push(b); return this;
  };
  Writer.prototype.fixed = function (bytes) { this.parts.push(bytes); return this; };
  Writer.prototype.raw = function (bytes) {
    this.parts.push(bytes);
    var pad = (4 - (bytes.length % 4)) % 4;
    if (pad) this.parts.push(new Uint8Array(pad));
    return this;
  };
  Writer.prototype.opaque = function (bytes) { this.i32(bytes.length); return this.raw(bytes); };
  Writer.prototype.str = function (s) { return this.opaque(utf8(s)); };
  Writer.prototype.build = function () { return concatBytes(this.parts); };

  function Reader(bytes) { this.b = bytes; this.off = 0; }
  Reader.prototype.need = function (n) {
    if (this.off + n > this.b.length) throw new Error("truncated XDR at offset " + this.off);
  };
  Reader.prototype.i32 = function () {
    this.need(4);
    var v = new DataView(this.b.buffer, this.b.byteOffset + this.off, 4).getInt32(0);
    this.off += 4; return v;
  };
  Reader.prototype.u32 = function () { return this.i32() >>> 0; };
  Reader.prototype.u64 = function () {
    this.need(8);
    var v = new DataView(this.b.buffer, this.b.byteOffset + this.off, 8).getBigUint64(0);
    this.off += 8; return v;
  };
  Reader.prototype.i64 = function () {
    this.need(8);
    var v = new DataView(this.b.buffer, this.b.byteOffset + this.off, 8).getBigInt64(0);
    this.off += 8; return v;
  };
  Reader.prototype.fixed = function (n) {
    this.need(n); var v = this.b.slice(this.off, this.off + n); this.off += n; return v;
  };
  Reader.prototype.raw = function (n) {
    this.need(n); var v = this.b.slice(this.off, this.off + n);
    this.off += n + ((4 - (n % 4)) % 4); return v;
  };
  Reader.prototype.opaque = function () {
    var n = this.i32();
    if (n < 0 || n > 16777216) throw new Error("invalid XDR opaque length " + n);
    return this.raw(n);
  };
  Reader.prototype.str = function () { return new TextDecoder().decode(this.opaque()); };
  Reader.prototype.done = function () { return this.off >= this.b.length; };
  Reader.prototype.rest = function () { return this.b.slice(this.off); };

  /* ---------------- ScVal encode / decode ----------------
   * Descriptors: {type:"void"|"bool"|"u32"|"i32"|"u64"|"i64"|"i128"|
   *   "symbol"|"string"|"bytes"|"address"|"vec"|"map", value:…}
   * Map value: [[keyDescriptor, valueDescriptor], …] (encoded sorted by
   * key XDR, as Soroban requires canonical map order). */
  function writeScAddress(w, address) {
    var decoded = strkeyDecode(address);
    if (decoded.kind === "account") { w.i32(0); w.i32(0); w.fixed(decoded.payload); }
    else if (decoded.kind === "contract") { w.i32(1); w.fixed(decoded.payload); }
    else throw new Error("address must be a G… account or C… contract: " + address);
    return w;
  }
  function readScAddress(r) {
    var t = r.i32();
    if (t === 0) {
      var pk = r.i32();
      if (pk !== 0) throw new Error("unsupported public key type " + pk);
      return strkeyEncode("account", r.fixed(32));
    }
    if (t === 1) return strkeyEncode("contract", r.fixed(32));
    throw new Error("unsupported ScAddress type " + t);
  }

  var SCVAL_RANK = { bool: 0, void: 1, u32: 3, i32: 4, u64: 5, i64: 6,
                     i128: 10, bytes: 13, string: 14, symbol: 15,
                     vec: 16, map: 17, address: 18 };
  function compareScValDesc(a, b) {
    var ra = SCVAL_RANK[a.type], rb = SCVAL_RANK[b.type];
    if (ra !== rb) return ra - rb;
    if (a.type === "symbol" || a.type === "string" || a.type === "address")
      return a.value < b.value ? -1 : a.value > b.value ? 1 : 0;
    if (a.type === "bytes") {
      var ba = typeof a.value === "string" ? hexToBytes(a.value) : a.value;
      var bb = typeof b.value === "string" ? hexToBytes(b.value) : b.value;
      var n = Math.min(ba.length, bb.length);
      for (var i = 0; i < n; i++) if (ba[i] !== bb[i]) return ba[i] - bb[i];
      return ba.length - bb.length;
    }
    var va = BigInt(a.value || 0), vb = BigInt(b.value || 0);
    return va < vb ? -1 : va > vb ? 1 : 0;
  }
  function encodeScVal(desc) {
    var w = new Writer();
    writeScVal(w, desc);
    return w.build();
  }
  function writeScVal(w, desc) {
    if (!desc || typeof desc.type !== "string") throw new Error("ScVal descriptor needs a type");
    switch (desc.type) {
      case "void": w.i32(1); break;
      case "bool": w.i32(0); w.i32(desc.value ? 1 : 0); break;
      case "u32": w.i32(3); w.u32(desc.value); break;
      case "i32": w.i32(4); w.i32(desc.value); break;
      case "u64": w.i32(5); w.u64(desc.value); break;
      case "i64": w.i32(6); w.i64(desc.value); break;
      case "i128": {
        var v = BigInt(desc.value);
        if (v < -(1n << 127n) || v >= (1n << 127n)) throw new Error("i128 out of range");
        w.i32(10); w.i64(v >> 64n); w.u64(v & ((1n << 64n) - 1n));
        break;
      }
      case "bytes": {
        var bytes = typeof desc.value === "string" ? hexToBytes(desc.value) : desc.value;
        w.i32(13); w.opaque(bytes); break;
      }
      case "string": w.i32(14); w.str(desc.value); break;
      case "symbol": {
        if (!/^[A-Za-z0-9_]{1,32}$/.test(desc.value))
          throw new Error("invalid Soroban symbol: " + desc.value);
        w.i32(15); w.str(desc.value); break;
      }
      case "address": w.i32(18); writeScAddress(w, desc.value); break;
      case "vec": {
        w.i32(16); w.i32(1); w.i32(desc.value.length);
        desc.value.forEach(function (item) { writeScVal(w, item); });
        break;
      }
      case "map": {
        /* Canonical Soroban map order is by key VALUE, not encoded
         * bytes (length prefixes would invert e.g. public_key/signature
         * and the host rejects the signature map as InvalidInput). */
        var pairs = desc.value.slice().sort(function (a, b) {
          return compareScValDesc(a[0], b[0]);
        }).map(function (kv) {
          return { k: encodeScVal(kv[0]), v: encodeScVal(kv[1]) };
        });
        w.i32(17); w.i32(1); w.i32(pairs.length);
        pairs.forEach(function (p) { w.fixed(p.k); w.fixed(p.v); });
        break;
      }
      default: throw new Error("unsupported ScVal descriptor type " + desc.type);
    }
    return w;
  }
  /* Decode to plain JS: BigInt for 64/128-bit, hex for bytes, strkey for
   * addresses, array for vec (enum = [variant, …]), object for
   * symbol-keyed maps, null for void (Option::None). */
  function readScVal(r) {
    var t = r.i32();
    switch (t) {
      case 0: return r.i32() !== 0;
      case 1: return null;
      case 2: { var et = r.i32(), code = r.u32(); return { errorType: et, errorCode: code }; }
      case 3: return r.u32();
      case 4: return r.i32();
      case 5: case 7: case 8: return r.u64();
      case 6: return r.i64();
      case 9: case 10: { var hi = r.i64(), lo = r.u64(); return (hi << 64n) | lo; }
      case 13: return bytesToHex(r.opaque());
      case 14: case 15: return r.str();
      case 16: {
        if (r.i32() === 0) return null;
        var len = r.i32(), arr = [];
        for (var i = 0; i < len; i++) arr.push(readScVal(r));
        return arr;
      }
      case 17: {
        if (r.i32() === 0) return null;
        var mlen = r.i32(), obj = {};
        for (var j = 0; j < mlen; j++) {
          var k = readScVal(r), v = readScVal(r);
          if (typeof k === "string") obj[k] = v;
        }
        return obj;
      }
      case 18: return readScAddress(r);
      default: throw new Error("unsupported ScVal type " + t);
    }
  }
  function decodeScVal(bytes) {
    var r = new Reader(bytes);
    var v = readScVal(r);
    if (!r.done()) throw new Error("trailing bytes after ScVal");
    return v;
  }
  function decodeScValBase64(b64) { return decodeScVal(base64ToBytes(b64)); }

  /* ---------------- transaction building / signing ---------------- */
  function networkId(passphrase) { return sha256(utf8(passphrase || NETWORK_PASSPHRASE)); }
  /* InvokeHostFunction transaction (one op). sorobanData: raw
   * SorobanTransactionData bytes from simulation, or null for the
   * simulation placeholder (ext void). authEntries: raw entry bytes. */
  function buildInvokeTransaction(opts) {
    if (!isAccountId(opts.source)) throw new Error("source must be a G… account");
    if (!isContractId(opts.contractId)) throw new Error("contractId must be a C… contract");
    if (!/^[A-Za-z0-9_]{1,32}$/.test(opts.fn)) throw new Error("invalid function name " + opts.fn);
    var seq = BigInt(opts.sequence);
    if (seq <= 0n) throw new Error("sequence must be positive");
    var fee = opts.fee == null ? INCLUSION_FEE : opts.fee;
    var w = new Writer();
    w.i32(0); w.fixed(strkeyDecode(opts.source).payload); /* MuxedAccount ed25519 */
    w.u32(fee);
    w.i64(seq);
    if (opts.maxTime) { w.i32(1); w.u64(opts.minTime || 0); w.u64(opts.maxTime); }
    else w.i32(0); /* Preconditions none */
    w.i32(0); /* Memo none */
    w.i32(1); /* one operation */
    w.i32(0); /* op sourceAccount: none (tx source signs) */
    w.i32(24); /* INVOKE_HOST_FUNCTION */
    w.i32(0); /* hostFunction invokeContract */
    writeScAddress(w, opts.contractId);
    w.str(opts.fn);
    var args = opts.args || [];
    w.i32(args.length);
    args.forEach(function (a) { writeScVal(w, a); });
    var auth = opts.authEntries || [];
    w.i32(auth.length);
    auth.forEach(function (entry) { w.fixed(entry); });
    if (opts.sorobanData) { w.i32(1); w.fixed(opts.sorobanData); }
    else w.i32(0); /* ext void: simulation placeholder */
    return w.build();
  }
  function envelopeXdr(txBytes, signatures) {
    var w = new Writer();
    w.i32(2); /* ENVELOPE_TYPE_TX (V0=0, TX=2, FEE_BUMP=5) */
    w.fixed(txBytes);
    var sigs = signatures || [];
    w.i32(sigs.length);
    sigs.forEach(function (s) {
      if (s.hint.length !== 4) throw new Error("signature hint must be 4 bytes");
      w.fixed(s.hint); w.opaque(s.signature);
    });
    return w.build();
  }
  function transactionSignaturePayload(txBytes, passphrase) {
    var w = new Writer();
    /* HashIDPreimage tx arm: networkID + taggedTransaction discriminant
     * + tx. No outer union discriminant — verified byte-for-byte
     * against a proven testnet tx hash/signature. */
    w.fixed(networkId(passphrase));
    w.i32(2); /* taggedTransaction ENVELOPE_TYPE_TX */
    w.fixed(txBytes);
    return sha256(w.build());
  }
  function signTransaction(txBytes, keypair, passphrase) {
    var sig = ed25519Sign(keypair.seed, transactionSignaturePayload(txBytes, passphrase));
    var hint = keypair.publicKey.slice(28, 32);
    return envelopeXdr(txBytes, [{ hint: hint, signature: sig }]);
  }
  function transactionHash(txBytes, passphrase) {
    return bytesToHex(transactionSignaturePayload(txBytes, passphrase));
  }

  /* ---------------- Soroban authorization entries ----------------
   * Recording-mode simulation returns entries whose signature is void.
   * Source-account credentials need no signature (the envelope signer
   * is the authorized account — the shape every checkout action uses,
   * since each role signs its own transaction). Address credentials
   * are signed here for test keys, or via Freighter signAuthEntry. */
  function parseAuthEntry(entryBytes) {
    var r = new Reader(entryBytes);
    var credType = r.i32();
    if (credType === 0) {
      return { credentialsType: "sourceAccount", address: null, nonce: null,
               expirationLedger: null, rootInvocation: r.rest() };
    }
    if (credType !== 1) throw new Error("unsupported credentials type " + credType);
    var address = readScAddress(r);
    var nonce = r.i64();
    var expiration = r.u32();
    var signature = readScVal(r);
    return { credentialsType: "address", address: address, nonce: nonce,
             expirationLedger: expiration, signature: signature,
             rootInvocation: r.rest() };
  }
  function accountSignatureScVal(publicKey, signature) {
    return encodeScVal({ type: "vec", value: [
      { type: "map", value: [
        [{ type: "symbol", value: "public_key" }, { type: "bytes", value: publicKey }],
        [{ type: "symbol", value: "signature" }, { type: "bytes", value: signature }]
      ] }
    ] });
  }
  function authSignaturePayload(nonce, expirationLedger, rootInvocation, passphrase) {
    var w = new Writer();
    /* HashIDPreimage union, SOROBAN_AUTHORIZATION arm: discriminant 9
     * + HashIDPreimageSorobanAuthorization {networkID, nonce,
     * expiration, invocation}. Unlike the tx arm (networkID first,
     * proven against a live tx hash), this arm carries the union
     * discriminant — proven live by the refund-escrow auth entry. */
    w.i32(9);
    w.fixed(networkId(passphrase));
    w.i64(nonce);
    w.u32(expirationLedger);
    w.fixed(rootInvocation);
    return sha256(w.build());
  }
  function buildAuthEntry(parsed, expirationLedger, signatureScValBytes) {
    var w = new Writer();
    if (parsed.credentialsType === "sourceAccount") {
      w.i32(0);
    } else {
      w.i32(1);
      writeScAddress(w, parsed.address);
      w.i64(parsed.nonce);
      w.u32(expirationLedger);
      w.fixed(signatureScValBytes || encodeScVal({ type: "void" }));
    }
    w.fixed(parsed.rootInvocation);
    return w.build();
  }
  function signAuthEntry(entryBytes, keypair, expirationLedger, passphrase) {
    var parsed = parseAuthEntry(entryBytes);
    if (parsed.credentialsType === "sourceAccount") return entryBytes;
    if (parsed.address !== keypair.address)
      throw new Error("auth entry is for " + parsed.address + ", not " + keypair.address);
    var payload = authSignaturePayload(parsed.nonce, expirationLedger,
                                       parsed.rootInvocation, passphrase);
    var sig = ed25519Sign(keypair.seed, payload);
    return buildAuthEntry(parsed, expirationLedger,
                          accountSignatureScVal(keypair.publicKey, sig));
  }

  /* ---------------- Soroban RPC client (fetch injected) ---------------- */
  function rpcCall(fetchFn, method, params, timeoutMs) {
    var ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
    var timer = ctrl ? setTimeout(function () { ctrl.abort(); }, timeoutMs || 20000) : null;
    var opts = { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: method, params: params }) };
    if (ctrl) opts.signal = ctrl.signal;
    return fetchFn(RPC_URL, opts).then(function (res) {
      if (timer) clearTimeout(timer);
      if (!res.ok) throw new Error("Soroban RPC HTTP " + res.status);
      return res.json();
    }).then(function (j) {
      if (j.error) throw new Error("Soroban RPC error: " + (j.error.message || j.error.code));
      return j.result;
    }).catch(function (e) {
      if (timer) clearTimeout(timer);
      if (e && e.name === "AbortError") throw new Error("Soroban RPC timed out — retry.");
      throw e;
    });
  }
  function getLatestLedger(fetchFn) {
    return rpcCall(fetchFn, "getLatestLedger", {}).then(function (r) {
      return { sequence: r.sequence, closeTime: Number(r.closeTime),
               protocolVersion: r.protocolVersion };
    });
  }
  function ledgerKeyAccount(address) {
    if (!isAccountId(address)) throw new Error("not a G… account: " + address);
    var w = new Writer();
    w.i32(0); /* LedgerKey ACCOUNT */
    w.i32(0); /* PublicKey ed25519 */
    w.fixed(strkeyDecode(address).payload);
    return bytesToBase64(w.build());
  }
  function parseAccountEntry(xdrB64) {
    var r = new Reader(base64ToBytes(xdrB64));
    var type = r.i32();
    if (type !== 0) throw new Error("expected account entry, got type " + type);
    var pk = r.i32();
    if (pk !== 0) throw new Error("unsupported public key type " + pk);
    var address = strkeyEncode("account", r.fixed(32));
    var balance = r.i64();
    var seqNum = r.i64();
    return { address: address, balance: balance, sequence: seqNum };
  }
  function getAccount(fetchFn, address) {
    return rpcCall(fetchFn, "getLedgerEntries", { keys: [ledgerKeyAccount(address)] })
      .then(function (result) {
        var entries = (result && result.entries) || [];
        if (!entries.length)
          throw new Error("account not found on testnet (fund it first): " + address);
        var acct = parseAccountEntry(entries[0].xdr);
        acct.latestLedger = result.latestLedger;
        return acct;
      });
  }
  function contractErrorName(code) {
    return ERROR_NAMES[code] || ("ContractError#" + code);
  }
  /* Pull "Error(Contract, #11)" out of a simulation diagnostic string. */
  function simulationError(sim) {
    if (!sim || !sim.error) return null;
    var m = /Error\(Contract,\s*#(\d+)\)/.exec(sim.error);
    return { message: sim.error, code: m ? Number(m[1]) : null,
             name: m ? contractErrorName(Number(m[1])) : null };
  }
  function simulateInvoke(fetchFn, call) {
    return getAccount(fetchFn, call.source).then(function (acct) {
      var tx = buildInvokeTransaction({
        source: call.source, sequence: acct.sequence + 1n,
        contractId: call.contractId, fn: call.fn, args: call.args,
        maxTime: call.maxTime || 0
      });
      var params = { transaction: bytesToBase64(envelopeXdr(tx, [])),
                     authMode: "record" };
      return rpcCall(fetchFn, "simulateTransaction", params).then(function (sim) {
        return { sim: sim, sequence: acct.sequence + 1n,
                 latestLedger: sim.latestLedger || acct.latestLedger };
      });
    });
  }
  /* Turn a successful simulation into a signable transaction: attach
   * footprint/resources, fee = inclusion + minResourceFee, sign auth
   * entries through the supplied signer. signer = {address,
   * signAuthEntry(entryBytes, expirationLedger) -> Promise<bytes>}. */
  function assembleInvoke(simResult, call, signer, authSigners) {
    /* Always a promise: simulation rejections reject, never throw sync. */
    return Promise.resolve().then(function () {
      return assembleInvokeInner(simResult, call, signer, authSigners);
    });
  }
  function assembleInvokeInner(simResult, call, signer, authSigners) {
    var sim = simResult.sim;
    var err = simulationError(sim);
    if (err) {
      var e = new Error("simulation rejected " + call.fn +
        (err.name ? " (" + err.name + ")" : "") + ": " + err.message);
      e.contractError = err.name; e.contractErrorCode = err.code;
      throw e;
    }
    if (sim.restorePreamble)
      throw new Error("contract state is archived and needs a restore " +
                      "transaction first (not handled by this checkout)");
    if (!sim.transactionData || !sim.results || !sim.results.length)
      throw new Error("simulation returned no transaction data");
    var resourceFee = Number(sim.minResourceFee || 0);
    if (!Number.isSafeInteger(resourceFee) || resourceFee < 0)
      throw new Error("invalid minResourceFee " + sim.minResourceFee);
    var expiration = Number(simResult.latestLedger) + 120;
    var authB64 = (sim.results[0].auth || []);
    var signOne = function (b64) {
      var entry = base64ToBytes(b64);
      var parsed = parseAuthEntry(entry);
      if (parsed.credentialsType === "sourceAccount") return Promise.resolve(entry);
      var authSigner = (authSigners && authSigners[parsed.address]) ||
        (signer && parsed.address === signer.address ? signer : null);
      if (!authSigner)
        return Promise.reject(new Error(
          "authorization entry needs a signature from " + parsed.address +
          " — connect that account (Freighter) or use its test key"));
      return authSigner.signAuthEntry(entry, expiration);
    };
    return Promise.all(authB64.map(signOne)).then(function (authEntries) {
      var tx = buildInvokeTransaction({
        source: call.source, sequence: simResult.sequence,
        fee: INCLUSION_FEE + resourceFee,
        contractId: call.contractId, fn: call.fn, args: call.args,
        authEntries: authEntries,
        sorobanData: base64ToBytes(sim.transactionData),
        maxTime: call.maxTime || 0
      });
      return { txBytes: tx, fee: INCLUSION_FEE + resourceFee,
               resourceFee: resourceFee,
               retval: sim.results[0].xdr ? decodeScValBase64(sim.results[0].xdr) : null,
               authEntryCount: authEntries.length };
    });
  }
  function submitTransaction(fetchFn, signedEnvelopeB64) {
    return rpcCall(fetchFn, "sendTransaction", { transaction: signedEnvelopeB64 })
      .then(function (r) {
        if (r.status === "ERROR")
          throw new Error("sendTransaction ERROR" +
            (r.errorResultXdr ? " (result XDR " + r.errorResultXdr + ")" : ""));
        return { hash: r.hash, status: r.status, latestLedger: r.latestLedger };
      });
  }
  function defaultSleep(ms) {
    return new Promise(function (resolve) { setTimeout(resolve, ms); });
  }
  function pollTransaction(fetchFn, hash, opts) {
    opts = opts || {};
    var attempts = opts.attempts || 30;
    var delayMs = opts.delayMs == null ? 2000 : opts.delayMs;
    var sleep = opts.sleep || defaultSleep;
    var attempt = function (n) {
      return rpcCall(fetchFn, "getTransaction", { hash: hash }).then(function (r) {
        if (r.status === "SUCCESS" || r.status === "FAILED") {
          return { hash: hash, status: r.status, ledger: r.ledger || null,
                   returnValue: r.returnValue ? decodeScValBase64(r.returnValue) : null,
                   resultXdr: r.resultXdr || null };
        }
        if (n >= attempts)
          throw new Error("transaction " + hash + " still " + r.status +
                          " after " + attempts + " polls");
        return sleep(delayMs).then(function () { return attempt(n + 1); });
      });
    };
    return attempt(1);
  }
  /* Full write path: simulate -> assemble -> sign envelope -> submit ->
   * poll. signer = {address, signAuthEntry, signEnvelope(txBytes) ->
   * Promise<signedEnvelopeB64>}. The signer is the tx source. */
  function invokeContract(fetchFn, call, signer, opts) {
    if (!signer || signer.address !== call.source)
      return Promise.reject(new Error("signer must be the transaction source " + call.source));
    return simulateInvoke(fetchFn, call)
      .then(function (simResult) { return assembleInvoke(simResult, call, signer, opts && opts.authSigners); })
      .then(function (assembled) {
        return signer.signEnvelope(assembled.txBytes).then(function (signedB64) {
          return submitTransaction(fetchFn, signedB64).then(function (sent) {
            return pollTransaction(fetchFn, sent.hash, opts).then(function (done) {
              if (done.status !== "SUCCESS")
                throw new Error("transaction failed on-chain: " + sent.hash);
              return { hash: sent.hash, status: done.status, ledger: done.ledger,
                       fee: assembled.fee,
                       retval: done.returnValue !== null ? done.returnValue : assembled.retval,
                       explorerUrl: explorerTx(sent.hash) };
            });
          });
        });
      });
  }
  /* Read path: simulation only, nothing submitted. */
  function readContract(fetchFn, call) {
    return simulateInvoke(fetchFn, call).then(function (simResult) {
      var err = simulationError(simResult.sim);
      if (err) {
        var e = new Error("read " + call.fn + " rejected" +
          (err.name ? " (" + err.name + ")" : "") + ": " + err.message);
        e.contractError = err.name;
        throw e;
      }
      var xdr = simResult.sim.results && simResult.sim.results[0] &&
                simResult.sim.results[0].xdr;
      return xdr ? decodeScValBase64(xdr) : null;
    });
  }
  function friendbotFund(fetchFn, address) {
    if (!isAccountId(address)) throw new Error("friendbot needs a G… account");
    return fetchFn(FRIENDBOT_URL + "/?addr=" + encodeURIComponent(address))
      .then(function (res) {
        if (res.ok) return { address: address, funded: true };
        /* Friendbot 400s when the account already exists/funded. */
        return { address: address, funded: false, status: res.status };
      });
  }
  function horizonAccount(fetchFn, address) {
    return fetchFn(HORIZON_URL + "/accounts/" + address).then(function (res) {
      if (res.status === 404) return null;
      if (!res.ok) throw new Error("Horizon HTTP " + res.status);
      return res.json();
    }).then(function (acct) {
      if (!acct) return null;
      var native = (acct.balances || []).find(function (b) { return b.asset_type === "native"; });
      return { address: address, sequence: acct.sequence,
               nativeBalance: native ? native.balance : "0",
               balances: acct.balances || [] };
    });
  }
  function testKeySigner(keypair) {
    return {
      address: keypair.address, kind: "test-key",
      signAuthEntry: function (entry, expiration) {
        return Promise.resolve(signAuthEntry(entry, keypair, expiration));
      },
      signEnvelope: function (txBytes) {
        return Promise.resolve(bytesToBase64(signTransaction(txBytes, keypair)));
      }
    };
  }

  /* ---------------- Freighter adapter ----------------
   * Freighter injects window.freighterApi (v2+: isConnected,
   * requestAccess/getAddress, signTransaction, signAuthEntry) or the
   * legacy window.freighter. Responses vary by version (string vs
   * {address}/{signedTxXdr}/{error}); normalize, never guess. */
  function freighterApi(win) {
    if (!win) return null;
    if (win.freighterApi && typeof win.freighterApi.signTransaction === "function")
      return win.freighterApi;
    if (win.freighter && typeof win.freighter.signTransaction === "function")
      return win.freighter;
    return null;
  }
  function freighterError(resp) {
    if (resp && typeof resp === "object" && resp.error) {
      var msg = typeof resp.error === "string" ? resp.error
        : (resp.error.message || JSON.stringify(resp.error));
      return new Error("Freighter: " + msg);
    }
    return null;
  }
  function normalizeFreighterAddress(resp) {
    var err = freighterError(resp); if (err) throw err;
    var addr = typeof resp === "string" ? resp : resp && resp.address;
    if (!isAccountId(addr)) throw new Error("Freighter returned no valid address");
    return addr;
  }
  function normalizeSignedXdr(resp) {
    var err = freighterError(resp); if (err) throw err;
    var xdr = typeof resp === "string" ? resp
      : resp && (resp.signedTxXdr || resp.signedAuthEntry || resp.xdr);
    if (!xdr || typeof xdr !== "string")
      throw new Error("Freighter returned no signed XDR");
    base64ToBytes(xdr); /* must at least be base64 */
    return xdr;
  }
  function freighterIsConnected(api) {
    if (!api) return Promise.resolve(false);
    if (typeof api.isConnected !== "function") return Promise.resolve(true);
    return Promise.resolve(api.isConnected()).then(function (r) {
      return typeof r === "boolean" ? r : !!(r && r.isConnected);
    });
  }
  function freighterConnect(api) {
    if (!api) return Promise.reject(new Error(
      "Freighter not detected — install the Freighter extension, or use ephemeral test keys"));
    var request = typeof api.requestAccess === "function"
      ? api.requestAccess() : api.getAddress();
    return Promise.resolve(request).then(normalizeFreighterAddress);
  }
  function freighterNetwork(api) {
    if (!api || typeof api.getNetwork !== "function") return Promise.resolve(null);
    return Promise.resolve(api.getNetwork()).then(function (r) {
      var err = freighterError(r); if (err) throw err;
      return { network: r && r.network, networkPassphrase: r && r.networkPassphrase };
    });
  }
  function assertTestnetNetwork(net) {
    if (net && net.networkPassphrase && net.networkPassphrase !== NETWORK_PASSPHRASE)
      throw new Error("Freighter is on " + (net.network || "another network") +
        " — switch Freighter to Testnet; this checkout never signs mainnet transactions");
    return true;
  }
  function freighterSigner(api, address) {
    if (!api) throw new Error("Freighter not detected");
    if (!isAccountId(address)) throw new Error("Freighter address must be a G… account");
    return {
      address: address, kind: "freighter",
      signAuthEntry: function (entryBytes, expirationLedger) {
        if (typeof api.signAuthEntry !== "function")
          return Promise.reject(new Error(
            "this Freighter version has no signAuthEntry; sign as transaction source instead"));
        /* Set the expiration before asking the wallet to sign, so the
         * payload it signs is the payload that executes. */
        var parsed = parseAuthEntry(entryBytes);
        var prepared = buildAuthEntry(parsed, expirationLedger, null);
        return Promise.resolve(api.signAuthEntry(bytesToBase64(prepared), {
          address: address, networkPassphrase: NETWORK_PASSPHRASE
        })).then(function (resp) { return base64ToBytes(normalizeSignedXdr(resp)); });
      },
      signEnvelope: function (txBytes) {
        var unsigned = bytesToBase64(envelopeXdr(txBytes, []));
        return Promise.resolve(api.signTransaction(unsigned, {
          address: address, networkPassphrase: NETWORK_PASSPHRASE
        })).then(normalizeSignedXdr);
      }
    };
  }

  /* ---------------- checkout domain ---------------- */
  function parseUnits(text, decimals) {
    var d = decimals == null ? 7 : decimals;
    var s = String(text == null ? "" : text).trim();
    if (!/^\d+(\.\d+)?$/.test(s)) throw new Error("amount must be a positive decimal: " + text);
    var parts = s.split("."), frac = (parts[1] || "");
    if (frac.length > d) throw new Error("too many decimal places (max " + d + ")");
    var units = BigInt(parts[0]) * (10n ** BigInt(d)) +
      BigInt(frac.padEnd(d, "0") || "0");
    if (units <= 0n) throw new Error("amount must be greater than zero");
    return units;
  }
  function formatUnits(amount, decimals) {
    var d = decimals == null ? 7 : decimals;
    var neg = amount < 0n, v = neg ? -amount : amount;
    var base = 10n ** BigInt(d);
    var whole = v / base;
    var frac = (v % base).toString().padStart(d, "0").replace(/0+$/, "");
    return (neg ? "-" : "") + whole.toString() + (frac ? "." + frac : "");
  }
  /* Exact split: floor per stage, dust in the last stage, total exact. */
  function splitMilestones(priceUnits, pcts) {
    var price = BigInt(priceUnits);
    if (price <= 0n) throw new Error("price must be greater than zero");
    var list = pcts || MILESTONE_PCTS;
    if (!list.length || list.some(function (p) { return !Number.isInteger(p) || p <= 0; }))
      throw new Error("milestone percentages must be positive integers");
    if (list.reduce(function (a, p) { return a + p; }, 0) !== 100)
      throw new Error("milestone percentages must sum to 100");
    var amounts = list.map(function (p) { return price * BigInt(p) / 100n; });
    amounts[amounts.length - 1] += price - amounts.reduce(function (a, v) { return a + v; }, 0n);
    if (amounts.some(function (a) { return a <= 0n; }))
      throw new Error("price too small to split into positive milestones");
    return amounts;
  }
  function validateCheckout(input) {
    var errors = [];
    ["buyer", "seller", "arbitrator"].forEach(function (role) {
      if (!isAccountId(input[role])) errors.push(role + " must be a G… account address");
    });
    if (errors.length) return { ok: false, errors: errors };
    if (input.buyer === input.seller) errors.push("buyer and seller must differ (SameParty)");
    if (input.arbitrator === input.buyer || input.arbitrator === input.seller)
      errors.push("arbitrator must differ from buyer and seller (SameParty)");
    if (!isContractId(input.contractId)) errors.push("escrow contract must be a C… contract id");
    if (!isContractId(input.token)) errors.push("token must be a C… SAC contract id");
    try { splitMilestones(BigInt(input.priceUnits), input.pcts); }
    catch (e) { errors.push(e.message); }
    if (!(input.refundAfter > 0)) errors.push("refund deadline must be a future timestamp");
    if (!(input.challengeWindow >= 0)) errors.push("challenge window cannot be negative");
    return { ok: errors.length === 0, errors: errors };
  }
  function evidenceHash(text) { return bytesToHex(sha256(utf8(text))); }
  function explorerTx(hash) { return EXPLORER + "/tx/" + hash; }
  function explorerContract(id) { return EXPLORER + "/contract/" + id; }
  function explorerAddress(addr) {
    return EXPLORER + (addr && addr[0] === "C" ? "/contract/" : "/account/") + addr;
  }
  function truncateMiddle(s, head, tail) {
    s = String(s); head = head || 8; tail = tail || 6;
    return s.length <= head + tail + 1 ? s : s.slice(0, head) + "…" + s.slice(-tail);
  }

  /* Contract call descriptors (fn + ScVal args), mirroring lib.rs. */
  function addrArg(a) { return { type: "address", value: a }; }
  function createMilestoneCall(o) {
    return { fn: "create_milestone_escrow", args: [
      addrArg(o.buyer), addrArg(o.seller), addrArg(o.arbitrator), addrArg(o.token),
      { type: "vec", value: o.milestoneAmounts.map(function (a) {
        return { type: "i128", value: BigInt(a) }; }) },
      { type: "u64", value: BigInt(o.releaseAfter || 0) },
      { type: "u64", value: BigInt(o.refundAfter) },
      { type: "u64", value: BigInt(o.challengeWindow || 0) }
    ] };
  }
  function deliverMilestoneCall(id, milestone, hashHex) {
    if (!/^[0-9a-fA-F]{64}$/.test(hashHex))
      throw new Error("deliverable hash must be 32 bytes hex");
    return { fn: "deliver_milestone", args: [
      { type: "u64", value: BigInt(id) },
      { type: "u32", value: milestone },
      { type: "bytes", value: hashHex.toLowerCase() } ] };
  }
  function approveMilestoneCall(id, milestone) {
    return { fn: "approve_milestone", args: [
      { type: "u64", value: BigInt(id) }, { type: "u32", value: milestone } ] };
  }
  function claimMilestoneCall(id, milestone) {
    return { fn: "claim_milestone", args: [
      { type: "u64", value: BigInt(id) }, { type: "u32", value: milestone } ] };
  }
  function disputeCall(id, caller) {
    return { fn: "dispute", args: [
      { type: "u64", value: BigInt(id) }, addrArg(caller) ] };
  }
  function ruleCall(id, caller, sellerBps) {
    if (!Number.isInteger(sellerBps) || sellerBps < 0 || sellerBps > 10000)
      throw new Error("seller bps must be an integer 0..10000 (InvalidSplit)");
    return { fn: "rule", args: [
      { type: "u64", value: BigInt(id) }, addrArg(caller),
      { type: "u32", value: sellerBps } ] };
  }
  function refundCall(id) {
    return { fn: "refund", args: [{ type: "u64", value: BigInt(id) }] };
  }
  function getEscrowCall(id) {
    return { fn: "get", args: [{ type: "u64", value: BigInt(id) }] };
  }
  function countCall() { return { fn: "count", args: [] }; }

  /* Normalize a decoded get() map into the UI/evidence shape. */
  function enumName(v) { return Array.isArray(v) && typeof v[0] === "string" ? v[0] : String(v); }
  function normalizeEscrow(val) {
    if (!val || typeof val !== "object" || !Array.isArray(val.milestones))
      throw new Error("escrow value is not a milestone escrow map");
    return {
      client: val.client, freelancer: val.freelancer,
      arbitrator: val.arbitrator || null, token: val.token,
      amount: val.amount, releasedAmount: val.released_amount,
      lockedAmount: val.amount - val.released_amount,
      status: enumName(val.status),
      challengeWindow: val.challenge_window,
      releaseAfter: val.release_after, refundAfter: val.refund_after,
      milestones: val.milestones.map(function (m, i) {
        return { index: i, amount: m.amount, status: enumName(m.status),
                 deliverableHash: m.deliverable_hash || "",
                 deliveredAt: m.delivered_at };
      })
    };
  }
  /* Which actions the contract would accept next, per role — mirrors
   * lib.rs guards so the UI never offers a doomed transaction. */
  function nextActions(escrow, role, nowSeconds) {
    var actions = [];
    if (!escrow) return actions;
    var live = escrow.status === "Funded" || escrow.status === "Delivered";
    escrow.milestones.forEach(function (m) {
      if (live && role === "seller" && m.status === "Pending")
        actions.push({ action: "deliver", milestone: m.index });
      if (escrow.status === "Delivered" && role === "buyer" && m.status === "Delivered")
        actions.push({ action: "approve", milestone: m.index });
      if (escrow.status === "Delivered" && role === "seller" && m.status === "Delivered" &&
          m.deliveredAt != null &&
          BigInt(nowSeconds) >= m.deliveredAt + escrow.challengeWindow &&
          BigInt(nowSeconds) >= escrow.releaseAfter)
        actions.push({ action: "claim", milestone: m.index });
    });
    if (live && escrow.arbitrator && (role === "buyer" || role === "seller"))
      actions.push({ action: "dispute" });
    if (escrow.status === "Disputed" && role === "arbitrator")
      actions.push({ action: "rule" });
    var anyDelivered = escrow.milestones.some(function (m) { return m.status === "Delivered"; });
    if (live && role === "buyer" && !anyDelivered &&
        BigInt(nowSeconds) >= escrow.refundAfter)
      actions.push({ action: "refund" });
    return actions;
  }
  /* Arbitrator split preview: floor to seller, dust to buyer (rule()). */
  function splitPreview(lockedUnits, sellerBps) {
    if (!Number.isInteger(sellerBps) || sellerBps < 0 || sellerBps > 10000)
      throw new Error("seller bps must be an integer 0..10000");
    var locked = BigInt(lockedUnits);
    var seller = locked * BigInt(sellerBps) / 10000n;
    return { seller: seller, buyer: locked - seller };
  }

  var api = {
    RPC_URL: RPC_URL, HORIZON_URL: HORIZON_URL, FRIENDBOT_URL: FRIENDBOT_URL,
    NETWORK_PASSPHRASE: NETWORK_PASSPHRASE, EXPLORER: EXPLORER,
    ESCROW_CONTRACT: ESCROW_CONTRACT, NATIVE_SAC: NATIVE_SAC, USDC_SAC: USDC_SAC,
    MILESTONE_PCTS: MILESTONE_PCTS, MILESTONE_LABELS: MILESTONE_LABELS,
    INCLUSION_FEE: INCLUSION_FEE, ERROR_NAMES: ERROR_NAMES,
    utf8: utf8, concatBytes: concatBytes, bytesToHex: bytesToHex,
    hexToBytes: hexToBytes, bytesToBase64: bytesToBase64,
    base64ToBytes: base64ToBytes, bytesEqual: bytesEqual,
    sha256: sha256, sha512: sha512,
    base32Decode: base32Decode, base32Encode: base32Encode, crc16: crc16,
    strkeyEncode: strkeyEncode, strkeyDecode: strkeyDecode,
    isAccountId: isAccountId, isContractId: isContractId, isSecretSeed: isSecretSeed,
    ed25519PublicKey: ed25519PublicKey, ed25519Sign: ed25519Sign,
    ed25519Verify: ed25519Verify, keypairFromSeed: keypairFromSeed,
    keypairFromSecretSeed: keypairFromSecretSeed,
    generateTestKeypair: generateTestKeypair, defaultRandomBytes: defaultRandomBytes,
    generateRoleKeys: generateRoleKeys,
    Writer: Writer, Reader: Reader, writeScAddress: writeScAddress,
    readScAddress: readScAddress, encodeScVal: encodeScVal, writeScVal: writeScVal,
    readScVal: readScVal, compareScValDesc: compareScValDesc,
    decodeScVal: decodeScVal, decodeScValBase64: decodeScValBase64,
    networkId: networkId, buildInvokeTransaction: buildInvokeTransaction,
    envelopeXdr: envelopeXdr, transactionSignaturePayload: transactionSignaturePayload,
    signTransaction: signTransaction, transactionHash: transactionHash,
    parseAuthEntry: parseAuthEntry, accountSignatureScVal: accountSignatureScVal,
    authSignaturePayload: authSignaturePayload, buildAuthEntry: buildAuthEntry,
    signAuthEntry: signAuthEntry,
    rpcCall: rpcCall, getLatestLedger: getLatestLedger,
    ledgerKeyAccount: ledgerKeyAccount, parseAccountEntry: parseAccountEntry,
    getAccount: getAccount, contractErrorName: contractErrorName,
    simulationError: simulationError, simulateInvoke: simulateInvoke,
    assembleInvoke: assembleInvoke, submitTransaction: submitTransaction,
    defaultSleep: defaultSleep, pollTransaction: pollTransaction,
    invokeContract: invokeContract, readContract: readContract,
    friendbotFund: friendbotFund, horizonAccount: horizonAccount,
    testKeySigner: testKeySigner,
    freighterApi: freighterApi, freighterError: freighterError,
    normalizeFreighterAddress: normalizeFreighterAddress,
    normalizeSignedXdr: normalizeSignedXdr,
    freighterIsConnected: freighterIsConnected, freighterConnect: freighterConnect,
    freighterNetwork: freighterNetwork, assertTestnetNetwork: assertTestnetNetwork,
    freighterSigner: freighterSigner,
    parseUnits: parseUnits, formatUnits: formatUnits,
    splitMilestones: splitMilestones, validateCheckout: validateCheckout,
    evidenceHash: evidenceHash, explorerTx: explorerTx,
    explorerContract: explorerContract, explorerAddress: explorerAddress,
    truncateMiddle: truncateMiddle,
    createMilestoneCall: createMilestoneCall,
    deliverMilestoneCall: deliverMilestoneCall,
    approveMilestoneCall: approveMilestoneCall,
    claimMilestoneCall: claimMilestoneCall, disputeCall: disputeCall,
    ruleCall: ruleCall, refundCall: refundCall, getEscrowCall: getEscrowCall,
    countCall: countCall, enumName: enumName, normalizeEscrow: normalizeEscrow,
    nextActions: nextActions, splitPreview: splitPreview
  };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  global.CheckoutCore = api;
})(typeof window !== "undefined" ? window : globalThis);
