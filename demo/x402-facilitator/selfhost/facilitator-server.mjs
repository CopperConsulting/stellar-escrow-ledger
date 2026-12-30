#!/usr/bin/env node
/**
 * Self-hosted x402 facilitator for Stellar testnet (exact scheme).
 *
 * What this is: a public-endpoint-ready HTTP facilitator exposing the
 * standard x402 v2 surfaces GET /supported, POST /verify, POST /settle
 * (plus GET /health), backed by @x402/stellar's ExactStellarScheme
 * facilitator: it validates the client's signed Soroban auth entry,
 * rebuilds the transfer with the facilitator account as source, sponsors
 * the fee, submits to Soroban RPC, and polls for confirmation.
 *
 * Honest scope:
 * - Testnet only. parseConfig rejects any other network; there is no
 *   pubnet path in this file.
 * - The facilitator secret comes only from the FACILITATOR_SECRET env
 *   var, is never logged, and must be a dedicated fee-paying account:
 *   anyone who can reach /settle can make it sponsor fees (capped by
 *   the scheme's maxTransactionFeeStroops) for transfers that pass the
 *   guards below. Guards: asset allowlist, per-payment amount cap,
 *   optional payTo allowlist, per-IP rate limits, body-size cap, and an
 *   optional bearer API key. Run it behind a TLS reverse proxy before
 *   exposing it publicly; this process speaks plain HTTP.
 * - Settlement itself is delegated to @x402/stellar (Apache-2.0); this
 *   file is the HTTP shell + operator guards, not a reimplementation of
 *   the exact-scheme verification rules.
 *
 * Automation note (rule 13): serves the x402 gate rule (exact payment or
 * no settlement). Invocation: `FACILITATOR_SECRET=S... node
 * facilitator-server.mjs` (see README for env). Inputs: JSON
 * {paymentPayload, paymentRequirements} on /verify and /settle.
 * Outputs: x402 VerifyResponse / SettleResponse JSON; fail mode =
 * block (isValid:false / success:false, 4xx for malformed/unauthorized)
 * on any guard, parse, or facilitator error. Evidence: settle tx hash
 * in the response. Disable: stop the process. Negative controls:
 * selfhost.test.mjs (wrong network/asset/amount/payTo, auth, rate
 * limit, oversized/malformed body, facilitator rejection).
 */
import { createServer } from "node:http";
import { timingSafeEqual, randomUUID, createHash } from "node:crypto";
import { pathToFileURL } from "node:url";

export const NETWORK = "stellar:testnet";
export const USDC_TESTNET_SAC =
  "CBIELTK6YBZJU5UP2WWQEUCYKLPU6AUNZ2BQ4WWFEIE3USCIHMXQDAMA";
export const DEFAULT_MAX_AMOUNT = "1000000"; // 0.10 USDC @ 7dp

const ADDRESS_RE = /^[GCM][A-Z2-7]{55}$/;
const CONTRACT_RE = /^C[A-Z2-7]{55}$/;

function parsePositiveInt(raw, name, fallback) {
  if (raw === undefined || raw === "") return fallback;
  const n = Number(raw);
  if (!Number.isInteger(n) || n <= 0) {
    throw new Error(`${name} must be a positive integer, got ${raw}`);
  }
  return n;
}

function parseBool(raw, name, fallback = false) {
  if (raw === undefined || raw === "") return fallback;
  if (raw === "1" || raw === "true") return true;
  if (raw === "0" || raw === "false") return false;
  throw new Error(`${name} must be 1/0/true/false, got ${raw}`);
}

function parseList(raw) {
  if (!raw) return null;
  const items = raw.split(",").map((s) => s.trim()).filter(Boolean);
  return items.length ? items : null;
}

