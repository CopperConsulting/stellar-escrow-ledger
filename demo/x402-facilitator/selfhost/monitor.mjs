#!/usr/bin/env node
/**
 * x402 facilitator monitor (rule 13 automation).
 * Purpose: detect a dead/wrong facilitator within one timer tick.
 * Invocation: `node monitor.mjs` (env below), e.g. from a systemd timer.
 * Inputs: GET $X402_MONITOR_URL/health and /supported.
 * Outputs: one JSON line; exit 0 healthy, exit 2 unhealthy (fail mode =
 * alert: non-zero exit + optional webhook POST). Evidence: the JSON line
 * in the journal. Disable: stop/disable the timer. Negative controls:
 * monitor.test.mjs (down, wrong network, missing scheme, webhook fail).
 * Env: X402_MONITOR_URL (default https://x402.copperconsulting.xyz),
 * X402_ALERT_WEBHOOK (optional POST {text} JSON, e.g. ntfy/Slack-style),
 * X402_MONITOR_TIMEOUT_MS (default 10000).
 */
import { pathToFileURL } from "node:url";

export function evaluateHealth(health, supported) {
  const problems = [];
  if (!health || health.ok !== true) problems.push("health_not_ok");
  if (health?.network !== "stellar:testnet") problems.push("wrong_network");
  if (health?.scheme !== "exact") problems.push("wrong_scheme");
  if (health?.selfHosted !== true) problems.push("not_self_hosted");
  const kinds = supported?.kinds;
  if (!Array.isArray(kinds) || !kinds.some(
    (k) => k.scheme === "exact" && k.network === "stellar:testnet" && k.x402Version === 2)) {
    problems.push("supported_missing_exact_testnet_v2");
  }
  return problems;
}

export async function checkOnce({ baseUrl, fetchImpl = fetch, timeoutMs = 10000 }) {
  const get = async (path) => {
    const res = await fetchImpl(`${baseUrl}${path}`, {
      signal: AbortSignal.timeout(timeoutMs),
    });
    if (res.status !== 200) throw new Error(`${path} HTTP ${res.status}`);
    return res.json();
  };
  const [health, supported] = await Promise.all([get("/health"), get("/supported")]);
  const problems = evaluateHealth(health, supported);
  return { ok: problems.length === 0, problems, counters: health?.counters ?? null,
           uptimeSeconds: health?.uptimeSeconds ?? null };
}

export async function alert(webhook, text, fetchImpl = fetch) {
  if (!webhook) return false;
  const res = await fetchImpl(webhook, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text }),
    signal: AbortSignal.timeout(10000),
  });
  return res.status >= 200 && res.status < 300;
}

export async function main(env = process.env, deps = {}) {
  const baseUrl = (env.X402_MONITOR_URL || "https://x402.copperconsulting.xyz").replace(/\/$/, "");
  const log = deps.log || console.log;
  let result;
  try {
    result = await (deps.checkOnce || checkOnce)({
      baseUrl, fetchImpl: deps.fetchImpl,
      timeoutMs: Number(env.X402_MONITOR_TIMEOUT_MS || 10000),
    });
  } catch (err) {
    result = { ok: false, problems: [`unreachable: ${err.message}`] };
  }
  log(JSON.stringify({ ts: new Date().toISOString(), monitor: "x402", baseUrl, ...result }));
  if (!result.ok) {
    try {
      await (deps.alert || alert)(
        env.X402_ALERT_WEBHOOK,
        `x402 facilitator UNHEALTHY ${baseUrl}: ${result.problems.join(", ")}`,
        deps.fetchImpl);
    } catch { /* alert failure must not mask the health failure exit */ }
    return 2;
  }
  return 0;
}

const invokedDirectly =
  process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href;
if (invokedDirectly) {
  main().then((code) => process.exit(code));
}
