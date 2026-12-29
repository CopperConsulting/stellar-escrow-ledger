/* Frontend tests for docs/app (Vue live escrow explorer).
 * Run: node --test tests/frontend/
 * Fixtures below are real Soroban RPC getLedgerEntries responses captured
 * 2026-12-29 from testnet contract CAAIMBF7... (escrow 0 + instance), so
 * the XDR/ScVal codec is tested against chain truth, not invented bytes.
 * Negative controls included: bad checksum, truncated XDR, RPC/HTTP
 * errors, not-found escrow, invalid ids.
 */
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const crypto = require("node:crypto");
const path = require("node:path");
const api = require("../../docs/app/app.js");
const ROOT = path.join(__dirname, "..", "..");
const read = (p) => fs.readFileSync(path.join(ROOT, p), "utf8");
const FIXTURE_ESCROW_KEY = "AAAABgAAAAEAhgS/TIpLLwqILGsHzora1g+nOK+UwInRmtMAEI3BhAAAABAAAAABAAAAAgAAAA8AAAAGRXNjcm93AAAAAAAFAAAAAAAAAAAAAAAB";
const FIXTURE_ESCROW_XDR = "AAAABgAAAAAAAAABAIYEv0yKSy8KiCxrB86K2tYPpzivlMCJ0ZrTABCNwYQAAAAQAAAAAQAAAAIAAAAPAAAABkVzY3JvdwAAAAAABQAAAAAAAAAAAAAAAQAAABEAAAABAAAACwAAAA8AAAAGYW1vdW50AAAAAAAKAAAAAAAAAAAAAAAAAJiWgAAAAA8AAAAKYXJiaXRyYXRvcgAAAAAAEgAAAAAAAAAAkxJgmatQqiIG1g6d1kobBrV+7bPbW8HefdHwNsJgZowAAAAPAAAAEGNoYWxsZW5nZV93aW5kb3cAAAAFAAAAAAAAADwAAAAPAAAABmNsaWVudAAAAAAAEgAAAAAAAAAAbC5QYd4ShliD9CdNuKOsF/KDRXWfI4l2HNzNBBPJHF0AAAAPAAAACmZyZWVsYW5jZXIAAAAAABIAAAAAAAAAAIUCahYX0y6+WtGY08aBYE/3joHeasD9d5uym+3D3nUBAAAADwAAAAptaWxlc3RvbmVzAAAAAAAQAAAAAQAAAAIAAAARAAAAAQAAAAQAAAAPAAAABmFtb3VudAAAAAAACgAAAAAAAAAAAAAAAABbjYAAAAAPAAAAEGRlbGl2ZXJhYmxlX2hhc2gAAAANAAAAIK8KgexuPWsTnmHe71OYYkRyue50jaIchqJC4rQ//A6vAAAADwAAAAxkZWxpdmVyZWRfYXQAAAAFAAAAAGszGgIAAAAPAAAABnN0YXR1cwAAAAAAEAAAAAEAAAABAAAADwAAAARQYWlkAAAAEQAAAAEAAAAEAAAADwAAAAZhbW91bnQAAAAAAAoAAAAAAAAAAAAAAAAAPQkAAAAADwAAABBkZWxpdmVyYWJsZV9oYXNoAAAADQAAACAZoY1zZUKn2DmoxZK509U7w82NtQUvlrDDSojgo5BTNQAAAA8AAAAMZGVsaXZlcmVkX2F0AAAABQAAAABrMxoMAAAADwAAAAZzdGF0dXMAAAAAABAAAAABAAAAAQAAAA8AAAAEUGFpZAAAAA8AAAAMcmVmdW5kX2FmdGVyAAAABQAAAABrMzYYAAAADwAAAA1yZWxlYXNlX2FmdGVyAAAAAAAABQAAAABrMxn4AAAADwAAAA9yZWxlYXNlZF9hbW91bnQAAAAACgAAAAAAAAAAAAAAAACYloAAAAAPAAAABnN0YXR1cwAAAAAAEAAAAAEAAAABAAAADwAAAAhSZWxlYXNlZAAAAA8AAAAFdG9rZW4AAAAAAAASAAAAAdeSi3LCcDzP6vfrn/TvTVBKVai5efybRQ6iyEK00c5h";
const FIXTURE_INSTANCE_KEY = "AAAABgAAAAEAhgS/TIpLLwqILGsHzora1g+nOK+UwInRmtMAEI3BhAAAABQAAAAB";
const FIXTURE_INSTANCE_XDR = "AAAABgAAAAAAAAABAIYEv0yKSy8KiCxrB86K2tYPpzivlMCJ0ZrTABCNwYQAAAAUAAAAAQAAABMAAAAA3Gy6mxkLqGyiiKfvO8ph88vGU5EFIgErDRvVIBK2CUgAAAABAAAAAQAAABAAAAABAAAAAQAAAA8AAAAGTmV4dElkAAAAAAAFAAAAAAAAAAQ=";
const V2 = "CAAIMBF7JSFEWLYKRAWGWB6ORLNNMD5HHCXZJQEJ2GNNGAAQRXAYJXIB";