/** Validate operator config from env. Throws on anything unsafe/unknown. */
export function parseConfig(env = {}) {
  const network = env.X402_NETWORK || NETWORK;
  if (network !== NETWORK) {
    throw new Error(`X402_NETWORK must be ${NETWORK} (testnet only), got ${network}`);
  }
  const maxAmountRaw = env.X402_MAX_AMOUNT || DEFAULT_MAX_AMOUNT;
  if (!/^\d+$/.test(maxAmountRaw) || BigInt(maxAmountRaw) <= 0n) {
    throw new Error(`X402_MAX_AMOUNT must be a positive integer string, got ${maxAmountRaw}`);
  }
  const allowedAssets = parseList(env.X402_ALLOWED_ASSETS) || [USDC_TESTNET_SAC];
  for (const a of allowedAssets) {
    if (!CONTRACT_RE.test(a)) throw new Error(`X402_ALLOWED_ASSETS: not a contract address: ${a}`);
  }
  const allowedPayTo = parseList(env.X402_ALLOWED_PAY_TO);
  if (allowedPayTo) {
    for (const a of allowedPayTo) {
      if (!ADDRESS_RE.test(a)) throw new Error(`X402_ALLOWED_PAY_TO: not a Stellar address: ${a}`);
    }
  }
  const port = parsePositiveInt(env.PORT, "PORT", 4021);
  if (port > 65535) throw new Error(`PORT out of range: ${port}`);
  const apiKey = env.X402_FACILITATOR_API_KEY || "";
  if (apiKey && apiKey.length < 16) {
    throw new Error("X402_FACILITATOR_API_KEY must be at least 16 characters");
  }
  const rpcUrl = env.X402_RPC_URL || "";
  if (rpcUrl) {
    let u;
    try { u = new URL(rpcUrl); } catch { throw new Error("X402_RPC_URL is not a URL"); }
    const loopback = ["127.0.0.1", "localhost", "::1"].includes(u.hostname);
    if (u.protocol !== "https:" && !(u.protocol === "http:" && loopback)) {
      throw new Error("X402_RPC_URL must be https (http only for loopback)");
    }
    if (u.username || u.password) throw new Error("X402_RPC_URL must not embed credentials");
  }
  return {
    network,
    host: env.HOST || "127.0.0.1",
    port,
    maxAmount: BigInt(maxAmountRaw),
    allowedAssets: new Set(allowedAssets),
    allowedPayTo: allowedPayTo ? new Set(allowedPayTo) : null,
    apiKey,
    rpcUrl,
    maxBodyBytes: parsePositiveInt(env.X402_MAX_BODY_BYTES, "X402_MAX_BODY_BYTES", 65536),
    verifyRatePerMinute: parsePositiveInt(env.X402_VERIFY_RATE_PER_MINUTE, "X402_VERIFY_RATE_PER_MINUTE", 60),
    settleRatePerMinute: parsePositiveInt(env.X402_SETTLE_RATE_PER_MINUTE, "X402_SETTLE_RATE_PER_MINUTE", 10),
    maxTimeoutSecondsCap: parsePositiveInt(env.X402_MAX_TIMEOUT_SECONDS_CAP, "X402_MAX_TIMEOUT_SECONDS_CAP", 300),
    // Behind a loopback reverse proxy every socket peer is 127.0.0.1, so
    // per-IP limits collapse to one global bucket unless the proxy's
    // X-Forwarded-For is trusted. Only honored from loopback peers.
    trustProxy: parseBool(env.X402_TRUST_PROXY, "X402_TRUST_PROXY"),
    maxConcurrentVerify: parsePositiveInt(env.X402_MAX_CONCURRENT_VERIFY, "X402_MAX_CONCURRENT_VERIFY", 16),
    maxConcurrentSettle: parsePositiveInt(env.X402_MAX_CONCURRENT_SETTLE, "X402_MAX_CONCURRENT_SETTLE", 4),
    facilitatorTimeoutMs: parsePositiveInt(env.X402_FACILITATOR_TIMEOUT_MS, "X402_FACILITATOR_TIMEOUT_MS", 90000),
    requestTimeoutMs: parsePositiveInt(env.X402_REQUEST_TIMEOUT_MS, "X402_REQUEST_TIMEOUT_MS", 120000),
    headersTimeoutMs: parsePositiveInt(env.X402_HEADERS_TIMEOUT_MS, "X402_HEADERS_TIMEOUT_MS", 10000),
    maxConnections: parsePositiveInt(env.X402_MAX_CONNECTIONS, "X402_MAX_CONNECTIONS", 128),
  };
}

