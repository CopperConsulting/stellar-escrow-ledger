#!/usr/bin/env python3
"""Run all Python tests (142) plus the Node frontend suite (36).

Suites: frontend page 58 + IPFS 18 (plain test_* functions) +
marketplace 19 + facilitator 20 + carrier 11 + x402-demo 5 +
smart-account-live 11 (unittest; offline checks of the recorded live
run) + frontend app 36 (node --test, tests/frontend/app.test.cjs; 94
frontend total). Together with the Rust suites (139 escrow + 8
smart-account + 12 ZK prover) that is 337 tests total.

Before running, honest-scope checks fail closed if the docs drift from
the code: test-count breakdown, 22 typed errors, live labels for
smart-account/attestation, gateway-verified/pin-unconfirmed IPFS label,
local-only labels for facilitator/carrier/marketplace,
deployed-contracts-are-not-current-source, HOSTING file present, exact
frontend API signatures, and no decorative Vue/CDN mount.

Invocation: python3 scripts/run_python_tests.py  (any cwd)
Fail mode: exit 1 on any scope drift, count mismatch, or test failure.
Disable/rollback: delete this file; suites still run individually.
Negative control: change "337", restore a stale label (e.g. "auth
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

EXPECTED = {"frontend": 58, "ipfs": 18, "marketplace": 19,
            "facilitator": 20, "carrier": 11, "x402_demo": 5,
            "smart_account_live": 11}
BREAKDOWN = "139 escrow + 8 smart-account + 12 ZK prover + 94 frontend + 18 IPFS + 19 marketplace + 20 facilitator + 11 carrier + 5 x402-demo + 11 smart-account-live"
EXPECTED_JS_FRONTEND = 36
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
        assert re.search(r"\b337\b", text) and not re.search(r"\b326\b", text), name  # \b: hashes contain 326
        for stale in ["auth unexercised", "not yet exercised",
                      "deployment-only", "stale/unpinned", "pin stale",
                      "not pinned yet"]:
            assert stale not in text.lower(), (name, stale)
        for live in ["0cab154cd3be0f1231d921d3178ff2f286d7bc5bdfccf84c80aa558a89690504",
                     "58e9a1e3870a5db15f6294ba5920c79755ae903eb3bea016ef498315545a0205",
                     "gateway-verified", "pin location", "unconfirmed",
                     "Vue 3"]:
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
                 "94 frontend", "18 IPFS", "19 marketplace", "20 facilitator",
                 "11 carrier", "5 x402-demo", "11 smart-account-live"]:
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
    print("honest-scope checks: OK (337 breakdown, 22 errors, live "
          "smart-account/attestation + gateway-verified IPFS labels, "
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
    """Run the Vue live-app suite; count parsed from node --test TAP-ish
    summary, fail closed on nonzero exit or count drift."""
    proc = subprocess.run(
        ["node", "--test", "tests/frontend/app.test.cjs"],
        cwd=ROOT, capture_output=True, text=True)
    out = proc.stdout + proc.stderr
    m = re.search(r"pass (\d+)", out)
    assert proc.returncode == 0 and m, out[-3000:]
    count = int(m.group(1))
    assert count == EXPECTED_JS_FRONTEND, (count, EXPECTED_JS_FRONTEND)
    return count


def main():
    scope_checks()
    counts = {
        "frontend": run_plain("test_frontend", "tests/test_frontend.py"),
        "ipfs": run_plain("test_ipfs", "tests/test_ipfs.py"),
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
          f"node frontend tests: {js} passed "
          f"(337 total with 139 escrow + 8 smart-account + 12 ZK prover)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