/* ---- strkey / base32 ---- */
test("strkey round-trips every deployed contract id", () => {
  for (const c of api.CONTRACTS) {
    const d = api.strkeyDecode(c.id);
    assert.equal(d.kind, "contract");
    assert.equal(api.strkeyEncode("contract", d.payload), c.id);
  }
});
test("strkey rejects a corrupted checksum (negative control)", () => {
  const bad = V2.slice(0, -1) + (V2.endsWith("B") ? "C" : "B");
  assert.throws(() => api.strkeyDecode(bad), /checksum/);
  assert.equal(api.isContractId(bad), false);
});
test("isContractId rejects accounts, short and empty input", () => {
  assert.equal(api.isContractId("GBWC4UDB3YJIMWED6QTU3OFDVQL7FA2FOWPSHCLWDTOM2BATZEOF2BVZ"), false);
  assert.equal(api.isContractId("CAAI"), false);
  assert.equal(api.isContractId(""), false);
  assert.equal(api.isContractId(null), false);
});
test("base32 round-trips seeded byte patterns", () => {
  for (let seed = 1; seed < 40; seed++) {
    const bytes = new Uint8Array(35).map((_, i) => (seed * 37 + i * 11) & 255);
    assert.deepEqual(api.base32Decode(api.base32Encode(bytes)), bytes);
  }
});
test("base32 rejects invalid characters", () => {
  assert.throws(() => api.base32Decode("ABC!"), /invalid base32/);
});

/* ---- XDR / ScVal codec against live fixtures ---- */
test("ledgerKeyEscrow reproduces the exact key RPC answered", () => {
  assert.equal(api.ledgerKeyEscrow(V2, 0n), FIXTURE_ESCROW_KEY);
});
test("ledgerKeyInstance reproduces the exact key RPC answered", () => {
  assert.equal(api.ledgerKeyInstance(V2), FIXTURE_INSTANCE_KEY);
});
test("escrow fixture decodes to the proven Released escrow 0", () => {
  const e = api.parseContractDataEntry(FIXTURE_ESCROW_XDR);
  assert.equal(e.contract, V2);
  assert.deepEqual(e.key, ["Escrow", 0n]);
  assert.equal(e.durability, 1);
  const esc = api.normalizeEscrow(e.val);
  assert.equal(esc.status, "Released");
  assert.equal(esc.amount, 10000000n);
  assert.equal(esc.releasedAmount, 10000000n);
  assert.equal(esc.legacy, false);
  assert.deepEqual(esc.milestones.map((m) => [m.status, m.amount]),
    [["Paid", 6000000n], ["Paid", 4000000n]]);
  assert.match(esc.client, /^G[A-Z2-7]{55}$/);
  assert.match(esc.token, /^C[A-Z2-7]{55}$/);
  assert.equal(esc.milestones[0].deliverableHash.length, 64);
});
test("instance fixture yields live count NextId=4", () => {
  assert.equal(api.countFromInstanceEntry(FIXTURE_INSTANCE_XDR), 4n);
});
test("truncated XDR fails closed (negative control)", () => {
  const bytes = api.base64ToBytes(FIXTURE_ESCROW_XDR).slice(0, 40);
  assert.throws(() => api.parseContractDataEntry(api.bytesToBase64(bytes)));
});
test("non-contractData entry type is rejected", () => {
  const w = new api.Writer(); w.i32(0); w.i32(0);
  assert.throws(() => api.parseContractDataEntry(api.bytesToBase64(w.build())), /contractData/);
});
test("legacy v1 escrow shape normalizes to one milestone", () => {
  const esc = api.normalizeEscrow({
    amount: 10000000n, client: "GCLIENT", freelancer: "GFREE",
    deliverable_hash: "ab".repeat(32), status: ["Refunded"],
    token: "CTOKEN", release_after: 10n, refund_after: 20n,
  });
  assert.equal(esc.legacy, true);
  assert.equal(esc.releasedAmount, 0n); // refunded: nothing released
  assert.equal(esc.milestones.length, 1);
  assert.equal(esc.challengeWindow, null);
});
test("normalizeEscrow rejects non-map values", () => {
  assert.throws(() => api.normalizeEscrow(null), /not a map/);
  assert.throws(() => api.normalizeEscrow(42), /not a map/);
});