/** Fixed-window per-key rate limiter. now() injectable for tests. */
export function createRateLimiter({ windowMs = 60000, max, now = () => Date.now(), maxKeys = 10000 }) {
  if (!Number.isInteger(max) || max <= 0) throw new Error("rate limiter max must be a positive integer");
  if (!Number.isInteger(maxKeys) || maxKeys <= 0) throw new Error("rate limiter maxKeys must be a positive integer");
  const hits = new Map();
  const pruneExpired = (t) => {
    for (const [key, entry] of hits) {
      if (t - entry.start >= windowMs) hits.delete(key);
    }
    return hits.size;
  };
  return {
    /** True if this hit is within budget (and records it). */
    check(key) {
      const t = now();
      const entry = hits.get(key);
      if (!entry || t - entry.start >= windowMs) {
        // Bound memory: an attacker rotating source keys must not grow
        // this map without limit. Prune first; fail closed if still full.
        if (!entry && hits.size >= maxKeys && pruneExpired(t) >= maxKeys) return false;
        hits.set(key, { start: t, count: 1 });
        return true;
      }
      if (entry.count >= max) return false;
      entry.count += 1;
      return true;
    },
    /** Drop expired windows; returns how many keys remain. */
    prune() {
      return pruneExpired(now());
    },
    size() { return hits.size; },
  };
}

/** Constant-time string equality (lengths compared first, as required). */
export function timingSafeEqualStr(a, b) {
  const ba = Buffer.from(String(a));
  const bb = Buffer.from(String(b));
  if (ba.length !== bb.length) return false;
  return timingSafeEqual(ba, bb);
}

/** Bearer-key check. No configured key = open (operator's choice). */
export function isAuthorized(headers, apiKey) {
  if (!apiKey) return true;
  const auth = headers?.authorization || headers?.Authorization || "";
  const m = /^Bearer (.+)$/.exec(auth);
  return m !== null && timingSafeEqualStr(m[1], apiKey);
}

const IP_RE = /^[0-9a-fA-F:.]{2,45}$/;
const LOOPBACK = new Set(["127.0.0.1", "::1", "::ffff:127.0.0.1"]);

/**
 * Client key for rate limiting. X-Forwarded-For is honored only when
 * trustProxy is set AND the socket peer is loopback (our own reverse
 * proxy); a direct client can never spoof its bucket.
 */
export function clientKey(req, config) {
  const remote = req.socket?.remoteAddress || "unknown";
  if (config.trustProxy && LOOPBACK.has(remote)) {
    const xff = req.headers?.["x-forwarded-for"];
    const first = (Array.isArray(xff) ? xff[0] : xff || "").split(",")[0].trim();
    if (IP_RE.test(first)) return first;
  }
  return remote;
}

/** Counting semaphore: tryAcquire returns a release fn or null if full. */
export function createSemaphore(max) {
  if (!Number.isInteger(max) || max <= 0) throw new Error("semaphore max must be a positive integer");
  let inFlight = 0;
  return {
    tryAcquire() {
      if (inFlight >= max) return null;
      inFlight += 1;
      let released = false;
      return () => { if (!released) { released = true; inFlight -= 1; } };
    },
    inFlight: () => inFlight,
  };
}

/** Reject if `promise` does not settle within ms. Timer never holds the process open. */
export function withTimeout(promise, ms, label = "operation") {
  let timer;
  const timeout = new Promise((_, reject) => {
    timer = setTimeout(() => {
      const err = new Error(`${label} timed out after ${ms}ms`);
      err.code = "FACILITATOR_TIMEOUT";
      reject(err);
    }, ms);
    timer.unref?.();
  });
  return Promise.race([promise, timeout]).finally(() => clearTimeout(timer));
}

/** Short non-reversible tag for a client key, safe for logs. */
export function hashClientKey(key) {
  return createHash("sha256").update(String(key)).digest("hex").slice(0, 12);
}

/**
 * Operator guards on paymentRequirements, checked before the scheme
 * facilitator sees the request. Returns an invalid_reason or null.
 */
