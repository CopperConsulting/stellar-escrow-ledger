#!/usr/bin/env python3
"""Run all Python tests (229) plus the Node suites (134).

Python: frontend 58 + IPFS 18 + IPFS-full 33 + backup 39 + carrier
11+15 + marketplace 19 + facilitator 20 + x402-demo 5 +
smart-account-live 11 = 229. Node: app 36 + checkout 21 + app-shell
13 + backup 12 + helia 12 + x402-selfhost 40 = 134. Together with
Rust (139 escrow + 8 smart-account + 12 ZK prover) = 522 total.

Before running, honest-scope checks fail closed if the docs drift from
the code: test-count breakdown, 22 typed errors, live labels for
smart-account/attestation, pinned/IPNS IPFS label,
local-only labels for facilitator/carrier/marketplace,
deployed-contracts-are-not-current-source, HOSTING file present, exact
frontend API signatures, and no decorative Vue/CDN mount.

Invocation: python3 scripts/run_python_tests.py  (any cwd)
Fail mode: exit 1 on any scope drift, count mismatch, or test failure.
Disable/rollback: delete this file; suites still run individually.
Negative control: change "522", restore a stale label (e.g. "auth
unexercised"), or remove a local-only label in
README.md and this runner exits 1 before running tests.
"""
import importlib.util
import os
import pathlib
import re
import subprocess
import sys
import unittest

sys.dont_write_bytecode = True
ROOT = pathlib.Path(__file__).resolve().parent.parent
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))

EXPECTED = {"frontend": 58, "ipfs": 18, "ipfs_full": 33,
            "backup": 39, "marketplace": 19, "facilitator": 20,
            "carrier": 11, "carrier_signer": 15, "x402_demo": 5,
            "smart_account_live": 11}
BREAKDOWN = "139 escrow + 8 smart-account + 12 ZK prover + 229 Python + 134 Node"
NODE_SUITES = ["tests/frontend/app.test.cjs",
               "tests/frontend/checkout.test.cjs",
               "frontend/app/test/checkout-math.test.mjs",
               "frontend/app/test/escrow-sim.test.mjs",
               "frontend/app/test/helia-parity.test.mjs",
               "frontend/app/test/surface-audit.test.mjs",
               "frontend/backup/test/backup.test.mjs",
               "frontend/helia/test/peers.test.mjs",
               "frontend/helia/test/helia-escrow.test.mjs",
               "demo/x402-facilitator/selfhost/selfhost.test.mjs",
               "demo/x402-facilitator/selfhost/monitor.test.mjs"]
EXPECTED_JS = 134
DEPLOYED = ["CBOJUYK3TVM2TRALRX6Z32IARENUMWYCLKTXXIGATYRTJF36PL3GFQZ2",
            "CCB75GBUWBMR2A374V5BY47QH374CTPAHTXFCLQRTZRY4UMDVIY44HEM"]


