import { test } from "node:test";
import assert from "node:assert/strict";
import { evaluateHealth, checkOnce, alert, main } from "./monitor.mjs";

const health = { ok: true, network: "stellar:testnet", scheme: "exact",
  selfHosted: true, uptimeSeconds: 42, counters: { requests: 3 } };
const supported = { kinds: [{ x402Version: 2, scheme: "exact", network: "stellar:testnet" }] };

test("evaluateHealth accepts exact testnet, rejects every deviation", () => {
  assert.deepEqual(evaluateHealth(health, supported), []);
  assert.ok(evaluateHealth({ ...health, ok: false }, supported).includes("health_not_ok"));
  assert.ok(evaluateHealth({ ...health, network: "stellar:pubnet" }, supported).includes("wrong_network"));
  assert.ok(evaluateHealth(health, { kinds: [] }).includes("supported_missing_exact_testnet_v2"));
  assert.ok(evaluateHealth(null, null).length >= 3);
});

const fetchOk = async (url) => ({
  status: 200,
  json: async () => (url.endsWith("/health") ? health : supported),
});

test("checkOnce healthy and HTTP-failure paths", async () => {
  const ok = await checkOnce({ baseUrl: "http://x", fetchImpl: fetchOk });
  assert.equal(ok.ok, true);
  assert.equal(ok.uptimeSeconds, 42);
  await assert.rejects(checkOnce({
    baseUrl: "http://x",
    fetchImpl: async () => ({ status: 503, json: async () => ({}) }),
  }), /HTTP 503/);
});

test("alert posts only when webhook set", async () => {
  assert.equal(await alert("", "hi", fetchOk), false);
  let body = null;
  const ok = await alert("http://hook", "down", async (url, opts) => {
    body = JSON.parse(opts.body);
    return { status: 200 };
  });
  assert.equal(ok, true);
  assert.equal(body.text, "down");
});

test("main exit 0 healthy, exit 2 + alert unhealthy, alert failure masked", async () => {
  const logs = [];
  assert.equal(await main({}, { fetchImpl: fetchOk, log: (l) => logs.push(l) }), 0);
  let alerted = "";
  const code = await main({ X402_ALERT_WEBHOOK: "http://hook" }, {
    checkOnce: async () => ({ ok: false, problems: ["health_not_ok"] }),
    alert: async (hook, text) => { alerted = text; throw new Error("hook down"); },
    log: (l) => logs.push(l),
  });
  assert.equal(code, 2);
  assert.ok(alerted.includes("UNHEALTHY"));
  const down = await main({}, {
    checkOnce: async () => { throw new Error("ECONNREFUSED"); },
    log: (l) => logs.push(l),
  });
  assert.equal(down, 2);
});