export function validateRequirements(req, config) {
  if (!req || typeof req !== "object" || Array.isArray(req)) return "invalid_requirements_not_object";
  if (req.scheme !== "exact") return "invalid_scheme";
  if (req.network !== config.network) return "invalid_network";
  if (typeof req.asset !== "string" || !config.allowedAssets.has(req.asset)) return "invalid_asset_not_allowed";
  if (typeof req.payTo !== "string" || !ADDRESS_RE.test(req.payTo)) return "invalid_recipient";
  if (config.allowedPayTo && !config.allowedPayTo.has(req.payTo)) return "invalid_recipient_not_allowed";
  if (typeof req.amount !== "string" || !/^\d+$/.test(req.amount)) return "invalid_amount";
  const amount = BigInt(req.amount);
  if (amount <= 0n) return "invalid_amount";
  if (amount > config.maxAmount) return "invalid_amount_exceeds_facilitator_cap";
  const timeout = req.maxTimeoutSeconds;
  if (!Number.isInteger(timeout) || timeout <= 0 || timeout > config.maxTimeoutSecondsCap) {
    return "invalid_max_timeout_seconds";
  }
  if (!req.extra || req.extra.areFeesSponsored !== true) return "invalid_fees_not_sponsored";
  return null;
}

/**
 * Extract {paymentPayload, paymentRequirements} from a request body.
 * Accepts the standard facilitator envelope; a top-level x402Version,
 * when present, must be 2.
 */
export function validateEnvelope(body) {
  if (!body || typeof body !== "object" || Array.isArray(body)) {
    return { error: "invalid_body_not_object" };
  }
  if (body.x402Version !== undefined && body.x402Version !== 2) {
    return { error: "invalid_x402_version" };
  }
  const payload = body.paymentPayload;
  const requirements = body.paymentRequirements;
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    return { error: "invalid_payment_payload" };
  }
  if (payload.x402Version !== 2) return { error: "invalid_x402_version" };
  if (!payload.payload || typeof payload.payload.transaction !== "string" || !payload.payload.transaction) {
    return { error: "invalid_payload_transaction" };
  }
  if (payload.payload.transaction.length > 32768) {
    return { error: "invalid_payload_transaction_too_large" };
  }
  if (!requirements || typeof requirements !== "object" || Array.isArray(requirements)) {
    return { error: "invalid_payment_requirements" };
  }
  return { payload, requirements };
}

/** Read a JSON body with a hard size cap. Rejects with err.status set. */
export async function readJsonBody(req, maxBodyBytes) {
  const chunks = [];
  let total = 0;
  for await (const chunk of req) {
    total += chunk.length;
    if (total > maxBodyBytes) {
      const err = new Error("request body too large");
      err.status = 413;
      throw err;
    }
    chunks.push(chunk);
  }
  const text = Buffer.concat(chunks).toString("utf8");
  if (!text) {
    const err = new Error("empty request body");
    err.status = 400;
    throw err;
  }
  try {
    return JSON.parse(text);
  } catch {
    const err = new Error("malformed JSON body");
    err.status = 400;
    throw err;
  }
}

/** Write a JSON response with facilitator CORS + security headers. */
export function sendJson(res, status, obj, extraHeaders = {}) {
  const headers = {
    "Content-Type": "application/json",
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Headers": "Content-Type, Authorization",
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
    ...extraHeaders,
  };
  if (status === 204) {
    res.writeHead(204, headers);
    return res.end();
  }
  const data = JSON.stringify(obj);
  headers["Content-Length"] = Buffer.byteLength(data);
  res.writeHead(status, headers);
  res.end(data);
}

/**
 * Build the @x402 facilitator (exact scheme, stellar:testnet) from a
 * secret. Dynamic imports keep the pure guard functions above usable
 * (and testable) without the SDK installed.
 */