/* ---- formatting / derivation ---- */
test("formatUnits renders stroops exactly", () => {
  assert.equal(api.formatUnits(0n), "0");
  assert.equal(api.formatUnits(1n), "0.0000001");
  assert.equal(api.formatUnits(6000000n), "0.6");
  assert.equal(api.formatUnits(10000000n), "1");
  assert.equal(api.formatUnits(123456789n), "12.3456789");
  assert.equal(api.formatUnits(-25000000n), "-2.5");
});
test("progressPercent is exact and clamped", () => {
  assert.equal(api.progressPercent(6000000n, 10000000n), 60);
  assert.equal(api.progressPercent(0n, 0n), 0);
  assert.equal(api.progressPercent(20000000n, 10000000n), 100);
  assert.equal(api.progressPercent(1n, 3n), 33.33);
});
test("truncateMiddle keeps head/tail and short strings intact", () => {
  assert.equal(api.truncateMiddle(V2, 8, 6), "CAAIMBF7…AYJXIB");
  assert.equal(api.truncateMiddle("abc"), "abc");
});
test("formatTimestamp renders UTC and dash for zero", () => {
  assert.equal(api.formatTimestamp(0n), "—");
  assert.match(api.formatTimestamp(1798583157n), /^2026-12-29 \d\d:\d\d:\d\d UTC$/);
});
test("explorer URLs route tx/contract/account correctly", () => {
  assert.equal(api.explorerTx("ab".repeat(32)),
    "https://stellar.expert/explorer/testnet/tx/" + "ab".repeat(32));
  assert.match(api.explorerContract(V2), /\/contract\/CAAIMBF7/);
  assert.match(api.explorerAddress("GBWC4UDB3YJIMWED6QTU3OFDVQL7FA2FOWPSHCLWDTOM2BATZEOF2BVZ"), /\/account\/G/);
  assert.match(api.explorerAddress(V2), /\/contract\/C/);
});
test("statusTone maps every lifecycle state", () => {
  for (const s of ["Released", "Settled", "Paid"]) assert.equal(api.statusTone(s), "ok");
  for (const s of ["Disputed", "Refunded"]) assert.equal(api.statusTone(s), "warn");
  assert.equal(api.statusTone("Funded"), "info");
  assert.equal(api.statusTone("Whatever"), "muted");
});
test("validateEscrowId accepts ids and rejects junk", () => {
  assert.deepEqual(api.validateEscrowId(" 0 "), { ok: true, id: 0n });
  assert.equal(api.validateEscrowId("42").id, 42n);
  for (const bad of ["", "-1", "1.5", "abc", "1e3", "18446744073709551616"])
    assert.equal(api.validateEscrowId(bad).ok, false, bad);
});

/* ---- live-read behavior with injected fetch ---- */
const jsonRes = (body, ok = true, status = 200) =>
  Promise.resolve({ ok, status, json: () => Promise.resolve(body) });
test("fetchEscrowState decodes count+escrow in one round trip", async () => {
  let seen;
  const fetchFn = (url, opts) => { seen = JSON.parse(opts.body);
    return jsonRes({ result: { latestLedger: 6512202, entries: [
      { xdr: FIXTURE_INSTANCE_XDR }, { xdr: FIXTURE_ESCROW_XDR }] } }); };
  const r = await api.fetchEscrowState(fetchFn, V2, 0n);
  assert.equal(seen.method, "getLedgerEntries");
  assert.deepEqual(seen.params.keys, [FIXTURE_INSTANCE_KEY, FIXTURE_ESCROW_KEY]);
  assert.equal(r.count, 4n);
  assert.equal(r.escrow.status, "Released");
  assert.equal(r.latestLedger, 6512202);
});
test("fetchEscrowState resolves not-found as escrow:null, not error", async () => {
  const fetchFn = () => jsonRes({ result: { latestLedger: 1, entries: [{ xdr: FIXTURE_INSTANCE_XDR }] } });
  const r = await api.fetchEscrowState(fetchFn, V2, 999n);
  assert.equal(r.escrow, null);
  assert.equal(r.count, 4n);
});
test("fetchEscrowState surfaces RPC errors", async () => {
  const fetchFn = () => jsonRes({ error: { code: -32602, message: "bad key" } });
  await assert.rejects(api.fetchEscrowState(fetchFn, V2, 0n), /bad key/);
});
test("fetchEscrowState surfaces HTTP errors", async () => {
  const fetchFn = () => jsonRes({}, false, 503);
  await assert.rejects(api.fetchEscrowState(fetchFn, V2, 0n), /HTTP 503/);
});
test("fetchEscrowState rejects invalid contract before any fetch", async () => {
  let called = false;
  await assert.rejects(
    api.fetchEscrowState(() => { called = true; }, "nope", 0n), /Invalid contract/);
  assert.equal(called, false);
});
test("rpcCall maps abort to a retryable timeout message", async () => {
  const fetchFn = () => { const e = new Error("aborted"); e.name = "AbortError"; return Promise.reject(e); };
  await assert.rejects(api.rpcCall(fetchFn, "getHealth", {}), /timed out/);
});
test("verifyTx reports successful Horizon transaction", async () => {
  const r = await api.verifyTx(() => jsonRes({ successful: true, ledger: 6497472 }), "ab".repeat(32));
  assert.deepEqual(r, { hash: "ab".repeat(32), found: true, successful: true, ledger: 6497472 });
});
test("verifyTx reports 404 as not found, HTTP 500 as error", async () => {
  const nf = await api.verifyTx(() => jsonRes({}, false, 404), "cd".repeat(32));
  assert.equal(nf.found, false);
  await assert.rejects(api.verifyTx(() => jsonRes({}, false, 500), "cd".repeat(32)), /HTTP 500/);
});

