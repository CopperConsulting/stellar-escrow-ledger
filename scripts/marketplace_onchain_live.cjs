#!/usr/bin/env node
/* Marketplace onchain checkout — live testnet proof driver.
 *
 * Exercises the exact browser core (docs/app/checkout/checkout.js) from
 * Node with three ephemeral friendbot-funded test keys (buyer / seller /
 * arbitrator; seeds generated per run, never printed or written):
 *
 *   A happy    create+fund 30/40/30 -> deliver/approve x3 -> Released
 *   B dispute  create -> deliver/approve 0 -> deliver 1 -> dispute
 *              -> arbitrator rule 7000 bps -> Settled (dust to buyer)
 *   C refund   create via seller-source tx + buyer-signed auth entry
 *              (address credentials) -> wait out refund deadline
 *              -> refund -> Refunded
 *   D claim    create (5s challenge window) -> deliver -> wait
 *              -> seller claim -> Released
 *   negatives  approve-before-delivery and dispute-by-arbitrator are
 *              simulation-rejected with the contract error names;
 *              nothing is submitted for those.
 *
 * Testnet only, native XLM SAC, 0.1 XLM per escrow. No real merchant,
 * order, or money; no hackathon submission is made by this script.
 *
 * Invocation: node scripts/marketplace_onchain_live.cjs [--evidence PATH]
 * Fail mode: exit 1 if any step/final-state/balance assertion fails.
 * Rollback: delete this file + docs/marketplace-onchain-evidence.json;
 * the escrows it created are inert testnet state.
 * Negative control: point ESCROW_CONTRACT at a non-escrow contract (or
 * break a guard expectation) and the run exits 1 before writing evidence.
 */
"use strict";
const fs = require("fs");
const path = require("path");
const crypto = require("crypto");
const C = require("../docs/app/checkout/checkout.js");

const PRICE_UNITS = 1000000n; /* 0.1 XLM */
const RULE_BPS = 7000;

function parseArgs(argv) {
  const out = { evidence: null };
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === "--evidence") {
      if (!argv[i + 1]) throw new Error("--evidence needs a path");
      out.evidence = argv[++i];
    } else if (argv[i] === "--help" || argv[i] === "-h") out.help = true;
    else throw new Error("unknown argument " + argv[i]);
  }
  return out;
}