export async function makeFacilitator(secret, config) {
  if (!secret || typeof secret !== "string") {
    throw new Error("FACILITATOR_SECRET env var is required");
  }
  const { x402Facilitator } = await import("@x402/core/facilitator");
  const { ExactStellarScheme } = await import("@x402/stellar/exact/facilitator");
  const { createEd25519Signer } = await import("@x402/stellar");
  const signer = createEd25519Signer(secret, config.network);
  const scheme = new ExactStellarScheme([signer], {
    rpcConfig: config.rpcUrl ? { url: config.rpcUrl } : undefined,
    areFeesSponsored: true,
  });
  const facilitator = new x402Facilitator();
  facilitator.register(config.network, scheme);
  return { facilitator, facilitatorAddress: signer.address };
}

/**
 * HTTP handler. `facilitator` is anything with getSupported/verify/settle
 * (the real x402Facilitator in production, a mock in tests).
 * Every request gets an id, a structured JSON log line (client key
 * hashed, never the secret/body), and a counter; /health exposes the
 * counters + uptime for monitoring. Verify/settle concurrency is capped
 * and facilitator calls time out fail-closed.
 */
export function createHandler({ facilitator, config, facilitatorAddress = "", now, log } = {}) {
  const verifyLimiter = createRateLimiter({ max: config.verifyRatePerMinute, now });
  const settleLimiter = createRateLimiter({ max: config.settleRatePerMinute, now });
  const verifySem = createSemaphore(config.maxConcurrentVerify ?? 16);
  const settleSem = createSemaphore(config.maxConcurrentSettle ?? 4);
  const startedAt = Date.now();
  const counters = {
    requests: 0, verifyOk: 0, verifyRejected: 0,
    settleOk: 0, settleRejected: 0, rateLimited: 0, busy: 0, errors: 0,
  };
  const emit = log || ((line) => console.log(line));
  return async function handler(req, res) {
    const requestId = randomUUID();
    const t0 = Date.now();
    counters.requests += 1;
    let status = 500;
    let path = "unknown";
    const reply = (code, obj, headers = {}) => {
      status = code;
      return sendJson(res, code, obj, { "X-Request-Id": requestId, ...headers });
    };
    try {
      const url = new URL(req.url || "/", "http://localhost");
      path = url.pathname;
      if (req.method === "OPTIONS") return reply(204, {});
      if (path === "/health" && (req.method === "GET" || req.method === "HEAD")) {
        return reply(200, {
          ok: true, network: config.network, scheme: "exact",
          facilitator: facilitatorAddress || undefined,
          selfHosted: true,
          uptimeSeconds: Math.floor((Date.now() - startedAt) / 1000),
          inFlight: { verify: verifySem.inFlight(), settle: settleSem.inFlight() },
          counters: { ...counters },
        });
      }
      if (path === "/supported") {
        if (req.method !== "GET" && req.method !== "HEAD") {
          return reply(405, { error: "method_not_allowed" }, { Allow: "GET, HEAD, OPTIONS" });
        }
        return reply(200, facilitator.getSupported());
      }
      if (path === "/verify" || path === "/settle") {
        if (req.method !== "POST") {
          return reply(405, { error: "method_not_allowed" }, { Allow: "POST, OPTIONS" });
        }
        if (!isAuthorized(req.headers, config.apiKey)) {
          return reply(401, { error: "unauthorized" });
        }
        const contentType = String(req.headers["content-type"] || "").split(";")[0].trim().toLowerCase();
        if (contentType !== "application/json") {
          return reply(415, { error: "unsupported_media_type" });
        }
        const key = clientKey(req, config);
        const limiter = path === "/settle" ? settleLimiter : verifyLimiter;
        if (!limiter.check(key)) {
          counters.rateLimited += 1;
          return reply(429, { error: "rate_limited" }, { "Retry-After": "60" });
        }
        let body;
        try {
          body = await readJsonBody(req, config.maxBodyBytes);
        } catch (err) {
          return reply(err.status || 400, { error: err.message });
        }
        const { payload, requirements, error } = validateEnvelope(body);
        const guardReason = error || validateRequirements(requirements, config);
        if (guardReason) {
          if (path === "/verify") {
            counters.verifyRejected += 1;
            return reply(200, { isValid: false, invalidReason: guardReason });
          }
          counters.settleRejected += 1;
          return reply(200, {
            success: false, errorReason: guardReason,
            transaction: "", network: config.network,
          });
        }
        const sem = path === "/settle" ? settleSem : verifySem;
        const release = sem.tryAcquire();
        if (!release) {
          counters.busy += 1;
          return reply(503, { error: "busy" }, { "Retry-After": "5" });
        }
        try {
          const call = path === "/verify"
            ? facilitator.verify(payload, requirements)
            : facilitator.settle(payload, requirements);
          const result = await withTimeout(
            call, config.facilitatorTimeoutMs ?? 90000, path.slice(1));
          if (path === "/verify") {
            if (result?.isValid) counters.verifyOk += 1; else counters.verifyRejected += 1;
          } else if (result?.success) counters.settleOk += 1;
          else counters.settleRejected += 1;
          return reply(200, result);
        } catch (err) {
          if (err?.code === "FACILITATOR_TIMEOUT") {
            counters.errors += 1;
            // Fail closed. A timed-out settle may still land on-chain;
            // the caller must reconcile by payer/auth-entry, not retry blind.
            return reply(504, { error: "facilitator_timeout" });
          }
          throw err;
        } finally {
          release();
        }
      }
      return reply(404, { error: "not_found" });
    } catch (err) {
      counters.errors += 1;
      // Fail closed; never leak internals or the secret.
      return reply(500, { error: "facilitator_error" });
    } finally {
      emit(JSON.stringify({
        ts: new Date().toISOString(), requestId, method: req.method, path,
        status, ms: Date.now() - t0,
        client: hashClientKey(clientKey(req, config)),
      }));
    }
  };
}

