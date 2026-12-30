/**
 * Offline tests for the self-hosted x402 facilitator shell + client demo.
 * Every exported function is exercised, including negative controls that
 * must fail closed. The real @x402 scheme verify/settle is proven live
 * on testnet by client-demo.mjs (evidence JSON), not mocked here; the
 * handler tests use a mock facilitator to prove routing/guards only.
 * Run: npm ci && npm test   (pure-guard tests also pass without deps)
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { Readable } from "node:stream";
import {
  NETWORK, USDC_TESTNET_SAC, parseConfig, createRateLimiter,
  timingSafeEqualStr, isAuthorized, clientKey, createSemaphore,
  withTimeout, hashClientKey, installShutdown, validateRequirements,
  validateEnvelope, readJsonBody, sendJson, makeFacilitator,
  createHandler, startServer, main,
} from "./facilitator-server.mjs";
import {
  buildRequirements, createPayload, postJson, getJson, runDemo,
  main as clientMain,
} from "./client-demo.mjs";

const PAY_TO = "G" + "A".repeat(55);
const PAYER = "G" + "B".repeat(55);
const config = parseConfig({});
const goodReq = () => buildRequirements(PAY_TO, "1000000");
const goodPayload = () => ({
  x402Version: 2, accepted: goodReq(), payload: { transaction: "AAAA" },
});
const envelope = () => ({
  x402Version: 2, paymentPayload: goodPayload(), paymentRequirements: goodReq(),
});

// --- parseConfig -----------------------------------------------------------
test("parseConfig defaults: testnet, loopback, USDC allowlist, cap", () => {
  assert.equal(config.network, "stellar:testnet");
  assert.equal(config.host, "127.0.0.1");
  assert.equal(config.port, 4021);
  assert.equal(config.maxAmount, 1000000n);
  assert.ok(config.allowedAssets.has(USDC_TESTNET_SAC));
  assert.equal(config.allowedPayTo, null);
  assert.equal(config.apiKey, "");
});

test("parseConfig rejects pubnet, bad amount, bad lists, bad port", () => {
  assert.throws(() => parseConfig({ X402_NETWORK: "stellar:pubnet" }), /testnet only/);
  assert.throws(() => parseConfig({ X402_MAX_AMOUNT: "0" }), /positive integer/);
  assert.throws(() => parseConfig({ X402_MAX_AMOUNT: "1.5" }), /positive integer/);
  assert.throws(() => parseConfig({ X402_ALLOWED_ASSETS: "G" + "A".repeat(55) }), /contract address/);
  assert.throws(() => parseConfig({ X402_ALLOWED_PAY_TO: "nope" }), /Stellar address/);
  assert.throws(() => parseConfig({ PORT: "70000" }), /out of range/);
  assert.throws(() => parseConfig({ PORT: "-1" }), /positive integer/);
});

test("parseConfig honors env overrides", () => {
  const c = parseConfig({
    HOST: "0.0.0.0", PORT: "8080", X402_MAX_AMOUNT: "500",
    X402_ALLOWED_PAY_TO: `${PAY_TO},${PAYER}`,
    X402_FACILITATOR_API_KEY: "k-k-k-k-k-k-k-k-k", X402_RPC_URL: "https://rpc.example",
  });
  assert.equal(c.host, "0.0.0.0");
  assert.equal(c.port, 8080);
  assert.equal(c.maxAmount, 500n);
  assert.ok(c.allowedPayTo.has(PAY_TO) && c.allowedPayTo.has(PAYER));
  assert.equal(c.apiKey, "k-k-k-k-k-k-k-k-k");
  assert.equal(c.rpcUrl, "https://rpc.example");
});

// --- rate limiter ----------------------------------------------------------
test("createRateLimiter enforces budget, resets after window, prune", () => {
  let t = 1000;
  const rl = createRateLimiter({ windowMs: 60000, max: 2, now: () => t });
  assert.equal(rl.check("1.1.1.1"), true);
  assert.equal(rl.check("1.1.1.1"), true);
  assert.equal(rl.check("1.1.1.1"), false); // over budget
  assert.equal(rl.check("2.2.2.2"), true); // per-key
  t += 60000;
  assert.equal(rl.check("1.1.1.1"), true); // window reset
  assert.equal(rl.prune(), 1); // 2.2.2.2 expired
  assert.throws(() => createRateLimiter({ max: 0 }), /positive integer/);
});

// --- auth ------------------------------------------------------------------
test("timingSafeEqualStr and isAuthorized", () => {
  assert.equal(timingSafeEqualStr("abc", "abc"), true);
  assert.equal(timingSafeEqualStr("abc", "abd"), false);
  assert.equal(timingSafeEqualStr("abc", "abcd"), false);
  assert.equal(isAuthorized({}, ""), true); // open mode
  assert.equal(isAuthorized({ authorization: "Bearer s3cret" }, "s3cret"), true);
  assert.equal(isAuthorized({ authorization: "Bearer wrong" }, "s3cret"), false);
  assert.equal(isAuthorized({}, "s3cret"), false);
  assert.equal(isAuthorized({ authorization: "Basic s3cret" }, "s3cret"), false);
});

// --- validateRequirements --------------------------------------------------
test("validateRequirements accepts exact testnet USDC within cap", () => {
  assert.equal(validateRequirements(goodReq(), config), null);
  assert.equal(validateRequirements({ ...goodReq(), amount: "1000000" }, config), null);
});

test("validateRequirements rejects every guard violation", () => {
  const cases = [
    [null, "invalid_requirements_not_object"],
    [{ ...goodReq(), scheme: "upto" }, "invalid_scheme"],
    [{ ...goodReq(), network: "stellar:pubnet" }, "invalid_network"],
    [{ ...goodReq(), asset: "C" + "B".repeat(55) }, "invalid_asset_not_allowed"],
    [{ ...goodReq(), payTo: "nope" }, "invalid_recipient"],
    [{ ...goodReq(), amount: "0" }, "invalid_amount"],
    [{ ...goodReq(), amount: "-5" }, "invalid_amount"],
    [{ ...goodReq(), amount: 1000000 }, "invalid_amount"],
    [{ ...goodReq(), amount: "1000001" }, "invalid_amount_exceeds_facilitator_cap"],
    [{ ...goodReq(), maxTimeoutSeconds: 0 }, "invalid_max_timeout_seconds"],
    [{ ...goodReq(), maxTimeoutSeconds: 99999 }, "invalid_max_timeout_seconds"],
    [{ ...goodReq(), extra: { areFeesSponsored: false } }, "invalid_fees_not_sponsored"],
    [{ ...goodReq(), extra: undefined }, "invalid_fees_not_sponsored"],
  ];
  for (const [req, reason] of cases) {
    assert.equal(validateRequirements(req, config), reason, JSON.stringify(req));
  }
  const allowlist = parseConfig({ X402_ALLOWED_PAY_TO: PAYER });
  assert.equal(validateRequirements(goodReq(), allowlist),
    "invalid_recipient_not_allowed");
});

// --- validateEnvelope ------------------------------------------------------
test("validateEnvelope accepts standard envelope, rejects malformed", () => {
  const ok = validateEnvelope(envelope());
  assert.equal(ok.error, undefined);
  assert.equal(ok.requirements.payTo, PAY_TO);
  assert.equal(validateEnvelope(null).error, "invalid_body_not_object");
  assert.equal(validateEnvelope({ x402Version: 1 }).error, "invalid_x402_version");
  assert.equal(validateEnvelope({ paymentRequirements: goodReq() }).error,
    "invalid_payment_payload");
  const noTx = envelope(); noTx.paymentPayload.payload = {};
  assert.equal(validateEnvelope(noTx).error, "invalid_payload_transaction");
  const v1 = envelope(); v1.paymentPayload.x402Version = 1;
  assert.equal(validateEnvelope(v1).error, "invalid_x402_version");
  const noReq = envelope(); delete noReq.paymentRequirements;
  assert.equal(validateEnvelope(noReq).error, "invalid_payment_requirements");
});

// --- readJsonBody / sendJson ----------------------------------------------
test("readJsonBody parses, caps size, rejects malformed/empty", async () => {
  const stream = (s) => Readable.from([Buffer.from(s)]);
  assert.deepEqual(await readJsonBody(stream('{"a":1}'), 100), { a: 1 });
  await assert.rejects(readJsonBody(stream("x".repeat(101)), 100),
    (e) => e.status === 413);
  await assert.rejects(readJsonBody(stream("not json"), 100),
    (e) => e.status === 400);
  await assert.rejects(readJsonBody(stream(""), 100),
    (e) => e.status === 400);
});

test("sendJson writes status, body, CORS headers", () => {
  let status, headers, body = "";
  const res = {
    writeHead(s, h) { status = s; headers = h; },
    end(d) { body = d; },
  };
  sendJson(res, 200, { ok: true });
  assert.equal(status, 200);
  assert.equal(headers["Content-Type"], "application/json");
  assert.equal(headers["Access-Control-Allow-Origin"], "*");
  assert.deepEqual(JSON.parse(body), { ok: true });
});

// --- handler ---------------------------------------------------------------
function mockFacilitator(over = {}) {
  const calls = [];
  return {
    calls,
    getSupported: () => ({ kinds: [{ x402Version: 2, scheme: "exact", network: NETWORK }], extensions: [], signers: { [NETWORK]: [PAYER] } }),
    verify: async (p, r) => { calls.push(["verify", p, r]); return { isValid: true, payer: PAYER }; },
    settle: async (p, r) => { calls.push(["settle", p, r]); return { success: true, transaction: "a".repeat(64), network: NETWORK, payer: PAYER }; },
    ...over,
  };
}

async function withServer(cfg, facilitator, fn) {
  const server = await startServer({
    facilitator, config: { ...cfg, port: 0 }, facilitatorAddress: PAYER,
  });
  try {
    return await fn(`http://127.0.0.1:${server.address().port}`);
  } finally {
    await new Promise((r) => server.close(r));
  }
}

test("handler: health, supported, verify, settle happy path", async () => {
  const fac = mockFacilitator();
  await withServer(config, fac, async (base) => {
    const health = await (await fetch(`${base}/health`)).json();
    assert.equal(health.ok, true);
    assert.equal(health.network, NETWORK);
    assert.equal(health.facilitator, PAYER);
    const supported = await (await fetch(`${base}/supported`)).json();
    assert.equal(supported.kinds[0].scheme, "exact");
    const v = await postJson(fetch, `${base}/verify`, envelope());
    assert.equal(v.json.isValid, true);
    const s = await postJson(fetch, `${base}/settle`, envelope());
    assert.equal(s.json.success, true);
    assert.deepEqual(fac.calls.map((c) => c[0]), ["verify", "settle"]);
  });
});

test("handler: guards reject before facilitator is called", async () => {
  const fac = mockFacilitator();
  await withServer(config, fac, async (base) => {
    const over = envelope();
    over.paymentRequirements.amount = "999999999";
    const s = await postJson(fetch, `${base}/settle`, over);
    assert.equal(s.json.success, false);
    assert.equal(s.json.errorReason, "invalid_amount_exceeds_facilitator_cap");
    const pubnet = envelope();
    pubnet.paymentRequirements.network = "stellar:pubnet";
    const v = await postJson(fetch, `${base}/verify`, pubnet);
    assert.equal(v.json.isValid, false);
    assert.equal(v.json.invalidReason, "invalid_network");
    assert.equal(fac.calls.length, 0);
  });
});

test("handler: 404, 405, malformed JSON, oversized body, OPTIONS", async () => {
  const fac = mockFacilitator();
  await withServer({ ...config, maxBodyBytes: 64 }, fac, async (base) => {
    assert.equal((await fetch(`${base}/nope`)).status, 404);
    assert.equal((await fetch(`${base}/verify`)).status, 405);
    assert.equal((await fetch(`${base}/supported`, { method: "POST" })).status, 405);
    const bad = await fetch(`${base}/verify`, {
      method: "POST", body: "{", headers: { "Content-Type": "application/json" },
    });
    assert.equal(bad.status, 400);
    const big = await fetch(`${base}/verify`, {
      method: "POST", body: JSON.stringify(envelope()),
      headers: { "Content-Type": "application/json" },
    });
    assert.equal(big.status, 413);
    assert.equal((await fetch(`${base}/verify`, { method: "OPTIONS" })).status, 204);
  });
});

test("handler: bearer auth and settle rate limit fail closed", async () => {
  const fac = mockFacilitator();
  const cfg = parseConfig({
    X402_FACILITATOR_API_KEY: "k1-k1-k1-k1-k1-k1", X402_SETTLE_RATE_PER_MINUTE: "1",
  });
  await withServer(cfg, fac, async (base) => {
    const noKey = await postJson(fetch, `${base}/settle`, envelope());
    assert.equal(noKey.status, 401);
    const wrong = await postJson(fetch, `${base}/settle`, envelope(), "nope");
    assert.equal(wrong.status, 401);
    const ok = await postJson(fetch, `${base}/settle`, envelope(), "k1-k1-k1-k1-k1-k1");
    assert.equal(ok.json.success, true);
    const limited = await postJson(fetch, `${base}/settle`, envelope(), "k1-k1-k1-k1-k1-k1");
    assert.equal(limited.status, 429);
    // /supported and /health stay public for discovery.
    assert.equal((await fetch(`${base}/supported`)).status, 200);
  });
});

test("handler: facilitator throw -> 500 without leaking internals", async () => {
  const fac = mockFacilitator({
    settle: async () => { throw new Error("secret-internal-detail"); },
  });
  await withServer(config, fac, async (base) => {
    const s = await postJson(fetch, `${base}/settle`, envelope());
    assert.equal(s.status, 500);
    assert.equal(s.json.error, "facilitator_error");
    assert.ok(!JSON.stringify(s.json).includes("secret-internal"));
  });
});

// --- makeFacilitator / main ------------------------------------------------
test("makeFacilitator requires a secret", async () => {
  await assert.rejects(makeFacilitator("", config), /FACILITATOR_SECRET/);
  await assert.rejects(makeFacilitator(undefined, config), /FACILITATOR_SECRET/);
});

test("makeFacilitator builds exact/testnet facilitator (deps installed)", async (t) => {
  let Keypair;
  try {
    ({ Keypair } = await import("@stellar/stellar-sdk"));
  } catch {
    t.skip("deps not installed; run npm ci");
    return;
  }
  const kp = Keypair.random();
  const { facilitator, facilitatorAddress } =
    await makeFacilitator(kp.secret(), config);
  assert.equal(facilitatorAddress, kp.publicKey());
  const supported = facilitator.getSupported();
  assert.ok(supported.kinds.some(
    (k) => k.scheme === "exact" && k.network === NETWORK));
  assert.deepEqual(supported.signers["stellar:*"], [kp.publicKey()]);
});

test("main wires config+facilitator+server, logs no secret", async () => {
  const logs = [];
  const fakeServer = { address: () => ({ port: 4021 }) };
  const server = await main(
    { FACILITATOR_SECRET: "SSECRET", PORT: "4021" },
    {
      makeFacilitator: async (secret, cfg) => {
        assert.equal(secret, "SSECRET");
        assert.equal(cfg.network, NETWORK);
        return { facilitator: {}, facilitatorAddress: PAYER };
      },
      startServer: async () => fakeServer,
      installShutdown: () => () => {},
      log: (m) => logs.push(m),
    });
  assert.equal(server, fakeServer);
  assert.ok(logs[0].includes(PAYER));
  assert.ok(!logs.join(" ").includes("SSECRET"));
});

// --- client demo -----------------------------------------------------------
test("buildRequirements shape and validation", () => {
  const r = buildRequirements(PAY_TO);
  assert.equal(r.scheme, "exact");
  assert.equal(r.network, NETWORK);
  assert.equal(r.asset, USDC_TESTNET_SAC);
  assert.equal(r.amount, "1000000");
  assert.equal(r.extra.areFeesSponsored, true);
  assert.throws(() => buildRequirements("nope"), /Stellar address/);
  assert.throws(() => buildRequirements(PAY_TO, "0"), /positive integer/);
  assert.throws(() => buildRequirements(PAY_TO, "1.5"), /positive integer/);
});

test("createPayload requires payer secret", async () => {
  await assert.rejects(createPayload("", goodReq()), /PAYER_SECRET/);
});

test("postJson/getJson parse JSON and tolerate non-JSON", async () => {
  const okFetch = async (url, opts) => ({
    status: 200, json: async () => ({ url, method: opts?.method || "GET" }),
  });
  assert.equal((await postJson(okFetch, "http://x/settle", {}, "k")).json.method, "POST");
  assert.equal((await getJson(okFetch, "http://x/supported")).json.method, "GET");
  const badFetch = async () => ({ status: 502, json: async () => { throw new Error("no"); } });
  assert.equal((await postJson(badFetch, "http://x", {})).json, null);
  assert.equal((await getJson(badFetch, "http://x")).status, 502);
});

function mockDemoFetch({ settleResults }) {
  let settleCalls = 0;
  return async (url) => {
    if (url.endsWith("/supported")) {
      return { status: 200, json: async () => ({ kinds: [{ x402Version: 2, scheme: "exact", network: NETWORK }] }) };
    }
    if (url.endsWith("/verify")) {
      return { status: 200, json: async () => ({ isValid: true, payer: PAYER }) };
    }
    const result = settleResults[Math.min(settleCalls++, settleResults.length - 1)];
    return { status: 200, json: async () => result };
  };
}
const mockCreate = async () => ({
  x402Version: 2, accepted: goodReq(), payload: { transaction: "AAAA" }, payer: PAYER,
});

test("runDemo happy path + both negative controls in evidence", async () => {
  const evidence = await runDemo({
    facilitatorUrl: "http://facilitator.example/",
    payerSecret: "S...", payTo: PAY_TO,
    fetchImpl: mockDemoFetch({
      settleResults: [
        { success: true, transaction: "b".repeat(64), network: NETWORK, payer: PAYER },
        { success: false, errorReason: "invalid_exact_stellar_payload_amount_mismatch", transaction: "", network: NETWORK },
        { success: false, errorReason: "invalid_exact_stellar_payload_auth_entry_already_used", transaction: "", network: NETWORK },
      ],
    }),
    createPayloadImpl: mockCreate,
    now: () => "2026-12-29T00:00:00.000Z",
  });
  assert.equal(evidence.settle.transaction, "b".repeat(64));
  assert.equal(evidence.payer, PAYER);
  assert.equal(evidence.negativeControls.tamperedAmountSettle.success, false);
  assert.equal(evidence.negativeControls.replaySettle.success, false);
  assert.equal(evidence.recordedAt, "2026-12-29T00:00:00.000Z");
});

test("runDemo throws when settle, tamper, or replay misbehave", async () => {
  const base = {
    facilitatorUrl: "http://f.example", payerSecret: "S...", payTo: PAY_TO,
    createPayloadImpl: mockCreate,
  };
  await assert.rejects(runDemo({
    ...base,
    fetchImpl: mockDemoFetch({ settleResults: [{ success: false, errorReason: "x" }] }),
  }), /settle failed/);
  const ok = { success: true, transaction: "b".repeat(64), network: NETWORK, payer: PAYER };
  await assert.rejects(runDemo({
    ...base, fetchImpl: mockDemoFetch({ settleResults: [ok, ok] }),
  }), /tampered-amount/);
  const fail = { success: false, errorReason: "x", transaction: "", network: NETWORK };
  await assert.rejects(runDemo({
    ...base, fetchImpl: mockDemoFetch({ settleResults: [ok, fail, ok] }),
  }), /replay settle/);
});

test("client main writes evidence and logs tx, never the secret", async () => {
  const logs = [];
  let written = null;
  const evidence = await clientMain(
    { PAYER_SECRET: "SSECRET", PAY_TO, EVIDENCE_PATH: "/tmp/ev.json" },
    {
      runDemo: async (opts) => {
        assert.equal(opts.payerSecret, "SSECRET");
        return {
          settle: { transaction: "c".repeat(64) }, payer: PAYER, payTo: PAY_TO,
          amount: "1000000", network: NETWORK,
          negativeControls: {
            tamperedAmountSettle: { errorReason: "amount_mismatch" },
            replaySettle: { errorReason: "already_used" },
          },
        };
      },
      writeFileSync: (path, data) => { written = { path, data }; },
      log: (m) => logs.push(m),
    });
  assert.equal(evidence.settle.transaction, "c".repeat(64));
  assert.equal(written.path, "/tmp/ev.json");
  assert.ok(!logs.join(" ").includes("SSECRET"));
  assert.ok(logs.join(" ").includes("c".repeat(64)));
});

// --- hardening (Dec 29): proxy keys, concurrency, timeouts, metrics ------
test("parseConfig hardening: trustProxy, concurrency, rpc, key length", () => {
  const c = parseConfig({ X402_TRUST_PROXY: "1", X402_MAX_CONCURRENT_SETTLE: "2" });
  assert.equal(c.trustProxy, true);
  assert.equal(c.maxConcurrentSettle, 2);
  assert.equal(parseConfig({}).trustProxy, false);
  assert.throws(() => parseConfig({ X402_TRUST_PROXY: "yes" }), /1\/0/);
  assert.throws(() => parseConfig({ X402_FACILITATOR_API_KEY: "short" }), /16 characters/);
  assert.throws(() => parseConfig({ X402_RPC_URL: "http://rpc.example" }), /https/);
  assert.throws(() => parseConfig({ X402_RPC_URL: "https://u:p@rpc.example" }), /credentials/);
  assert.equal(parseConfig({ X402_RPC_URL: "http://127.0.0.1:8000" }).rpcUrl,
    "http://127.0.0.1:8000");
  assert.throws(() => parseConfig({ X402_MAX_CONCURRENT_SETTLE: "0" }), /positive integer/);
});

test("clientKey: XFF only from loopback when trustProxy, never spoofable", () => {
  const req = (remote, xff) => ({
    socket: { remoteAddress: remote },
    headers: xff ? { "x-forwarded-for": xff } : {},
  });
  const trust = parseConfig({ X402_TRUST_PROXY: "1" });
  assert.equal(clientKey(req("127.0.0.1", "203.0.113.9, 10.0.0.1"), trust), "203.0.113.9");
  assert.equal(clientKey(req("198.51.100.7", "203.0.113.9"), trust), "198.51.100.7");
  assert.equal(clientKey(req("127.0.0.1", "203.0.113.9"), config), "127.0.0.1");
  assert.equal(clientKey(req("127.0.0.1", "not an ip!!"), trust), "127.0.0.1");
  assert.equal(clientKey({}, trust), "unknown");
});

test("createSemaphore caps concurrency, release is idempotent", () => {
  const sem = createSemaphore(1);
  const release = sem.tryAcquire();
  assert.ok(release);
  assert.equal(sem.tryAcquire(), null);
  assert.equal(sem.inFlight(), 1);
  release(); release();
  assert.equal(sem.inFlight(), 0);
  assert.ok(sem.tryAcquire());
  assert.throws(() => createSemaphore(0), /positive integer/);
});

test("withTimeout resolves fast, rejects slow with code", async () => {
  assert.equal(await withTimeout(Promise.resolve(7), 1000), 7);
  await assert.rejects(withTimeout(new Promise(() => {}), 20, "settle"),
    (e) => e.code === "FACILITATOR_TIMEOUT");
});

test("hashClientKey is stable, short, and not the key", () => {
  assert.equal(hashClientKey("203.0.113.9"), hashClientKey("203.0.113.9"));
  assert.equal(hashClientKey("203.0.113.9").length, 12);
  assert.ok(!hashClientKey("203.0.113.9").includes("203"));
});

test("rate limiter memory bound: rotating keys fail closed at maxKeys", () => {
  const rl = createRateLimiter({ max: 5, maxKeys: 2, now: () => 1000 });
  assert.equal(rl.check("a"), true);
  assert.equal(rl.check("b"), true);
  assert.equal(rl.check("c"), false); // map full, nothing expired
  assert.equal(rl.check("a"), true); // existing key unaffected
  assert.equal(rl.size(), 2);
});

test("handler hardening: headers, 415, metrics, logs, HEAD", async () => {
  const logs = [];
  const fac = mockFacilitator();
  const server = await startServer({
    facilitator: fac, config: { ...config, port: 0 },
    facilitatorAddress: PAYER, log: (l) => logs.push(l),
  });
  try {
    const base = `http://127.0.0.1:${server.address().port}`;
    const healthRes = await fetch(`${base}/health`);
    assert.equal(healthRes.headers.get("x-content-type-options"), "nosniff");
    assert.equal(healthRes.headers.get("cache-control"), "no-store");
    assert.ok(healthRes.headers.get("x-request-id"));
    assert.equal((await fetch(`${base}/health`, { method: "HEAD" })).status, 200);
    const wrongType = await fetch(`${base}/settle`, {
      method: "POST", body: "{}", headers: { "Content-Type": "text/plain" },
    });
    assert.equal(wrongType.status, 415);
    const ok = await postJson(fetch, `${base}/settle`, envelope());
    assert.equal(ok.json.success, true);
    const health = await (await fetch(`${base}/health`)).json();
    assert.equal(health.counters.settleOk, 1);
    assert.equal(health.inFlight.settle, 0);
    assert.ok(health.uptimeSeconds >= 0);
    const parsed = logs.map((l) => JSON.parse(l));
    assert.ok(parsed.some((l) => l.path === "/settle" && l.status === 200));
    assert.ok(!logs.join(" ").includes("AAAA")); // body never logged
  } finally {
    await new Promise((r) => server.close(r));
  }
});

test("handler: settle concurrency cap -> 503 busy, then recovers", async () => {
  let releaseSettle;
  const fac = mockFacilitator({
    settle: () => new Promise((r) => {
      releaseSettle = () => r({ success: true, transaction: "d".repeat(64), network: NETWORK });
    }),
  });
  const cfg = parseConfig({ X402_MAX_CONCURRENT_SETTLE: "1" });
  await withServer(cfg, fac, async (base) => {
    const first = postJson(fetch, `${base}/settle`, envelope());
    await new Promise((r) => setTimeout(r, 50));
    const second = await postJson(fetch, `${base}/settle`, envelope());
    assert.equal(second.status, 503);
    assert.equal(second.json.error, "busy");
    releaseSettle();
    assert.equal((await first).json.success, true);
  });
});

test("handler: facilitator hang -> 504 fail closed", async () => {
  const fac = mockFacilitator({ settle: () => new Promise(() => {}) });
  const cfg = parseConfig({ X402_FACILITATOR_TIMEOUT_MS: "30" });
  await withServer(cfg, fac, async (base) => {
    const s = await postJson(fetch, `${base}/settle`, envelope());
    assert.equal(s.status, 504);
    assert.equal(s.json.error, "facilitator_timeout");
  });
});

test("handler: per-client rate buckets behind trusted proxy", async () => {
  const fac = mockFacilitator();
  const cfg = parseConfig({
    X402_TRUST_PROXY: "1", X402_SETTLE_RATE_PER_MINUTE: "1",
  });
  await withServer(cfg, fac, async (base) => {
    const post = (ip) => fetch(`${base}/settle`, {
      method: "POST", body: JSON.stringify(envelope()),
      headers: { "Content-Type": "application/json", "X-Forwarded-For": ip },
    });
    assert.equal((await post("203.0.113.1")).status, 200);
    const limited = await post("203.0.113.1");
    assert.equal(limited.status, 429);
    assert.equal(limited.headers.get("retry-after"), "60");
    assert.equal((await post("203.0.113.2")).status, 200); // other client unaffected
  });
});

test("installShutdown drains on signal, uninstall removes listeners", async () => {
  const { EventEmitter } = await import("node:events");
  const proc = new EventEmitter();
  let exits = 0;
  proc.exit = () => { exits += 1; };
  let closed = false;
  const fakeServer = {
    close: (cb) => { closed = true; cb(); },
    closeAllConnections: () => {},
  };
  const uninstall = installShutdown(fakeServer, { proc, log: () => {} });
  proc.emit("SIGTERM");
  assert.equal(closed, true);
  assert.equal(exits, 1);
  uninstall();
  assert.equal(proc.listenerCount("SIGTERM"), 0);
});

test("startServer sets DoS timeouts and connection cap", async () => {
  const fac = mockFacilitator();
  const server = await startServer({
    facilitator: fac, config: { ...config, port: 0 }, facilitatorAddress: PAYER,
    log: () => {},
  });
  try {
    assert.equal(server.headersTimeout, config.headersTimeoutMs);
    assert.equal(server.requestTimeout, config.requestTimeoutMs);
    assert.equal(server.maxConnections, config.maxConnections);
  } finally {
    await new Promise((r) => server.close(r));
  }
});