def scope_checks():
    readme = (ROOT / "README.md").read_text()
    submission = (ROOT / "SUBMISSION-DRAFT.md").read_text()
    page = (ROOT / "docs/index.html").read_text()
    lib = (ROOT / "contracts/escrow/src/lib.rs").read_text()
    errors = re.findall(r"^\s{4}(\w+) = (\d+),", lib, re.M)
    assert len(errors) == 22 and errors[-1] == ("AttestationRequired", "22"), errors
    for name, raw in [("README", readme), ("SUBMISSION", submission),
                      ("docs/index.html", page)]:
        text = " ".join(raw.split())
        assert re.search(r"\b522\b", text), name
        for stale in ["auth unexercised", "not yet exercised",
                      "deployment-only", "stale/unpinned", "pin stale",
                      "not pinned yet", "pin location unconfirmed", "pin unconfirmed"]:
            assert stale not in text.lower(), (name, stale)
        for live in ["0cab154cd3be0f1231d921d3178ff2f286d7bc5bdfccf84c80aa558a89690504",
                     "58e9a1e3870a5db15f6294ba5920c79755ae903eb3bea016ef498315545a0205",
                     "pinned", "IPNS", "Vue 3"]:
            assert live.lower() in text.lower(), (name, live)
        for cid in DEPLOYED: assert cid in text, (name, cid)
        assert "local-only" in text.lower(), name
        assert "zero on-chain proof" in text, name
        assert "not the current source" in text, name
        assert "37" in text and "Horizon" in text, name
        for lane in ["attestation", "smart-account", "facilitator",
                     "carrier", "marketplace", "IPFS"]:
            assert lane.lower() in text.lower(), (name, lane)
    norm=lambda s:" ".join(s.split())
    assert BREAKDOWN in norm(readme) and BREAKDOWN in norm(submission), "breakdown drift"
    for frag in ["139 escrow", "8 smart-account", "12 ZK prover",
                 "229 Python", "134 Node"]:
        assert frag in page, frag
    assert "Typed errors (22)" in readme and "typed errors (22)" in submission
    assert "22 typed errors" in page and "AttestationRequired" in page
    assert (ROOT / "HOSTING-DEC29.md").exists(), "HOSTING-DEC29.md missing"
    # Exact API signatures on the judge page (match contracts/escrow).
    for sig in ["dispute(id, caller)", "rule(id, caller, freelancer_bps)",
                "approve_milestone(id, milestone)",
                "claim_with_zk_proof(id, milestone, proof_a, proof_b, proof_c)",
                "attest_delivery(id, milestone, tracking_hash, attested_at, nonce, signature)"]:
        assert sig in page, sig
    # Judge page itself stays framework-free: Vue is the separate
    # docs/app/ explorer (vendored, no CDN); no CDN/mount on this page.
    assert "unpkg" not in page and 'href="app/"' in page, "Vue app link/CDN"
    assert not re.search(r'<script[^>]+src="http', page), "external script"
    print("honest-scope checks: OK (522 breakdown, 22 errors, live "
          "smart-account/attestation + pinned/IPNS IPFS labels, "
          "local-only labels, deployed != current source, HOSTING, API)")


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def run_plain(name, path):
    mod = load(name, path)
    tests = [(k, v) for k, v in sorted(vars(mod).items())
             if k.startswith("test_") and callable(v)]
    for test_name, fn in tests:
        fn()
    return len(tests)


def run_unittest(name, path, extra_path=None):
    if extra_path:
        sys.path.insert(0, str(ROOT / extra_path))
    mod = load(name, path)
    suite = unittest.defaultTestLoader.loadTestsFromModule(mod)
    result = unittest.TextTestRunner(verbosity=0).run(suite)
    assert result.wasSuccessful(), name
    return result.testsRun


def run_node_frontend():
    """Run all Node suites; count parsed from node --test TAP-ish
    summary, fail closed on nonzero exit or count drift."""
    proc = subprocess.run(
        ["node", "--test", *NODE_SUITES],
        cwd=ROOT, capture_output=True, text=True)
    out = proc.stdout + proc.stderr
    m = re.search(r"pass (\d+)", out)
    assert proc.returncode == 0 and m, out[-3000:]
    count = int(m.group(1))
    assert count == EXPECTED_JS, (count, EXPECTED_JS)
    return count


def main():
    scope_checks()
    counts = {
        "frontend": run_plain("test_frontend", "tests/test_frontend.py"),
        "ipfs": run_plain("test_ipfs", "tests/test_ipfs.py"),
        "ipfs_full": run_plain("test_ipfs_full", "tests/test_ipfs_full.py"),
        "backup": run_unittest("test_backup", "demo/test_backup.py", "demo"),
        "carrier_signer": run_unittest(
            "test_carrier_signer", "demo/test_carrier_signer.py", "demo"),
        "marketplace": run_unittest(
            "test_checkout", "demo/marketplace/test_checkout.py",
            "demo/marketplace"),
        "facilitator": run_unittest(
            "test_facilitator", "demo/x402-facilitator/tests/test_facilitator.py"),
        "carrier": run_unittest(
            "test_carrier_adapter", "demo/test_carrier_adapter.py", "demo"),
        "x402_demo": run_unittest(
            "test_x402_demo", "demo/test_x402_demo.py", "demo"),
        "smart_account_live": run_unittest(
            "test_smart_account_live", "tests/test_smart_account_live.py"),
    }
    assert counts == EXPECTED, (counts, EXPECTED)
    total = sum(counts.values())
    js = run_node_frontend()
    print(f"python tests: {counts} = {total} passed; "
          f"node tests: {js} passed "
          f"(522 total with 139 escrow + 8 smart-account + 12 ZK prover)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