/** Start listening with DoS timeouts; resolves once bound. */
export function startServer({ facilitator, config, facilitatorAddress = "", log }) {
  const server = createServer(createHandler({ facilitator, config, facilitatorAddress, log }));
  server.headersTimeout = config.headersTimeoutMs ?? 10000;
  server.requestTimeout = config.requestTimeoutMs ?? 120000;
  server.keepAliveTimeout = 5000;
  server.maxConnections = config.maxConnections ?? 128;
  server.maxHeadersCount = 64;
  return new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(config.port, config.host, () => resolve(server));
  });
}

/**
 * Graceful shutdown on SIGTERM/SIGINT: stop accepting, drain in-flight
 * up to graceMs, then force-close. Returns an uninstall function.
 */
export function installShutdown(server, { signals = ["SIGTERM", "SIGINT"], graceMs = 10000, proc = process, log = console.log } = {}) {
  let closing = false;
  const onSignal = (signal) => {
    if (closing) return;
    closing = true;
    log(`x402 facilitator ${signal}: draining`);
    const force = setTimeout(() => server.closeAllConnections?.(), graceMs);
    force.unref?.();
    server.close(() => {
      clearTimeout(force);
      log("x402 facilitator drained, exiting");
      proc.exit?.(0);
    });
  };
  for (const s of signals) proc.on(s, onSignal);
  return () => { for (const s of signals) proc.removeListener?.(s, onSignal); };
}

/** CLI entry. deps injectable for tests; secret read from env only. */
export async function main(env = process.env, deps = {}) {
  const config = parseConfig(env);
  const make = deps.makeFacilitator || makeFacilitator;
  const start = deps.startServer || startServer;
  const log = deps.log || console.log;
  const { facilitator, facilitatorAddress } = await make(env.FACILITATOR_SECRET, config);
  const server = await start({ facilitator, config, facilitatorAddress, log });
  const addr = server.address();
  (deps.installShutdown || installShutdown)(server, { log });
  log(`x402 self-host facilitator listening http://${config.host}:${addr.port} ` +
      `network=${config.network} facilitator=${facilitatorAddress} ` +
      `maxAmount=${config.maxAmount} auth=${config.apiKey ? "bearer" : "open"} ` +
      `trustProxy=${config.trustProxy} maxConcurrentSettle=${config.maxConcurrentSettle}`);
  return server;
}

const invokedDirectly =
  process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href;
if (invokedDirectly) {
  main().catch((err) => {
    console.error(`facilitator failed to start: ${err.message}`);
    process.exit(1);
  });
}
