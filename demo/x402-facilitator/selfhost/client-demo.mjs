#!/usr/bin/env node
/**
 * Payer-side demo against the self-hosted facilitator: build an exact
 * payment payload (signed Soroban auth entry, via @x402/stellar client),
 * POST /verify + /settle to the facilitator, then run two negative
 * controls against the same facilitator:
 *   1. tampered requirements (amount + 1 base unit) must not settle;
 *   2. replaying the settled payload must not settle again.
 * Testnet only. Secrets come from env only and are never printed:
 *   FACILITATOR_URL   default http://127.0.0.1:4021
 *   PAYER_SECRET      payer S... key (testnet, holds testnet USDC)
 *   PAY_TO            recipient G... address
 *   AMOUNT            base units, default 1000000 (0.10 USDC)
 *   X402_FACILITATOR_API_KEY  optional bearer key for the facilitator
 *   EVIDENCE_PATH     optional: write the evidence JSON here
 * Exit 0 only if verify+settle succeed and both negatives fail closed.
 */
import { writeFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
import { NETWORK, USDC_TESTNET_SAC } from "./facilitator-server.mjs";

export function buildRequirements(payTo, amount = "1000000") {
  if (!/^[GCM][A-Z2-7]{55}$/.test(payTo || "")) {
    throw new Error("PAY_TO must be a Stellar address");
  }
  if (!/^\d+$/.test(amount) || BigInt(amount) <= 0n) {
    throw new Error("AMOUNT must be a positive integer string (base units)");
  }
  return {
    scheme: "exact",
    network: NETWORK,
    amount,
    asset: USDC_TESTNET_SAC,
    payTo,
    maxTimeoutSeconds: 120,
    extra: { areFeesSponsored: true },
  };
}

/** Sign the auth entry with the payer key; returns a full PaymentPayload. */
export async function createPayload(payerSecret, requirements) {
  if (!payerSecret) throw new Error("PAYER_SECRET env var is required");
  const { ExactStellarScheme } = await import("@x402/stellar/exact/client");
  const { createEd25519Signer } = await import("@x402/stellar");
  const signer = createEd25519Signer(payerSecret, NETWORK);
  const client = new ExactStellarScheme(signer);
  const partial = await client.createPaymentPayload(2, requirements);
  return {
    x402Version: 2,
    accepted: requirements,
    payload: partial.payload,
    payer: signer.address,
  };
}

export async function postJson(fetchImpl, url, body, apiKey = "") {
  const headers = { "Content-Type": "application/json" };
  if (apiKey) headers.Authorization = `Bearer ${apiKey}`;
  const res = await fetchImpl(url, {
    method: "POST",
    headers,
    body: JSON.stringify(body),
  });
  let json = null;
  try {
    json = await res.json();
  } catch {
    json = null;
  }
  return { status: res.status, json };
}

export async function getJson(fetchImpl, url) {
  const res = await fetchImpl(url);
  let json = null;
  try {
    json = await res.json();
  } catch {
    json = null;
  }
  return { status: res.status, json };
}

/**
 * Full run. fetchImpl/createPayloadImpl injectable for offline tests.
 * Returns the evidence object; throws if any expectation is violated.
 */
export async function runDemo({
  facilitatorUrl,
  payerSecret,
  payTo,
  amount = "1000000",
  apiKey = "",
  fetchImpl = fetch,
  createPayloadImpl = createPayload,
  now = () => new Date().toISOString(),
}) {
  const base = facilitatorUrl.replace(/\/$/, "");
  const requirements = buildRequirements(payTo, amount);
  const supported = await getJson(fetchImpl, `${base}/supported`);
  if (supported.status !== 200) {
    throw new Error(`GET /supported -> ${supported.status}`);
  }
  const kinds = supported.json?.kinds || [];
  if (!kinds.some((k) => k.scheme === "exact" && k.network === NETWORK)) {
    throw new Error(`/supported does not advertise exact on ${NETWORK}: ${JSON.stringify(kinds)}`);
  }
  const created = await createPayloadImpl(payerSecret, requirements);
  const { payer, ...paymentPayload } = created;
  const envelope = { x402Version: 2, paymentPayload, paymentRequirements: requirements };

  const verify = await postJson(fetchImpl, `${base}/verify`, envelope, apiKey);
  if (!verify.json?.isValid) {
    throw new Error(`verify rejected: ${JSON.stringify(verify.json)}`);
  }
  const settle = await postJson(fetchImpl, `${base}/settle`, envelope, apiKey);
  if (!settle.json?.success || !/^[0-9a-f]{64}$/.test(settle.json.transaction || "")) {
    throw new Error(`settle failed: ${JSON.stringify(settle.json)}`);
  }
  // Negative 1: tampered amount in requirements must not settle.
  const tampered = {
    ...envelope,
    paymentRequirements: {
      ...requirements,
      amount: (BigInt(requirements.amount) + 1n).toString(),
    },
  };
  const tamperSettle = await postJson(fetchImpl, `${base}/settle`, tampered, apiKey);
  if (tamperSettle.json?.success) {
    throw new Error("tampered-amount settle unexpectedly succeeded");
  }
  // Negative 2: replaying the settled payload must not settle again
  // (the auth-entry nonce is consumed on-chain).
  const replaySettle = await postJson(fetchImpl, `${base}/settle`, envelope, apiKey);
  if (replaySettle.json?.success) {
    throw new Error("replay settle unexpectedly succeeded");
  }
  return {
    kind: "x402-selfhost-facilitator-settle",
    network: NETWORK,
    scheme: "exact",
    asset: requirements.asset,
    amount: requirements.amount,
    payer: settle.json.payer || payer || null,
    payTo,
    facilitatorUrl: base,
    supported: kinds,
    verify: verify.json,
    settle: settle.json,
    negativeControls: {
      tamperedAmountSettle: tamperSettle.json,
      replaySettle: replaySettle.json,
    },
    recordedAt: now(),
  };
}

export async function main(env = process.env, deps = {}) {
  const log = deps.log || console.log;
  const run = deps.runDemo || runDemo;
  const evidence = await run({
    facilitatorUrl: env.FACILITATOR_URL || "http://127.0.0.1:4021",
    payerSecret: env.PAYER_SECRET,
    payTo: env.PAY_TO,
    amount: env.AMOUNT || "1000000",
    apiKey: env.X402_FACILITATOR_API_KEY || "",
  });
  if (env.EVIDENCE_PATH) {
    (deps.writeFileSync || writeFileSync)(
      env.EVIDENCE_PATH, JSON.stringify(evidence, null, 2) + "\n");
    log(`evidence written to ${env.EVIDENCE_PATH}`);
  }
  log(`settle success tx=${evidence.settle.transaction} payer=${evidence.payer} ` +
      `payTo=${evidence.payTo} amount=${evidence.amount} network=${evidence.network}`);
  log(`negative controls failed closed: tampered=${evidence.negativeControls.tamperedAmountSettle.errorReason} ` +
      `replay=${evidence.negativeControls.replaySettle.errorReason}`);
  return evidence;
}

const invokedDirectly =
  process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href;
if (invokedDirectly) {
  main().catch((err) => {
    console.error(`client demo failed: ${err.message}`);
    process.exit(1);
  });
}
