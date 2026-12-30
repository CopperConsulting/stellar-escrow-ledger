/* Marketplace onchain checkout — Vue UI over checkout.js core.
 * Freighter signs for whichever role it is assigned to; ephemeral
 * test keys (in memory only, friendbot-funded) sign the other roles.
 * Every write is simulate -> assemble -> sign -> submit -> poll via
 * CheckoutCore.invokeContract; the contract guards decide, and
 * nextActions() mirrors them so doomed buttons are not offered. */
(function (global) {
  "use strict";
  if (typeof document === "undefined" || !global.Vue || !global.CheckoutCore) return;
  var C = global.CheckoutCore;
  var fetchFn = global.fetch.bind(global);
  var ROLES = ["buyer", "seller", "arbitrator"];
  var ROLE_LABEL = { buyer: "Buyer (client)", seller: "Seller (freelancer)",
                     arbitrator: "Arbitrator" };

  global.Vue.createApp({
    data: function () {
      return {
        roles: {
          buyer: { address: "", keypair: null },
          seller: { address: "", keypair: null },
          arbitrator: { address: "", keypair: null }
        },
        freighterAddress: "", freighterRole: "buyer",
        freighterDetected: !!C.freighterApi(global),
        contractId: C.ESCROW_CONTRACT, token: C.NATIVE_SAC,
        price: "3", challengeSecs: 60, refundSecs: 120,
        escrowId: "", escrow: null, ledgerTime: 0, latestLedger: null,
        evidence: ["tracking: carrier scan, parcel handed over (demo)",
                   "delivery confirmation + photo hash (demo)",
                   "buyer inspection passed (demo)"],
        sellerBps: 7000,
        busy: "", error: "", status: "Connect Freighter or generate test keys to begin.",
        log: [], showSecrets: false
      };
    },
    computed: {
      priceUnits: function () {
        try { return C.parseUnits(this.price); } catch (e) { return null; }
      },
      milestoneAmounts: function () {
        if (!this.priceUnits) return [];
        try { return C.splitMilestones(this.priceUnits); } catch (e) { return []; }
      },
      validation: function () {
        return C.validateCheckout({
          buyer: this.roles.buyer.address, seller: this.roles.seller.address,
          arbitrator: this.roles.arbitrator.address,
          contractId: this.contractId, token: this.token,
          priceUnits: this.priceUnits || 0n,
          refundAfter: this.ledgerTime + Number(this.refundSecs),
          challengeWindow: Number(this.challengeSecs)
        });
      },
      actionsByRole: function () {
        var out = {};
        ROLES.forEach(function (role) {
          out[role] = C.nextActions(this.escrow, role, this.ledgerTime || 0);
        }.bind(this));
        return out;
      },
      split: function () {
        if (!this.escrow) return null;
        return C.splitPreview(this.escrow.lockedAmount, Number(this.sellerBps));
      },
      progress: function () {
        if (!this.escrow || this.escrow.amount === 0n) return 0;
        return Math.min(100, Number(this.escrow.releasedAmount * 10000n /
                                     this.escrow.amount) / 100);
      }
    },
    methods: {
      fmt: function (v) { return C.formatUnits(v); },
      short: function (a) { return a ? C.truncateMiddle(a, 8, 6) : "—"; },
      addrUrl: function (a) { return C.explorerAddress(a); },
      roleLabel: function (r) { return ROLE_LABEL[r]; },
      signerKind: function (role) {
        var r = this.roles[role];
        if (r.keypair && r.keypair.address === r.address) return "test key (in memory)";
        if (this.freighterAddress && this.freighterAddress === r.address)
          return "Freighter";
        return r.address ? "external — cannot sign here" : "not set";
      },
      signerFor: function (role) {
        var r = this.roles[role];
        if (r.keypair && r.keypair.address === r.address) return C.testKeySigner(r.keypair);
        var api = C.freighterApi(global);
        if (api && this.freighterAddress && this.freighterAddress === r.address)
          return C.freighterSigner(api, r.address);
        throw new Error(ROLE_LABEL[role] + " cannot sign here: generate test keys " +
          "or connect Freighter as that role (address " + (r.address || "unset") + ")");
      },
      run: function (label, fn) {
        this.busy = label; this.error = "";
        var self = this;
        return Promise.resolve().then(fn).then(function (r) {
          self.busy = ""; return r;
        }).catch(function (e) {
          self.busy = "";
          self.error = (e && e.message) || String(e);
          self.status = label + " failed.";
          throw e;
        });
      },
      connectFreighter: function () {
        var self = this;
        return this.run("Connecting Freighter", function () {
          var api = C.freighterApi(global);
          return C.freighterConnect(api).then(function (address) {
            return C.freighterNetwork(api).then(function (net) {
              C.assertTestnetNetwork(net);
              self.freighterAddress = address;
              self.roles[self.freighterRole].address = address;
              self.roles[self.freighterRole].keypair = null;
              self.status = "Freighter connected as " + ROLE_LABEL[self.freighterRole] +
                " on testnet: " + self.short(address);
            });
          });
        }).catch(function () {});
      },
      generateKeys: function () {
        var self = this;
        return this.run("Generating + funding test keys", function () {
          var keys = C.generateRoleKeys();
          ROLES.forEach(function (role) {
            /* Keep a Freighter-assigned role; test keys fill the rest. */
            if (self.freighterAddress &&
                self.roles[role].address === self.freighterAddress) return;
            self.roles[role].keypair = keys[role];
            self.roles[role].address = keys[role].address;
          });
          return Promise.all(ROLES.filter(function (role) {
            return self.roles[role].keypair;
          }).map(function (role) {
            return C.friendbotFund(fetchFn, self.roles[role].address);
          })).then(function () {
            self.status = "Ephemeral test keys generated and friendbot-funded " +
              "(testnet only, held in memory — reload loses them).";
          });
        }).catch(function () {});
      },
      refreshLedger: function () {
        var self = this;
        return C.getLatestLedger(fetchFn).then(function (l) {
          self.ledgerTime = l.closeTime; self.latestLedger = l.sequence;
          return l;
        });
      },
      invoke: function (role, call, label) {
        var self = this;
        var signer = this.signerFor(role);
        return C.invokeContract(fetchFn, {
          source: signer.address, contractId: this.contractId,
          fn: call.fn, args: call.args
        }, signer).then(function (r) {
          self.log.unshift({ label: label, hash: r.hash, url: r.explorerUrl,
                             ledger: r.ledger, fee: r.fee });
          self.status = label + " confirmed in ledger " + r.ledger + ".";
          return r;
        });
      },
      createEscrow: function () {
        var self = this;
        return this.run("Funding escrow", function () {
          if (!self.validation.ok)
            throw new Error(self.validation.errors.join("; "));
          return self.refreshLedger().then(function (l) {
            var call = C.createMilestoneCall({
              buyer: self.roles.buyer.address, seller: self.roles.seller.address,
              arbitrator: self.roles.arbitrator.address, token: self.token,
              milestoneAmounts: self.milestoneAmounts, releaseAfter: 0,
              refundAfter: l.closeTime + Number(self.refundSecs),
              challengeWindow: Number(self.challengeSecs)
            });
            return self.invoke("buyer", call, "Escrow created & funded");
          }).then(function (r) {
            self.escrowId = String(r.retval);
            return self.loadEscrow();
          });
        }).catch(function () {});
      },
      loadEscrow: function () {
        var self = this;
        if (!/^\d+$/.test(String(this.escrowId).trim())) {
          this.error = "Escrow id must be a whole number."; return Promise.resolve();
        }
        var source = this.roles.buyer.address;
        if (!C.isAccountId(source)) {
          this.error = "Set the buyer address first (reads simulate from it).";
          return Promise.resolve();
        }
        return this.run("Reading escrow", function () {
          return self.refreshLedger().then(function () {
            return C.readContract(fetchFn, {
              source: source, contractId: self.contractId,
              fn: "get", args: C.getEscrowCall(self.escrowId).args
            });
          }).then(function (val) {
            self.escrow = C.normalizeEscrow(val);
            self.status = "Escrow " + self.escrowId + " is " + self.escrow.status +
              " at ledger " + self.latestLedger + ".";
          });
        }).catch(function () {});
      },
      act: function (role, action, milestone) {
        var self = this, id = this.escrowId, call, label;
        if (action === "deliver") {
          call = C.deliverMilestoneCall(id, milestone,
            C.evidenceHash(this.evidence[milestone] || ("milestone " + milestone)));
          label = "Seller delivered milestone " + milestone + " (evidence hash on-chain)";
        } else if (action === "approve") {
          call = C.approveMilestoneCall(id, milestone);
          label = "Buyer approved milestone " + milestone + " (partial release)";
        } else if (action === "claim") {
          call = C.claimMilestoneCall(id, milestone);
          label = "Seller claimed milestone " + milestone + " (challenge window passed)";
        } else if (action === "dispute") {
          call = C.disputeCall(id, this.roles[role].address);
          label = ROLE_LABEL[role] + " disputed — unreleased balance locked";
        } else if (action === "rule") {
          call = C.ruleCall(id, this.roles.arbitrator.address, Number(this.sellerBps));
          label = "Arbitrator ruled " + this.sellerBps + " bps to seller";
        } else if (action === "refund") {
          call = C.refundCall(id);
          label = "Buyer refunded still-locked balance";
        } else { this.error = "unknown action " + action; return; }
        return this.run(label, function () {
          return self.invoke(role, call, label).then(function () {
            return self.loadEscrow();
          });
        }).catch(function () {});
      },
      hasAction: function (role, action, milestone) {
        return this.actionsByRole[role].some(function (a) {
          return a.action === action &&
            (milestone == null || a.milestone === milestone);
        });
      }
    },
    mounted: function () { this.refreshLedger().catch(function () {}); },
    template: [
      '<a class="sr-only focus:not-sr-only focus:absolute focus:bg-panel2 focus:px-3 focus:py-3 focus:z-10" href="#checkout">Skip to checkout</a>',
      '<header class="-mx-4 mb-5 px-5 py-9 bg-[radial-gradient(420px_240px_at_85%_-40px,rgba(94,234,212,0.35),transparent_65%),radial-gradient(380px_260px_at_-60px_110%,rgba(147,197,253,0.28),transparent_65%),linear-gradient(160deg,#0b1530,#070b16_70%)]">',
      '  <p class="text-accent font-bold tracking-[0.12em] uppercase text-xs">Stellar Hacks: Full Orbit · Soroban · Testnet</p>',
      '  <h1 class="text-4xl sm:text-5xl font-extrabold leading-none tracking-tight my-3">Marketplace onchain checkout</h1>',
      '  <p class="text-muted max-w-[62ch]">Fund a real milestone escrow on Stellar testnet — Freighter or ephemeral friendbot test keys — then ship, deliver, approve, claim, dispute, arbitrate, or refund. Every step is a signed Soroban transaction with an explorer link. Demo listing; no real merchant, order, or money.</p>',
      '  <p class="mt-4 flex flex-wrap items-center gap-x-2 min-h-11"><a href="../">← Live escrow explorer</a> · <a href="../../">Judge page</a> · <a href="../../../demo/marketplace/">Local mock checkout</a></p>',
      '</header>',
      '<main id="checkout">',
      '<section class="card" aria-labelledby="product-h">',
      '  <div class="flex gap-3.5 items-start"><div class="shrink-0 w-[72px] h-[72px] rounded-2xl flex items-center justify-center text-3xl font-extrabold text-ink bg-gradient-to-br from-accent to-accent2" aria-hidden="true">S</div><div>',
      '    <h2 class="text-xl font-bold mb-3.5" id="product-h">Demo listing: refurbished laptop (illustrative)</h2>',
      '    <p class="note">Staged 30 / 40 / 30 — shipped, delivered, inspected &amp; accepted. Each stage releases independently; a dispute locks only what is still unreleased.</p>',
      '    <label class="label" for="price">Price (XLM, native SAC)</label>',
      '    <input class="field" id="price" v-model="price" inputmode="decimal" autocomplete="off">',
      '    <p class="text-xl font-extrabold text-accent" v-if="milestoneAmounts.length">{{ milestoneAmounts.map(fmt).join(" + ") }} XLM</p>',
      '    <p class="error-text" role="alert" v-else>Enter a positive price with at most 7 decimals.</p>',
      '  </div></div>',
      '  <div class="grid gap-3 sm:grid-cols-2">',
      '    <div><label class="label" for="challenge">Challenge window (seller claim if buyer silent)</label>',
      '      <select class="field" id="challenge" v-model="challengeSecs"><option value="60">60 seconds (demo)</option><option value="259200">3 days</option></select></div>',
      '    <div><label class="label" for="refund-window">Refund deadline (seller never ships)</label>',
      '      <select class="field" id="refund-window" v-model="refundSecs"><option value="120">2 minutes (demo)</option><option value="1209600">14 days</option></select></div>',
      '  </div>',
      '</section>',
      '<section class="card" aria-labelledby="signers-h">',
      '  <h2 class="text-xl font-bold mb-3.5" id="signers-h">Signers</h2>',
      '  <p class="status" role="status" aria-live="polite">{{ busy ? busy + "…" : status }}</p>',
      '  <p class="error-text" role="alert" v-if="error">{{ error }}</p>',
      '  <div class="flex flex-wrap gap-2.5 items-center mt-2.5">',
      '    <button type="button" class="btn btn-primary" :disabled="!!busy" @click="generateKeys">Generate + fund test keys</button>',
      '    <label class="label" for="freighter-role">Freighter as</label>',
      '    <select class="field w-auto" id="freighter-role" v-model="freighterRole">',
      '      <option value="buyer">Buyer</option><option value="seller">Seller</option><option value="arbitrator">Arbitrator</option>',
      '    </select>',
      '    <button type="button" class="btn" :disabled="!!busy" @click="connectFreighter">Connect Freighter</button>',
      '  </div>',
      '  <p class="note" v-if="!freighterDetected">Freighter extension not detected in this browser — test keys work without it. Freighter must be set to Testnet; this page refuses to sign on any other network.</p>',
      '  <div class="grid gap-3 md:grid-cols-3">',
      '    <div class="border border-line rounded-xl p-3 bg-panel2" v-for="role in [\'buyer\',\'seller\',\'arbitrator\']" :key="role">',
      '      <h3 class="text-lg font-bold mb-1.5">{{ roleLabel(role) }}</h3>',
      '      <label class="label" :for="role + \'-addr\'">Address</label>',
      '      <input class="field" :id="role + \'-addr\'" v-model="roles[role].address" autocomplete="off" spellcheck="false">',
      '      <p class="break-all text-[0.82rem] text-muted"><a v-if="roles[role].address" :href="addrUrl(roles[role].address)" target="_blank" rel="noopener">{{ short(roles[role].address) }} ↗</a></p>',
      '      <p>Signer: <span class="font-bold text-accent">{{ signerKind(role) }}</span></p>',
      '    </div>',
      '  </div>',
      '  <details v-if="roles.buyer.keypair || roles.seller.keypair || roles.arbitrator.keypair">',
      '    <summary>Test-key secrets (testnet only — import into Freighter to reuse)</summary>',
      '    <p class="note">Ephemeral friendbot keys held in memory. Never send mainnet funds to them, never reuse these seeds elsewhere.</p>',
      '    <p class="hash" v-for="role in [\'buyer\',\'seller\',\'arbitrator\']" :key="role" v-if="roles[role].keypair">{{ roleLabel(role) }}: <code>{{ roles[role].keypair.secret }}</code></p>',
      '  </details>',
      '  <label class="label" for="contract">Escrow contract</label>',
      '  <input class="field" id="contract" v-model="contractId" autocomplete="off" spellcheck="false">',
      '  <label class="label" for="token">Token SAC (native XLM default; USDC needs a trustline + balance)</label>',
      '  <input class="field" id="token" v-model="token" autocomplete="off" spellcheck="false">',
      '  <ul class="error-text" v-if="!validation.ok"><li v-for="e in validation.errors" :key="e">{{ e }}</li></ul>',
      '  <div class="flex flex-wrap gap-2.5 items-center mt-2.5"><button type="button" class="btn btn-primary" :disabled="!!busy || !validation.ok" @click="createEscrow">Checkout — fund escrow on testnet</button></div>',
      '</section>',
      '<section class="card" aria-labelledby="escrow-h">',
      '  <h2 class="text-xl font-bold mb-3.5" id="escrow-h">Escrow</h2>',
      '  <form @submit.prevent="loadEscrow" novalidate>',
      '    <label class="label" for="escrow-id">Escrow id</label>',
      '    <div class="flex flex-wrap gap-2.5 items-center mt-2.5"><input class="field flex-1 w-auto" id="escrow-id" v-model="escrowId" inputmode="numeric" autocomplete="off" >',
      '    <button type="submit" class="btn" :disabled="!!busy">Read live state</button></div>',
      '  </form>',
      '  <div v-if="escrow">',
      '    <p class="text-lg"><span class="pill">{{ escrow.status }}</span> ',
      '      <strong>{{ fmt(escrow.releasedAmount) }} / {{ fmt(escrow.amount) }}</strong> released · {{ fmt(escrow.lockedAmount) }} locked</p>',
      '    <div class="h-3 rounded-full bg-panel2 border border-line overflow-hidden my-2.5" role="progressbar" :aria-valuenow="progress" aria-valuemin="0" aria-valuemax="100"><span :style="{width: progress + \'%\'}"></span></div>',
      '    <ol class="list-none p-0 m-0 grid gap-2.5">',
      '      <li v-for="m in escrow.milestones" :key="m.index">',
      '        <div class="flex flex-wrap gap-2.5 items-center justify-between"><strong>Milestone {{ m.index }} — {{ fmt(m.amount) }}</strong><span class="pill">{{ m.status }}</span></div>',
      '        <p class="hash" v-if="m.deliverableHash">evidence sha256 <code>{{ m.deliverableHash }}</code></p>',
      '        <label class="label" :for="\'evidence-\' + m.index" v-if="hasAction(\'seller\',\'deliver\',m.index)">Evidence text (only its SHA-256 goes on-chain)</label>',
      '        <input class="field" :id="\'evidence-\' + m.index" v-model="evidence[m.index]" v-if="hasAction(\'seller\',\'deliver\',m.index)">',
      '        <div class="flex flex-wrap gap-2.5 items-center mt-2.5">',
      '          <button type="button" class="btn" :disabled="!!busy" v-if="hasAction(\'seller\',\'deliver\',m.index)" @click="act(\'seller\',\'deliver\',m.index)">Seller: deliver</button>',
      '          <button type="button" class="btn" :disabled="!!busy" v-if="hasAction(\'buyer\',\'approve\',m.index)" @click="act(\'buyer\',\'approve\',m.index)">Buyer: approve &amp; release</button>',
      '          <button type="button" class="btn" :disabled="!!busy" v-if="hasAction(\'seller\',\'claim\',m.index)" @click="act(\'seller\',\'claim\',m.index)">Seller: claim (window passed)</button>',
      '        </div>',
      '      </li>',
      '    </ol>',
      '    <div class="border border-warn rounded-xl p-3 my-3" v-if="escrow.status === \'Disputed\'">',
      '      <h3 class="text-lg font-bold mt-1 mb-2.5">Disputed — {{ fmt(escrow.lockedAmount) }} locked</h3>',
      '      <label class="label" for="bps">Arbitrator ruling: seller share {{ sellerBps }} bps</label>',
      '      <input class="w-full accent-[#5eead4]" id="bps" type="range" min="0" max="10000" step="100" v-model="sellerBps">',
      '      <p v-if="split">Seller gets {{ fmt(split.seller) }}, buyer refunded {{ fmt(split.buyer) }} (dust to buyer).</p>',
      '      <button type="button" class="btn" :disabled="!!busy" v-if="hasAction(\'arbitrator\',\'rule\')" @click="act(\'arbitrator\',\'rule\')">Arbitrator: rule</button>',
      '    </div>',
      '    <div class="flex flex-wrap gap-2.5 items-center mt-2.5">',
      '      <button type="button" class="btn" :disabled="!!busy" v-if="hasAction(\'buyer\',\'dispute\')" @click="act(\'buyer\',\'dispute\')">Buyer: dispute</button>',
      '      <button type="button" class="btn" :disabled="!!busy" v-if="hasAction(\'seller\',\'dispute\')" @click="act(\'seller\',\'dispute\')">Seller: dispute</button>',
      '      <button type="button" class="btn" :disabled="!!busy" v-if="hasAction(\'buyer\',\'refund\')" @click="act(\'buyer\',\'refund\')">Buyer: refund locked balance</button>',
      '      <button type="button" class="btn" :disabled="!!busy" @click="loadEscrow">Refresh from testnet</button>',
      '    </div>',
      '    <p class="note">Buttons mirror the contract guards at ledger time {{ ledgerTime }}; the contract still decides on-chain. Refund unlocks at {{ escrow.refundAfter }} if nothing is awaiting approval.</p>',
      '  </div>',
      '  <p class="note" v-else>No escrow loaded yet — fund one above or enter an existing id.</p>',
      '</section>',
      '<section class="card" aria-labelledby="log-h" v-if="log.length">',
      '  <h2 class="text-xl font-bold mb-3.5" id="log-h">Transactions</h2>',
      '  <ul class="list-none p-0 m-0 grid gap-2 text-[0.92rem]"><li v-for="entry in log" :key="entry.hash">',
      '    {{ entry.label }} — ledger {{ entry.ledger }}, fee {{ entry.fee }} stroops · ',
      '    <a :href="entry.url" target="_blank" rel="noopener"><code>{{ entry.hash.slice(0,10) }}…</code> ↗</a>',
      '  </li></ul>',
      '</section>',
      '</main>',
      '<footer><p>Stellar Escrow Ledger — Copper Consulting Agency · Stellar testnet only; no mainnet funds, no real merchant/order. ',
      'Contract <code>{{ contractId }}</code>. Test keys are ephemeral and in-memory; Freighter keys never touch this page.</p></footer>'
    ].join("\n")
  }).mount("#app");
})(typeof window !== "undefined" ? window : globalThis);
