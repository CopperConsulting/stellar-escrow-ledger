/* Marketplace onchain checkout core tests (node --test).
 * Every exported function of docs/app/checkout/checkout.js is exercised
 * (enforced by the export-coverage test below), including negative
 * controls: tampered signatures, wrong-party auth entries, simulation
 * contract errors, Freighter wrong-network, doomed-action mirroring.
 * Crypto is cross-checked against RFC 8032 vectors and Node's crypto;
 * RPC is a fixture fetch (live proof is scripts/marketplace_onchain_live.cjs). */
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const crypto = require("crypto");
const fs = require("fs");
const path = require("path");
const C = require("../../docs/app/checkout/checkout.js");
const driver = require("../../scripts/marketplace_onchain_live.cjs");

const ROOT = path.join(__dirname, "..", "..");
const seed1 = C.hexToBytes(
  "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60");
const kp1 = C.keypairFromSeed(seed1); /* RFC 8032 TEST 1 */
const kp2 = C.keypairFromSeed(C.sha256(C.utf8("seller-seed")));
const kp3 = C.keypairFromSeed(C.sha256(C.utf8("arbitrator-seed")));

test("export coverage: every core function has a named test below", () => {
  const covered = new Set([
    "utf8","concatBytes","bytesToHex","hexToBytes","bytesToBase64",
    "base64ToBytes","bytesEqual","sha256","sha512","base32Decode",
    "base32Encode","crc16","strkeyEncode","strkeyDecode","isAccountId",
    "isContractId","isSecretSeed","ed25519PublicKey","ed25519Sign",
    "ed25519Verify","keypairFromSeed","keypairFromSecretSeed",
    "generateTestKeypair","defaultRandomBytes","generateRoleKeys",
    "Writer","Reader","writeScAddress","readScAddress","encodeScVal",
    "writeScVal","readScVal","compareScValDesc","decodeScVal","decodeScValBase64",
    "networkId","buildInvokeTransaction","envelopeXdr",
    "transactionSignaturePayload","signTransaction","transactionHash",
    "parseAuthEntry","accountSignatureScVal","authSignaturePayload",
    "buildAuthEntry","signAuthEntry","rpcCall","getLatestLedger",
    "ledgerKeyAccount","parseAccountEntry","getAccount",
    "contractErrorName","simulationError","simulateInvoke",
    "assembleInvoke","submitTransaction","defaultSleep",
    "pollTransaction","invokeContract","readContract","friendbotFund",
    "horizonAccount","testKeySigner","freighterApi","freighterError",
    "normalizeFreighterAddress","normalizeSignedXdr",
    "freighterIsConnected","freighterConnect","freighterNetwork",
    "assertTestnetNetwork","freighterSigner","parseUnits","formatUnits",
    "splitMilestones","validateCheckout","evidenceHash","explorerTx",
    "explorerContract","explorerAddress","truncateMiddle",
    "createMilestoneCall","deliverMilestoneCall","approveMilestoneCall",
    "claimMilestoneCall","disputeCall","ruleCall","refundCall",
    "getEscrowCall","countCall","enumName","normalizeEscrow",
    "nextActions","splitPreview",
  ]);
  for (const [name, value] of Object.entries(C)) {
    if (typeof value === "function")
      assert.ok(covered.has(name), "untested export: " + name);
  }
  assert.equal(C.ESCROW_CONTRACT.length, 56);
  assert.ok(C.isContractId(C.NATIVE_SAC) && C.isContractId(C.USDC_SAC));
  assert.deepEqual(C.MILESTONE_PCTS, [30, 40, 30]);
  assert.equal(C.MILESTONE_LABELS.length, 3);
  assert.equal(Object.keys(C.ERROR_NAMES).length, 22);
});

test("bytes/hex/base64 roundtrip and reject garbage", () => {
  assert.equal(C.bytesToHex(C.utf8("abc")), "616263");
  assert.deepEqual([...C.hexToBytes("0x00ff10")], [0, 255, 16]);
  assert.throws(() => C.hexToBytes("xyz"), /invalid hex/);
  assert.throws(() => C.hexToBytes("abc"), /invalid hex/);
  const joined = C.concatBytes([C.utf8("a"), C.utf8("bc"), new Uint8Array(0)]);
  assert.equal(C.bytesToHex(joined), "616263");
  const b64 = C.bytesToBase64(joined);
  assert.equal(b64, Buffer.from("abc").toString("base64"));
  assert.deepEqual([...C.base64ToBytes(b64)], [97, 98, 99]);
  assert.ok(C.bytesEqual(joined, C.utf8("abc")));
  assert.ok(!C.bytesEqual(joined, C.utf8("abd")));
  assert.ok(!C.bytesEqual(joined, C.utf8("ab")));
});