/* ---- app structure, a11y, honesty ---- */
test("contract catalog: valid unique ids with honest scope notes", () => {
  const ids = api.CONTRACTS.map((c) => c.id);
  assert.equal(new Set(ids).size, ids.length);
  for (const c of api.CONTRACTS) {
    assert.ok(api.isContractId(c.id), c.id);
    assert.ok(c.note.length > 30, c.label);
  }
  const all = api.CONTRACTS.map((c) => c.note).join(" ");
  assert.match(all, /not current source/);
  assert.match(all, /exercised live/);
  assert.doesNotMatch(all, /not yet exercised|auth unexercised/);
});
test("proven txs are unique 64-hex and all appear on the judge page", () => {
  const page = read("docs/index.html");
  const hashes = api.PROVEN_TXS.map((t) => t.hash);
  assert.equal(new Set(hashes).size, hashes.length);
  for (const h of hashes) { assert.match(h, /^[0-9a-f]{64}$/); assert.ok(page.includes(h), h); }
});
test("index.html: lang, viewport, noscript fallback, no CDN scripts", () => {
  const html = read("docs/app/index.html");
  assert.match(html, /lang="en"/);
  assert.match(html, /width=device-width,initial-scale=1/);
  assert.match(html, /<noscript>/);
  assert.doesNotMatch(html, /<script[^>]+src="https?:/);
  assert.match(html, /vendor\/vue\.global\.prod\.js/);
});
test("vendored Vue matches the pinned sha256 in VENDOR.md", () => {
  const bytes = fs.readFileSync(path.join(ROOT, "docs/app/vendor/vue.global.prod.js"));
  const sha = crypto.createHash("sha256").update(bytes).digest("hex");
  assert.ok(read("docs/app/vendor/VENDOR.md").includes(sha));
  assert.match(bytes.slice(0, 200).toString(), /vue v3\.5\.22/);
});
test("app.js template carries a11y hooks and state banners", () => {
  const js = read("docs/app/app.js");
  for (const frag of ['aria-live="polite"', 'role="alert"', 'role="progressbar"',
    'aria-busy', 'class="skip"', 'for="contract"', 'for="escrow-id"',
    "Retry live read", "No escrow", "Reading contract storage"])
    assert.ok(js.includes(frag), frag);
});
test("style.css is mobile-first with touch targets and reduced motion", () => {
  const css = read("docs/app/style.css");
  assert.match(css, /min-height:48px/);            // touch targets
  assert.match(css, /@media\(min-width:640px\)/);  // enhance upward
  assert.match(css, /:focus-visible\{outline:3px/);
  assert.match(css, /prefers-reduced-motion/);
  assert.doesNotMatch(css, /(?<!max-)(?<!min-)width:\s*[4-9]\d\dpx/); // no fixed wide layout
});
test("judge page links the live app and stays framework-free", () => {
  const page = read("docs/index.html");
  assert.ok(page.includes('href="app/"'));
  assert.doesNotMatch(page.toLowerCase(), /unpkg/); assert.match(page, /href="app\//); assert.match(page, /Vue 3/); // Vue app linked, vendored in docs/app/; judge page itself framework-free, no CDN
});
test("no personal name anywhere in the app", () => {
  const pat = new RegExp(["Der" + "ek", "Will" + "iams"].join("|"));
  for (const p of ["docs/app/index.html", "docs/app/app.js", "docs/app/style.css"])
    assert.doesNotMatch(read(p), pat, p);
});