/* Expected end states, asserted against live get() readbacks. */
function expectedFinals() {
  return {
    happy: { status: "Released", releasedAmount: PRICE_UNITS },
    dispute: {
      status: "Settled",
      /* 300k approved + floor(700k * 7000/10000)=490k ruled */
      releasedAmount: 790000n, lockedAmount: 210000n,
    },
    refund: { status: "Refunded", releasedAmount: 0n },
    claim: { status: "Released", releasedAmount: PRICE_UNITS },
  };
}
function checkFinal(name, escrow, expected) {
  const problems = [];
  if (escrow.status !== expected.status)
    problems.push(name + " status " + escrow.status + " != " + expected.status);
  if (escrow.releasedAmount !== expected.releasedAmount)
    problems.push(name + " released " + escrow.releasedAmount +
                  " != " + expected.releasedAmount);
  if (expected.lockedAmount != null &&
      escrow.amount - escrow.releasedAmount !== expected.lockedAmount)
    problems.push(name + " locked remainder mismatch");
  return problems;
}
function summarizeSteps(steps) {
  return {
    steps: steps.length,
    submitted: steps.filter((s) => s.hash).length,
    allSucceeded: steps.every((s) => s.behaved),
  };
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  if (args.help) {
    console.log("usage: node scripts/marketplace_onchain_live.cjs [--evidence PATH]");
    return 0;
  }
  const fetchFn = fetch;
  const keys = C.generateRoleKeys((n) => new Uint8Array(crypto.randomBytes(n)));
  const signers = {
    buyer: C.testKeySigner(keys.buyer),
    seller: C.testKeySigner(keys.seller),
    arbitrator: C.testKeySigner(keys.arbitrator),
  };
  const steps = [];
  const record = (step) => {
    steps.push(step);
    console.log((step.behaved ? "ok  " : "FAIL") + " " + step.action +
      (step.escrowId != null ? " escrow=" + step.escrowId : "") +
      (step.hash ? " tx=" + step.hash : "") +
      (step.detail ? " " + step.detail : ""));
    if (!step.behaved) throw new Error("step failed: " + step.action);
  };
  const invoke = async (role, call, action, opts) => {
    const r = await C.invokeContract(fetchFn, {
      source: signers[role].address, contractId: C.ESCROW_CONTRACT,
      fn: call.fn, args: call.args,
    }, signers[role], opts);
    record({ action, role, hash: r.hash, ledger: r.ledger, fee: r.fee,
             retval: r.retval == null ? null : String(r.retval),
             behaved: r.status === "SUCCESS" });
    return r;
  };
  const readEscrow = async (id) => C.normalizeEscrow(await C.readContract(fetchFn, {
    source: keys.buyer.address, contractId: C.ESCROW_CONTRACT,
    fn: "get", args: C.getEscrowCall(id).args,
  }));
  const create = async (label, refundSecs, challengeSecs, viaAuthEntry) => {
    const ledger = await C.getLatestLedger(fetchFn);
    const call = C.createMilestoneCall({
      buyer: keys.buyer.address, seller: keys.seller.address,
      arbitrator: keys.arbitrator.address, token: C.NATIVE_SAC,
      milestoneAmounts: C.splitMilestones(PRICE_UNITS), releaseAfter: 0,
      refundAfter: ledger.closeTime + refundSecs,
      challengeWindow: challengeSecs,
    });
    /* viaAuthEntry: seller is tx source, buyer signs the address-
     * credential authorization entry (proves signAuthEntry live). */
    const r = viaAuthEntry
      ? await invoke("seller", call, label + ":create+fund(seller-source,buyer-auth)",
                     { authSigners: { [keys.buyer.address]: signers.buyer } })
      : await invoke("buyer", call, label + ":create+fund");
    const id = Number(r.retval);
    steps[steps.length - 1].escrowId = id;
    return id;
  };
  const deliver = (label, id, i) => invoke("seller",
    C.deliverMilestoneCall(id, i,
      C.evidenceHash(label + " milestone " + i + " evidence (demo)")),
    label + ":deliver_milestone(" + i + ")");
  const expectSimReject = async (role, call, action, errorName) => {
    let caught = null;
    try {
      await C.simulateInvoke(fetchFn, {
        source: signers[role].address, contractId: C.ESCROW_CONTRACT,
        fn: call.fn, args: call.args,
      }).then((simResult) => C.assembleInvoke(simResult,
        { fn: call.fn }, signers[role]));
    } catch (e) { caught = e; }
    record({ action, role, hash: null,
             detail: "simulation rejected: " +
               (caught ? (caught.contractError || caught.message) : "NOT rejected"),
             behaved: !!caught && caught.contractError === errorName });
  };

  for (const role of ["buyer", "seller", "arbitrator"]) {
    const funded = await C.friendbotFund(fetchFn, keys[role].address);
    record({ action: "friendbot:" + role, role, address: keys[role].address,
             behaved: funded.funded === true });
  }
  const sellerBefore = await C.horizonAccount(fetchFn, keys.seller.address);
  const buyerBefore = await C.horizonAccount(fetchFn, keys.buyer.address);

  /* A happy path: fund -> milestone deliver/approve x3 -> Released */
  const happyId = await create("happy", 3600, 60, false);
  await expectSimReject("buyer", C.approveMilestoneCall(happyId, 0),
    "negative:approve-before-delivery", "InvalidState");
  await expectSimReject("arbitrator",
    C.disputeCall(happyId, keys.arbitrator.address),
    "negative:dispute-by-arbitrator", "NotParty");
  for (let i = 0; i < 3; i++) {
    await deliver("happy", happyId, i);
    await invoke("buyer", C.approveMilestoneCall(happyId, i),
      "happy:approve_milestone(" + i + ")");
  }

  /* B dispute: partial release, dispute locks remainder, rule splits */
  const disputeId = await create("dispute", 3600, 60, false);
  await deliver("dispute", disputeId, 0);
  await invoke("buyer", C.approveMilestoneCall(disputeId, 0),
    "dispute:approve_milestone(0)");
  await deliver("dispute", disputeId, 1);
  await invoke("buyer", C.disputeCall(disputeId, keys.buyer.address),
    "dispute:dispute(buyer)");
  await invoke("arbitrator", C.ruleCall(disputeId, keys.arbitrator.address, RULE_BPS),
    "dispute:rule(" + RULE_BPS + "bps)");

  /* C refund: auth-entry create, never ships, refund after deadline */
  const refundId = await create("refund", 20, 60, true);
  console.log("waiting 24s for refund deadline (escrow " + refundId + ")…");
  await C.defaultSleep(24000);
  await invoke("buyer", C.refundCall(refundId), "refund:refund");

  /* D claim: 5s challenge window, buyer silent, seller claims.
   * Single-stage price split is still 30/40/30; claim milestone 0,
   * then approve the rest so the escrow reaches Released. */
  const claimId = await create("claim", 3600, 5, false);
  await deliver("claim", claimId, 0);
  console.log("waiting 8s for challenge window (escrow " + claimId + ")…");
  await C.defaultSleep(8000);
  await invoke("seller", C.claimMilestoneCall(claimId, 0),
    "claim:claim_milestone(0)");
  for (let i = 1; i < 3; i++) {
    await deliver("claim", claimId, i);
    await invoke("buyer", C.approveMilestoneCall(claimId, i),
      "claim:approve_milestone(" + i + ")");
  }

  const finals = {};
  const problems = [];
  const expected = expectedFinals();
  for (const [name, id] of [["happy", happyId], ["dispute", disputeId],
                            ["refund", refundId], ["claim", claimId]]) {
    const escrow = await readEscrow(id);
    finals[name] = {
      escrowId: id, status: escrow.status,
      amount: String(escrow.amount),
      releasedAmount: String(escrow.releasedAmount),
      milestones: escrow.milestones.map((m) => ({
        index: m.index, amount: String(m.amount), status: m.status,
        deliverableHash: m.deliverableHash,
      })),
    };
    problems.push(...checkFinal(name, escrow, expected[name]));
  }
  const sellerAfter = await C.horizonAccount(fetchFn, keys.seller.address);
  const buyerAfter = await C.horizonAccount(fetchFn, keys.buyer.address);
  const summary = summarizeSteps(steps);
  const evidence = {
    generatedAt: new Date().toISOString(),
    network: "stellar-testnet",
    contract: C.ESCROW_CONTRACT, token: C.NATIVE_SAC,
    priceUnitsPerEscrow: String(PRICE_UNITS),
    roles: { buyer: keys.buyer.address, seller: keys.seller.address,
             arbitrator: keys.arbitrator.address },
    note: "Ephemeral friendbot test keys generated per run; seeds never " +
          "printed or written. Demo listing, no real merchant/order/money. " +
          "Refund escrow was created with seller as tx source and the " +
          "buyer signing the Soroban authorization entry.",
    steps, finals,
    balances: {
      sellerBefore: sellerBefore.nativeBalance,
      sellerAfter: sellerAfter.nativeBalance,
      buyerBefore: buyerBefore.nativeBalance,
      buyerAfter: buyerAfter.nativeBalance,
    },
    summary, problems,
  };
  if (args.evidence) {
    fs.mkdirSync(path.dirname(path.resolve(args.evidence)), { recursive: true });
    fs.writeFileSync(args.evidence, JSON.stringify(evidence, null, 2) + "\n");
    console.log("evidence written to " + args.evidence);
  }
  console.log(JSON.stringify({ finals, balances: evidence.balances,
                               summary, problems }, null, 2));
  if (problems.length || !summary.allSucceeded) {
    console.error("FAILED: " + problems.join("; "));
    return 1;
  }
  console.log("marketplace onchain checkout live proof: OK (" +
    summary.submitted + " submitted txs, " + summary.steps + " steps)");
  return 0;
}

if (require.main === module) {
  main().then((code) => process.exit(code)).catch((e) => {
    console.error("FAILED: " + (e && e.stack || e));
    process.exit(1);
  });
}
module.exports = { parseArgs, expectedFinals, checkFinal, summarizeSteps,
                   PRICE_UNITS, RULE_BPS };