test("sha256/sha512 match FIPS vectors and Node crypto", () => {
  assert.equal(C.bytesToHex(C.sha256(C.utf8("abc"))),
    "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
  assert.equal(C.bytesToHex(C.sha256(new Uint8Array(0))),
    "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855");
  assert.equal(C.bytesToHex(C.sha512(C.utf8("abc"))),
    crypto.createHash("sha512").update("abc").digest("hex"));
  const long = crypto.randomBytes(1000);
  assert.equal(C.bytesToHex(C.sha256(long)),
    crypto.createHash("sha256").update(long).digest("hex"));
  assert.equal(C.bytesToHex(C.sha512(long)),
    crypto.createHash("sha512").update(long).digest("hex"));
  assert.equal(C.bytesToHex(C.networkId()),
    "cee0302d59844d32bdca915c8203dd44b33fbb7edc19051ea37abedf28ecd472");
  assert.equal(C.evidenceHash("abc"),
    "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
});

test("strkey/base32/crc16 roundtrip, kinds, checksum negative control", () => {
  assert.equal(C.base32Encode(C.utf8("hello")), "NBSWY3DP");
  assert.equal(Buffer.from(C.base32Decode("NBSWY3DP")).toString(), "hello");
  assert.throws(() => C.base32Decode("NBSW!"), /invalid base32/);
  assert.equal(C.crc16(C.utf8("123456789")), 0x31c3); /* XMODEM check value */
  assert.ok(C.isAccountId(kp1.address));
  assert.ok(C.isSecretSeed(kp1.secret));
  assert.ok(C.isContractId(C.ESCROW_CONTRACT));
  assert.ok(!C.isAccountId(C.ESCROW_CONTRACT));
  assert.ok(!C.isContractId(kp1.address));
  assert.ok(!C.isAccountId("GARBAGE"));
  assert.ok(!C.isAccountId(null));
  const decoded = C.strkeyDecode(kp1.address);
  assert.equal(decoded.kind, "account");
  assert.deepEqual([...decoded.payload], [...kp1.publicKey]);
  assert.equal(C.strkeyEncode("account", decoded.payload), kp1.address);
  const tampered = kp1.address.slice(0, 10) +
    (kp1.address[10] === "A" ? "B" : "A") + kp1.address.slice(11);
  assert.throws(() => C.strkeyDecode(tampered), /checksum/);
  assert.throws(() => C.strkeyEncode("bogus", decoded.payload), /unknown strkey/);
  assert.throws(() => C.strkeyEncode("account", new Uint8Array(3)), /32 bytes/);
});

test("Ed25519 RFC 8032 vector, Node cross-verify, tamper negatives", () => {
  assert.equal(C.bytesToHex(kp1.publicKey),
    "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a");
  const sig = C.ed25519Sign(seed1, new Uint8Array(0));
  assert.equal(C.bytesToHex(sig),
    "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155" +
    "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b");
  assert.ok(C.ed25519Verify(kp1.publicKey, new Uint8Array(0), sig));
  const nodePub = crypto.createPublicKey({ format: "jwk", key: {
    kty: "OKP", crv: "Ed25519",
    x: Buffer.from(kp1.publicKey).toString("base64url") } });
  assert.ok(crypto.verify(null, Buffer.alloc(0), nodePub, Buffer.from(sig)));
  const msg = C.utf8("fund escrow 7");
  const sig2 = C.ed25519Sign(kp2.seed, msg);
  assert.ok(C.ed25519Verify(kp2.publicKey, msg, sig2));
  assert.ok(!C.ed25519Verify(kp2.publicKey, C.utf8("fund escrow 8"), sig2));
  assert.ok(!C.ed25519Verify(kp1.publicKey, msg, sig2));
  const bad = sig2.slice(); bad[40] ^= 1;
  assert.ok(!C.ed25519Verify(kp2.publicKey, msg, bad));
  assert.ok(!C.ed25519Verify(kp2.publicKey, msg, sig2.slice(0, 63)));
  assert.throws(() => C.ed25519Sign(new Uint8Array(3), msg), /32 bytes/);
  assert.throws(() => C.ed25519PublicKey(new Uint8Array(0)), /32 bytes/);
  assert.deepEqual(C.keypairFromSecretSeed(kp1.secret).address, kp1.address);
  assert.throws(() => C.keypairFromSecretSeed(kp1.address), /secret seed/);
});

test("test key generation: injected randomness, role keys distinct", () => {
  let n = 0;
  const rnd = (len) => new Uint8Array(len).fill(++n);
  const a = C.generateTestKeypair(rnd);
  assert.ok(C.isAccountId(a.address) && C.isSecretSeed(a.secret));
  assert.throws(() => C.generateTestKeypair(null), /randomBytes/);
  assert.throws(() => C.generateTestKeypair(() => new Uint8Array(3)), /32 bytes/);
  const roles = C.generateRoleKeys(rnd);
  const addrs = [roles.buyer.address, roles.seller.address, roles.arbitrator.address];
  assert.equal(new Set(addrs).size, 3);
  const real = C.defaultRandomBytes(32);
  assert.equal(real.length, 32);
  assert.notDeepEqual([...C.defaultRandomBytes(32)], [...real]);
});

test("XDR Writer/Reader roundtrip incl. range negatives", () => {
  const w = new C.Writer();
  w.i32(-5); w.u32(4294967295); w.u64(18446744073709551615n);
  w.i64(-9223372036854775808n); w.str("count"); w.opaque(new Uint8Array([1, 2, 3]));
  w.fixed(new Uint8Array([9, 9])); w.raw(new Uint8Array([7]));
  const r = new C.Reader(w.build());
  assert.equal(r.i32(), -5);
  assert.equal(r.u32(), 4294967295);
  assert.equal(r.u64(), 18446744073709551615n);
  assert.equal(r.i64(), -9223372036854775808n);
  assert.equal(r.str(), "count");
  assert.deepEqual([...r.opaque()], [1, 2, 3]);
  assert.deepEqual([...r.fixed(2)], [9, 9]);
  assert.deepEqual([...r.raw(1)], [7]);
  assert.ok(r.done());
  assert.equal(r.rest().length, 0);
  assert.throws(() => new C.Writer().u32(-1), /u32 out of range/);
  assert.throws(() => new C.Writer().u64(-1n), /u64 out of range/);
  assert.throws(() => new C.Writer().i64(1n << 63n), /i64 out of range/);
  assert.throws(() => new C.Reader(new Uint8Array(2)).i32(), /truncated/);
});

test("ScVal encode/decode every descriptor type + exact bytes", () => {
  const cases = [
    [{ type: "void" }, null],
    [{ type: "bool", value: true }, true],
    [{ type: "u32", value: 7000 }, 7000],
    [{ type: "i32", value: -3 }, -3],
    [{ type: "u64", value: 42n }, 42n],
    [{ type: "i64", value: -42n }, -42n],
    [{ type: "i128", value: -1000000n }, -1000000n],
    [{ type: "i128", value: (1n << 100n) + 5n }, (1n << 100n) + 5n],
    [{ type: "symbol", value: "approve_milestone" }, "approve_milestone"],
    [{ type: "string", value: "hello" }, "hello"],
    [{ type: "bytes", value: "deadbeef" }, "deadbeef"],
    [{ type: "address", value: kp1.address }, kp1.address],
    [{ type: "address", value: C.ESCROW_CONTRACT }, C.ESCROW_CONTRACT],
    [{ type: "vec", value: [{ type: "u32", value: 1 },
                             { type: "symbol", value: "x" }] }, [1, "x"]],
  ];
  for (const [desc, expected] of cases)
    assert.deepEqual(C.decodeScVal(C.encodeScVal(desc)), expected, desc.type);
  /* exact wire bytes: u32 7000, symbol "count" */
  assert.equal(C.bytesToHex(C.encodeScVal({ type: "u32", value: 7000 })),
    "0000000300001b58");
  assert.equal(C.bytesToHex(C.encodeScVal({ type: "symbol", value: "count" })),
    "0000000f00000005636f756e74000000");
  const map = C.decodeScVal(C.encodeScVal({ type: "map", value: [
    [{ type: "symbol", value: "signature" }, { type: "bytes", value: "aa" }],
    [{ type: "symbol", value: "public_key" }, { type: "bytes", value: "bb" }],
  ] }));
  assert.deepEqual(map, { public_key: "bb", signature: "aa" });
  /* canonical order by key value: public_key before signature even
   * though its length prefix is larger (host InvalidInput otherwise) */
  const mapBytes = C.bytesToHex(C.encodeScVal({ type: "map", value: [
    [{ type: "symbol", value: "signature" }, { type: "bytes", value: "aa" }],
    [{ type: "symbol", value: "public_key" }, { type: "bytes", value: "bb" }],
  ] }));
  assert.ok(mapBytes.indexOf("7075626c69635f6b6579") <
            mapBytes.indexOf("7369676e6174757265"));
  assert.ok(C.compareScValDesc({ type: "symbol", value: "public_key" },
                               { type: "symbol", value: "signature" }) < 0);
  assert.ok(C.compareScValDesc({ type: "u32", value: 2 },
                               { type: "symbol", value: "a" }) < 0);
  assert.equal(C.decodeScValBase64(
    C.bytesToBase64(C.encodeScVal({ type: "u64", value: 7n }))), 7n);
  const w = new C.Writer(); C.writeScVal(w, { type: "u32", value: 1 });
  assert.equal(C.readScVal(new C.Reader(w.build())), 1);
  const wa = new C.Writer(); C.writeScAddress(wa, kp1.address);
  assert.equal(C.readScAddress(new C.Reader(wa.build())), kp1.address);
  assert.throws(() => C.encodeScVal({ type: "symbol", value: "bad-symbol!" }),
    /invalid Soroban symbol/);
  assert.throws(() => C.encodeScVal({ type: "nope" }), /unsupported/);
  assert.throws(() => C.encodeScVal({ type: "i128", value: 1n << 127n }),
    /i128 out of range/);
  assert.throws(() => C.decodeScVal(new Uint8Array([0, 0, 0, 99])),
    /unsupported ScVal type/);
});

test("invoke transaction structure, envelope type 2, signing payload", () => {
  const tx = C.buildInvokeTransaction({
    source: kp1.address, sequence: 123n, fee: 500,
    contractId: C.ESCROW_CONTRACT, fn: "count", args: [],
  });
  const r = new C.Reader(tx);
  assert.equal(r.i32(), 0); /* muxed ed25519 */
  assert.deepEqual([...r.fixed(32)], [...kp1.publicKey]);
  assert.equal(r.u32(), 500);
  assert.equal(r.i64(), 123n);
  const env = C.envelopeXdr(tx, []);
  assert.equal(new C.Reader(env).i32(), 2); /* ENVELOPE_TYPE_TX */
  /* payload = sha256(preimage) cross-checked with Node crypto */
  const pre = new C.Writer();
  pre.fixed(C.networkId()); pre.i32(2); pre.fixed(tx);
  const expect = crypto.createHash("sha256").update(pre.build()).digest("hex");
  assert.equal(C.transactionHash(tx), expect);
  assert.equal(C.bytesToHex(C.transactionSignaturePayload(tx)), expect);
  const signed = C.signTransaction(tx, kp1);
  const sr = new C.Reader(signed);
  assert.equal(sr.i32(), 2);
  sr.fixed(tx.length);
  assert.equal(sr.i32(), 1); /* one signature */
  const hint = sr.fixed(4);
  assert.deepEqual([...hint], [...kp1.publicKey.slice(28)]);
  const sig = sr.opaque();
  assert.ok(C.ed25519Verify(kp1.publicKey,
    C.transactionSignaturePayload(tx), sig));
  assert.throws(() => C.buildInvokeTransaction({
    source: "nope", sequence: 1n, contractId: C.ESCROW_CONTRACT, fn: "count",
  }), /G… account/);
  assert.throws(() => C.buildInvokeTransaction({
    source: kp1.address, sequence: 0n, contractId: C.ESCROW_CONTRACT, fn: "count",
  }), /sequence/);
  assert.throws(() => C.envelopeXdr(tx, [{ hint: new Uint8Array(2),
    signature: new Uint8Array(64) }]), /hint/);
});

/* Build a recording-mode auth entry fixture (address credentials). */
function authEntryFixture(address, nonce) {
  const root = new C.Writer();
  root.i32(0); /* contract fn */
  C.writeScAddress(root, C.ESCROW_CONTRACT);
  root.str("create_milestone_escrow"); root.i32(0); root.i32(0);
  const parsed = { credentialsType: "address", address, nonce,
                   rootInvocation: root.build() };
  return C.buildAuthEntry(parsed, 0, null);
}

test("auth entries: parse/build/sign, wrong-party negative", () => {
  const entry = authEntryFixture(kp1.address, 987654321n);
  const parsed = C.parseAuthEntry(entry);
  assert.equal(parsed.credentialsType, "address");
  assert.equal(parsed.address, kp1.address);
  assert.equal(parsed.nonce, 987654321n);
  assert.equal(parsed.expirationLedger, 0);
  assert.equal(parsed.signature, null);
  const signed = C.signAuthEntry(entry, kp1, 6513000);
  const reparsed = C.parseAuthEntry(signed);
  assert.equal(reparsed.expirationLedger, 6513000);
  const sigMap = reparsed.signature[0];
  assert.equal(sigMap.public_key, C.bytesToHex(kp1.publicKey));
  const payload = C.authSignaturePayload(987654321n, 6513000,
    parsed.rootInvocation);
  assert.ok(C.ed25519Verify(kp1.publicKey, payload,
    C.hexToBytes(sigMap.signature)));
  assert.throws(() => C.signAuthEntry(entry, kp2, 6513000), /not/);
  const srcEntry = C.buildAuthEntry(
    { credentialsType: "sourceAccount", rootInvocation: parsed.rootInvocation },
    0, null);
  assert.equal(C.parseAuthEntry(srcEntry).credentialsType, "sourceAccount");
  assert.deepEqual([...C.signAuthEntry(srcEntry, kp2, 1)], [...srcEntry]);
  const scval = C.decodeScVal(C.accountSignatureScVal(
    kp1.publicKey, new Uint8Array(64).fill(7)));
  assert.equal(scval[0].public_key, C.bytesToHex(kp1.publicKey));
  assert.throws(() => C.parseAuthEntry(new Uint8Array([0, 0, 0, 9])),
    /credentials type/);
});

/* Fixture RPC: account entry, simulation (source-account auth +
 * transactionData), send, get. Records every call for assertions. */
function accountEntryB64(address, balance, seq) {
  const w = new C.Writer();
  w.i32(0); w.i32(0); w.fixed(C.strkeyDecode(address).payload);
  w.i64(balance); w.i64(seq); w.u32(0);
  return C.bytesToBase64(w.build());
}
function fakeRpc(opts) {
  opts = opts || {};
  const calls = [];
  const fetchFn = async (url, init) => {
    if (String(url).includes("friendbot"))
      return { ok: opts.friendbotOk !== false, status: opts.friendbotOk === false ? 400 : 200,
               json: async () => ({}) };
    if (String(url).includes("/accounts/")) {
      if (opts.horizon404) return { ok: false, status: 404, json: async () => ({}) };
      return { ok: true, status: 200, json: async () => ({
        sequence: "123", balances: [{ asset_type: "native", balance: "9999.5" }] }) };
    }
    const body = JSON.parse(init.body);
    calls.push(body.method);
    const reply = (result) => ({ ok: true, status: 200,
      json: async () => ({ jsonrpc: "2.0", id: 1, result }) });
    switch (body.method) {
      case "getLatestLedger":
        return reply({ sequence: 6513000, closeTime: "1798588000", protocolVersion: 30 });
      case "getLedgerEntries": {
        const addr = opts.accountAddress || kp1.address;
        return reply({ latestLedger: 6513000, entries: opts.noAccount ? [] :
          [{ xdr: accountEntryB64(addr, 100000000000n, 27972413329244160n) }] });
      }
      case "simulateTransaction": {
        if (opts.simError) return reply({ error: opts.simError, latestLedger: 6513000 });
        const auth = (opts.authEntries || []).map((e) => C.bytesToBase64(e));
        return reply({
          latestLedger: 6513000, minResourceFee: "12345",
          transactionData: C.bytesToBase64(new Uint8Array(32)),
          results: [{ auth, xdr: C.bytesToBase64(
            C.encodeScVal({ type: "u64", value: 7n })) }],
          ...(opts.restore ? { restorePreamble: { transactionData: "x" } } : {}),
        });
      }
      case "sendTransaction":
        return reply(opts.sendError
          ? { status: "ERROR", hash: "ab".repeat(32), errorResultXdr: "AAAA" }
          : { status: "PENDING", hash: "ab".repeat(32), latestLedger: 6513000 });
      case "getTransaction":
        return reply({ status: opts.txStatus || "SUCCESS", ledger: 6513001,
          returnValue: C.bytesToBase64(C.encodeScVal({ type: "u64", value: 7n })) });
      default: throw new Error("unexpected method " + body.method);
    }
  };
  return { fetchFn, calls };
}

test("rpcCall/getLatestLedger/account reads + error paths", async () => {
  const { fetchFn, calls } = fakeRpc();
  const ledger = await C.getLatestLedger(fetchFn);
  assert.deepEqual(ledger, { sequence: 6513000, closeTime: 1798588000,
                             protocolVersion: 30 });
  const key = C.ledgerKeyAccount(kp1.address);
  const kr = new C.Reader(C.base64ToBytes(key));
  assert.equal(kr.i32(), 0); assert.equal(kr.i32(), 0);
  assert.throws(() => C.ledgerKeyAccount(C.ESCROW_CONTRACT), /G… account/);
  const acct = await C.getAccount(fetchFn, kp1.address);
  assert.equal(acct.balance, 100000000000n);
  assert.equal(acct.sequence, 27972413329244160n);
  assert.equal(C.parseAccountEntry(
    accountEntryB64(kp2.address, 5n, 9n)).address, kp2.address);
  assert.throws(() => C.parseAccountEntry(
    C.bytesToBase64(new Uint8Array([0, 0, 0, 6]))), /account entry/);
  await assert.rejects(C.getAccount(fakeRpc({ noAccount: true }).fetchFn,
    kp1.address), /not found/);
  await assert.rejects(C.rpcCall(async () => ({ ok: false, status: 500 }),
    "getHealth", {}), /HTTP 500/);
  await assert.rejects(C.rpcCall(async () => ({ ok: true, status: 200,
    json: async () => ({ error: { message: "boom" } }) }), "x", {}), /boom/);
  assert.ok(calls.includes("getLatestLedger"));
});

test("simulationError/contractErrorName map lib.rs codes", () => {
  assert.equal(C.contractErrorName(11), "ChallengeWindowOpen");
  assert.equal(C.contractErrorName(99), "ContractError#99");
  assert.deepEqual(C.simulationError({ error: "HostError: Error(Contract, #12)" }),
    { message: "HostError: Error(Contract, #12)", code: 12, name: "NotParty" });
  assert.equal(C.simulationError({}), null);
  assert.equal(C.simulationError(null), null);
  assert.equal(C.simulationError({ error: "other" }).name, null);
});

test("simulate/assemble/submit/poll/invoke/read full fixture flow", async () => {
  const call = { source: kp1.address, contractId: C.ESCROW_CONTRACT,
                 fn: "count", args: [] };
  const { fetchFn, calls } = fakeRpc();
  const sim = await C.simulateInvoke(fetchFn, call);
  assert.equal(sim.sequence, 27972413329244161n);
  const assembled = await C.assembleInvoke(sim, call, C.testKeySigner(kp1));
  assert.equal(assembled.fee, C.INCLUSION_FEE + 12345);
  assert.equal(assembled.retval, 7n);
  const sent = await C.submitTransaction(fetchFn, "AAAA");
  assert.equal(sent.status, "PENDING");
  const done = await C.pollTransaction(fetchFn, sent.hash,
    { attempts: 2, delayMs: 0, sleep: async () => {} });
  assert.equal(done.status, "SUCCESS");
  assert.equal(done.returnValue, 7n);
  const invoked = await C.invokeContract(fetchFn, call, C.testKeySigner(kp1),
    { delayMs: 0, sleep: async () => {} });
  assert.equal(invoked.retval, 7n);
  assert.ok(invoked.explorerUrl.endsWith(invoked.hash));
  assert.equal(await C.readContract(fetchFn, call), 7n);
  assert.ok(calls.filter((m) => m === "simulateTransaction").length >= 3);
  await C.defaultSleep(1);
});

test("assemble/invoke negatives: contract error, restore, auth party", async () => {
  const call = { source: kp1.address, contractId: C.ESCROW_CONTRACT,
                 fn: "approve_milestone", args: [] };
  const errRpc = fakeRpc({ simError: "Error(Contract, #3)" });
  await assert.rejects(
    C.invokeContract(errRpc.fetchFn, call, C.testKeySigner(kp1)),
    (e) => e.contractError === "InvalidState");
  await assert.rejects(C.readContract(errRpc.fetchFn, call), /InvalidState/);
  const restoreRpc = fakeRpc({ restore: true });
  const sim = await C.simulateInvoke(restoreRpc.fetchFn, call);
  await assert.rejects(C.assembleInvoke(sim, call, C.testKeySigner(kp1)),
    /archived/);
  /* address-credential entry for kp2, signer kp1 -> rejected;
   * with kp2 in authSigners -> signed and assembled */
  const entry = authEntryFixture(kp2.address, 5n);
  const authRpc = fakeRpc({ authEntries: [entry] });
  const sim2 = await C.simulateInvoke(authRpc.fetchFn, call);
  await assert.rejects(C.assembleInvoke(sim2, call, C.testKeySigner(kp1)),
    /needs a signature from/);
  const ok = await C.assembleInvoke(sim2, call, C.testKeySigner(kp1),
    { [kp2.address]: C.testKeySigner(kp2) });
  assert.equal(ok.authEntryCount, 1);
  await assert.rejects(C.invokeContract(fakeRpc().fetchFn,
    { ...call, source: kp2.address }, C.testKeySigner(kp1)), /tx source|transaction source/);
  await assert.rejects(C.submitTransaction(
    fakeRpc({ sendError: true }).fetchFn, "AAAA"), /sendTransaction ERROR/);
  await assert.rejects(C.pollTransaction(
    fakeRpc({ txStatus: "NOT_FOUND" }).fetchFn, "ab".repeat(32),
    { attempts: 2, delayMs: 0, sleep: async () => {} }), /still NOT_FOUND/);
});

test("friendbot/horizon/testKeySigner", async () => {
  const { fetchFn } = fakeRpc();
  assert.deepEqual(await C.friendbotFund(fetchFn, kp1.address),
    { address: kp1.address, funded: true });
  assert.equal((await C.friendbotFund(
    fakeRpc({ friendbotOk: false }).fetchFn, kp1.address)).funded, false);
  assert.throws(() => C.friendbotFund(fetchFn, C.ESCROW_CONTRACT), /G…/);
  const acct = await C.horizonAccount(fetchFn, kp1.address);
  assert.equal(acct.nativeBalance, "9999.5");
  assert.equal(await C.horizonAccount(
    fakeRpc({ horizon404: true }).fetchFn, kp1.address), null);
  const signer = C.testKeySigner(kp1);
  assert.equal(signer.kind, "test-key");
  const signedB64 = await signer.signEnvelope(
    C.buildInvokeTransaction({ source: kp1.address, sequence: 1n,
      contractId: C.ESCROW_CONTRACT, fn: "count", args: [] }));
  assert.equal(new C.Reader(C.base64ToBytes(signedB64)).i32(), 2);
  const entry = authEntryFixture(kp1.address, 3n);
  const signedEntry = await signer.signAuthEntry(entry, 6513120);
  assert.equal(C.parseAuthEntry(signedEntry).expirationLedger, 6513120);
});

test("Freighter adapter: detect/normalize/connect/network/sign", async () => {
  assert.equal(C.freighterApi(null), null);
  assert.equal(C.freighterApi({}), null);
  const calls = [];
  const api = {
    isConnected: async () => ({ isConnected: true }),
    requestAccess: async () => ({ address: kp1.address }),
    getNetwork: async () => ({ network: "TESTNET",
      networkPassphrase: C.NETWORK_PASSPHRASE }),
    signTransaction: async (xdr, opts) => {
      calls.push(["signTransaction", opts]);
      return { signedTxXdr: xdr };
    },
    signAuthEntry: async (xdr, opts) => {
      calls.push(["signAuthEntry", opts]);
      return { signedAuthEntry: xdr };
    },
  };
  assert.equal(C.freighterApi({ freighterApi: api }), api);
  assert.equal(C.freighterApi({ freighter: api }), api);
  assert.equal(await C.freighterIsConnected(api), true);
  assert.equal(await C.freighterIsConnected(null), false);
  assert.equal(await C.freighterConnect(api), kp1.address);
  await assert.rejects(C.freighterConnect(null), /not detected/);
  assert.equal(C.normalizeFreighterAddress(kp2.address), kp2.address);
  assert.throws(() => C.normalizeFreighterAddress({ address: "x" }), /no valid/);
  assert.throws(() => C.normalizeFreighterAddress({ error: "denied" }), /denied/);
  assert.equal(C.freighterError({ error: { message: "no" } }).message,
    "Freighter: no");
  assert.equal(C.freighterError({}), null);
  assert.equal(C.normalizeSignedXdr("AAAA"), "AAAA");
  assert.throws(() => C.normalizeSignedXdr({}), /no signed XDR/);
  const net = await C.freighterNetwork(api);
  assert.equal(C.assertTestnetNetwork(net), true);
  assert.throws(() => C.assertTestnetNetwork(
    { network: "PUBLIC", networkPassphrase: "Public Global Stellar Network ; September 2015" }),
    /switch Freighter to Testnet/);
  assert.equal(await C.freighterNetwork({}), null);
  const signer = C.freighterSigner(api, kp1.address);
  assert.equal(signer.kind, "freighter");
  const tx = C.buildInvokeTransaction({ source: kp1.address, sequence: 1n,
    contractId: C.ESCROW_CONTRACT, fn: "count", args: [] });
  const signed = await signer.signEnvelope(tx);
  assert.equal(new C.Reader(C.base64ToBytes(signed)).i32(), 2);
  const entry = authEntryFixture(kp1.address, 9n);
  const prepared = await signer.signAuthEntry(entry, 6513120);
  assert.equal(C.parseAuthEntry(prepared).expirationLedger, 6513120);
  assert.deepEqual(calls.map((c) => c[0]), ["signTransaction", "signAuthEntry"]);
  assert.equal(calls[0][1].networkPassphrase, C.NETWORK_PASSPHRASE);
  assert.throws(() => C.freighterSigner(null, kp1.address), /not detected/);
  await assert.rejects(
    C.freighterSigner({ signTransaction: async () => "AAAA" }, kp1.address)
      .signAuthEntry(entry, 1), /no signAuthEntry/);
});

test("units/split/validate/splitPreview domain rules", () => {
  assert.equal(C.parseUnits("3"), 30000000n);
  assert.equal(C.parseUnits("0.0000001"), 1n);
  assert.equal(C.parseUnits("1.5"), 15000000n);
  assert.throws(() => C.parseUnits("0"), /greater than zero/);
  assert.throws(() => C.parseUnits("-1"), /positive decimal/);
  assert.throws(() => C.parseUnits("1.00000001"), /decimal places/);
  assert.equal(C.formatUnits(30000000n), "3");
  assert.equal(C.formatUnits(1n), "0.0000001");
  assert.equal(C.formatUnits(-15000000n), "-1.5");
  assert.deepEqual(C.splitMilestones(1000000n), [300000n, 400000n, 300000n]);
  assert.deepEqual(C.splitMilestones(101n), [30n, 40n, 31n]); /* dust last */
  assert.equal(C.splitMilestones(999999n).reduce((a, b) => a + b, 0n), 999999n);
  assert.throws(() => C.splitMilestones(100n, [50, 40]), /sum to 100/);
  assert.throws(() => C.splitMilestones(0n), /greater than zero/);
  assert.throws(() => C.splitMilestones(2n), /too small/);
  const good = { buyer: kp1.address, seller: kp2.address,
    arbitrator: kp3.address, contractId: C.ESCROW_CONTRACT,
    token: C.NATIVE_SAC, priceUnits: 1000000n, refundAfter: 999,
    challengeWindow: 60 };
  assert.deepEqual(C.validateCheckout(good), { ok: true, errors: [] });
  const same = C.validateCheckout({ ...good, seller: kp1.address });
  assert.ok(!same.ok && same.errors.join().includes("SameParty"));
  const bad = C.validateCheckout({ ...good, buyer: "x" });
  assert.ok(!bad.ok);
  assert.deepEqual(C.splitPreview(700000n, 7000),
    { seller: 490000n, buyer: 210000n });
  assert.deepEqual(C.splitPreview(3n, 3333), { seller: 0n, buyer: 3n });
  assert.throws(() => C.splitPreview(3n, 10001), /bps/);
  assert.equal(C.truncateMiddle(kp1.address, 4, 4),
    kp1.address.slice(0, 4) + "…" + kp1.address.slice(-4));
  assert.equal(C.truncateMiddle("short"), "short");
  assert.ok(C.explorerTx("ab").endsWith("/tx/ab"));
  assert.ok(C.explorerContract(C.ESCROW_CONTRACT).includes("/contract/"));
  assert.ok(C.explorerAddress(kp1.address).includes("/account/"));
  assert.ok(C.explorerAddress(C.ESCROW_CONTRACT).includes("/contract/"));
});

test("contract call descriptors mirror lib.rs signatures", () => {
  const create = C.createMilestoneCall({
    buyer: kp1.address, seller: kp2.address, arbitrator: kp3.address,
    token: C.NATIVE_SAC, milestoneAmounts: [300000n, 400000n, 300000n],
    releaseAfter: 0, refundAfter: 123, challengeWindow: 60 });
  assert.equal(create.fn, "create_milestone_escrow");
  assert.equal(create.args.length, 8);
  assert.deepEqual(C.decodeScVal(C.encodeScVal(create.args[4])),
    [300000n, 400000n, 300000n]);
  const hash = C.evidenceHash("tracking");
  assert.equal(C.deliverMilestoneCall(7, 1, hash).fn, "deliver_milestone");
  assert.throws(() => C.deliverMilestoneCall(7, 1, "zz"), /32 bytes/);
  assert.equal(C.approveMilestoneCall(7, 0).fn, "approve_milestone");
  assert.equal(C.claimMilestoneCall(7, 0).fn, "claim_milestone");
  assert.equal(C.disputeCall(7, kp1.address).fn, "dispute");
  assert.equal(C.ruleCall(7, kp3.address, 7000).fn, "rule");
  assert.throws(() => C.ruleCall(7, kp3.address, 10001), /InvalidSplit/);
  assert.equal(C.refundCall(7).fn, "refund");
  assert.equal(C.getEscrowCall(7).fn, "get");
  assert.deepEqual(C.countCall(), { fn: "count", args: [] });
  /* every descriptor encodes to valid ScVal bytes */
  for (const call of [create, C.deliverMilestoneCall(7, 1, hash),
      C.approveMilestoneCall(7, 0), C.claimMilestoneCall(7, 0),
      C.disputeCall(7, kp1.address), C.ruleCall(7, kp3.address, 1),
      C.refundCall(7), C.getEscrowCall(7)])
    for (const arg of call.args) assert.ok(C.encodeScVal(arg).length >= 4);
});

function escrowFixture(over) {
  return C.normalizeEscrow(Object.assign({
    client: kp1.address, freelancer: kp2.address, arbitrator: kp3.address,
    token: C.NATIVE_SAC, amount: 1000000n, released_amount: 300000n,
    status: ["Delivered"], challenge_window: 60n, release_after: 0n,
    refund_after: 2000n,
    milestones: [
      { amount: 300000n, status: ["Paid"], deliverable_hash: "aa", delivered_at: 900n },
      { amount: 400000n, status: ["Delivered"], deliverable_hash: "bb", delivered_at: 1000n },
      { amount: 300000n, status: ["Pending"], deliverable_hash: null, delivered_at: null },
    ],
  }, over || {}));
}

test("normalizeEscrow/enumName/nextActions guard mirroring", () => {
  const escrow = escrowFixture();
  assert.equal(escrow.status, "Delivered");
  assert.equal(escrow.lockedAmount, 700000n);
  assert.equal(escrow.milestones[1].status, "Delivered");
  assert.equal(C.enumName(["Funded"]), "Funded");
  assert.throws(() => C.normalizeEscrow({}), /not a milestone/);
  const at = (role, now, e) => C.nextActions(e || escrow, role, now)
    .map((a) => a.action + (a.milestone == null ? "" : a.milestone));
  assert.deepEqual(at("buyer", 1030), ["approve1", "dispute"]);
  assert.deepEqual(at("seller", 1030), ["deliver2", "dispute"]);
  assert.deepEqual(at("seller", 1061), ["claim1", "deliver2", "dispute"]);
  assert.deepEqual(at("arbitrator", 1030), ["dispute"].filter(() => false));
  const disputed = escrowFixture({ status: ["Disputed"] });
  assert.deepEqual(at("arbitrator", 1030, disputed), ["rule"]);
  assert.deepEqual(at("buyer", 1030, disputed), []);
  const funded = escrowFixture({ status: ["Funded"], released_amount: 0n,
    milestones: [{ amount: 1000000n, status: ["Pending"],
                   deliverable_hash: null, delivered_at: null }] });
  assert.deepEqual(at("buyer", 1999, funded), ["dispute"]);
  assert.deepEqual(at("buyer", 2000, funded), ["dispute", "refund"]);
  const released = escrowFixture({ status: ["Released"] });
  assert.deepEqual(at("buyer", 9999, released), []);
  assert.deepEqual(C.nextActions(null, "buyer", 0), []);
});

test("live driver pure helpers: args, expected finals, checks", () => {
  assert.deepEqual(driver.parseArgs([]), { evidence: null });
  assert.deepEqual(driver.parseArgs(["--evidence", "x.json"]),
    { evidence: "x.json" });
  assert.throws(() => driver.parseArgs(["--bogus"]), /unknown/);
  assert.throws(() => driver.parseArgs(["--evidence"]), /needs a path/);
  const expected = driver.expectedFinals();
  assert.equal(expected.dispute.releasedAmount, 790000n);
  assert.deepEqual(driver.checkFinal("happy",
    { status: "Released", releasedAmount: 1000000n, amount: 1000000n },
    expected.happy), []);
  assert.equal(driver.checkFinal("happy",
    { status: "Funded", releasedAmount: 0n, amount: 1000000n },
    expected.happy).length, 2);
  assert.deepEqual(driver.summarizeSteps([
    { hash: "a", behaved: true }, { hash: null, behaved: true }]),
    { steps: 2, submitted: 1, allSucceeded: true });
});

test("checkout page wiring: vendored Vue, core, no CDN, all actions", () => {
  const html = fs.readFileSync(
    path.join(ROOT, "docs/app/checkout/index.html"), "utf8");
  const app = fs.readFileSync(
    path.join(ROOT, "docs/app/checkout/checkout-app.js"), "utf8");
  assert.ok(html.includes("../vendor/vue.global.prod.js"));
  assert.ok(html.includes('src="checkout.js"'));
  assert.ok(html.includes('src="checkout-app.js"'));
  assert.ok(!/<script[^>]+src="http/.test(html), "no CDN scripts");
  for (const needle of ["connectFreighter", "generateKeys", "createEscrow",
      "deliver", "approve", "claim", "dispute", "rule", "refund",
      "friendbot", "Freighter", "testnet"])
    assert.ok(app.toLowerCase().includes(needle.toLowerCase()), needle);
  /* Vue + Tailwind (owner rule 19): utility classes in the template,
   * generated CSS committed, no plain-CSS stylesheet link. */
  const css = fs.readFileSync(
    path.join(ROOT, "docs/app/checkout/checkout.css"), "utf8");
  const twSource = fs.readFileSync(
    path.join(ROOT, "docs/app/checkout/checkout-tailwind.css"), "utf8");
  assert.ok(twSource.includes('@import "tailwindcss"'));
  assert.ok(css.includes("tailwindcss v4"), "generated by Tailwind");
  assert.ok(!html.includes("../style.css"), "no plain-CSS app stylesheet");
  for (const util of ["bg-panel", "btn-primary", "md\\:grid-cols-3",
                      "max-w-\\[880px\\]"])
    assert.ok(css.includes(util), "generated utility " + util);
  assert.ok(app.includes("md:grid-cols-3") && app.includes("btn btn-primary"));
  assert.ok(app.includes("C.invokeContract"));
  assert.ok(app.includes("C.nextActions"));
});
