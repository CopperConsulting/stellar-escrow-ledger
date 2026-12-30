#!/usr/bin/env python3
"""End-to-end carrier signer tests: signed (mock) carrier webhook ->
stage gate -> mock oracle Ed25519 signer -> verifiable signed
attestation, plus signer-exception / retry / replay semantics.
Offline, mock payloads and mock key only; nothing submitted.
Run: python3 -m unittest discover -s demo -p 'test_carrier_signer.py' -v"""
import hashlib
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from carrier_adapter import (  # noqa: E402
    MOCK_SECRETS, WebhookReceiver, WebhookRejected, mock_webhook)
from carrier_signer import (  # noqa: E402
    CarrierAttestationService, DuplicateAttestationError,
    FailingMockSigner, FlakyMockSigner, InvalidSignerOutputError,
    MockOracleSigner, NonceReplayError, SignerUnavailableError,
    ed25519_public_key, ed25519_sign, ed25519_verify, mock_service)

CONTRACT = "CAAIMBF7JSFEWLYKRAWGWB6ORLNNMD5HHCXZJQEJ2GNNGAAQRXAYJXIB"
BASE = 1_767_000_000


class CountingSigner:
    def __init__(self, delegate=None):
        self.delegate = delegate or MockOracleSigner()
        self.calls = 0

    def __call__(self, payload):
        self.calls += 1
        return self.delegate(payload)


def signed_payload(carrier, payload, ts=BASE):
    raw = json.dumps(payload, sort_keys=True).encode()
    return raw, WebhookReceiver.sign(MOCK_SECRETS[carrier], ts, raw), ts


def deliver(service, carrier="ups", tracking="MOCK-1", nonce=1, step=3,
            stage="delivered", milestone=1, escrow_id=7):
    raw, sig, ts = mock_webhook(carrier, step, tracking, BASE)
    return service.handle(carrier, raw, sig, ts, escrow_id=escrow_id,
                          milestone=milestone, stage=stage, nonce=nonce,
                          now=ts)


class Ed25519MockSigner(unittest.TestCase):
    def test_rfc8032_test_vector_sign_and_verify(self):
        seed = bytes.fromhex(
            "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
        pub = ed25519_public_key(seed)
        self.assertEqual(pub.hex(),
                         "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af"
                         "021a68f707511a")
        sig = ed25519_sign(seed, b"")
        self.assertEqual(sig.hex(),
                         "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d87"
                         "3e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5"
                         "f0595bbe24655141438e7a100b")
        self.assertTrue(ed25519_verify(pub, b"", sig))

    def test_verify_rejects_tamper_wrong_key_and_malformed(self):
        oracle = MockOracleSigner()
        sig = oracle(b"payload")
        self.assertTrue(ed25519_verify(oracle.public_key, b"payload", sig))
        self.assertFalse(ed25519_verify(oracle.public_key, b"payloae", sig))
        other = MockOracleSigner(hashlib.sha256(b"other-mock").digest())
        self.assertFalse(ed25519_verify(other.public_key, b"payload", sig))
        self.assertFalse(ed25519_verify(oracle.public_key, b"payload",
                                        sig[:63]))
        self.assertFalse(ed25519_verify(b"\x00" * 31, b"payload", sig))
        # S >= group order must not verify (malleability guard).
        forged = sig[:32] + (2 ** 253).to_bytes(32, "little")
        self.assertFalse(ed25519_verify(oracle.public_key, b"payload", forged))
        flipped = bytes([sig[0] ^ 1]) + sig[1:]
        self.assertFalse(ed25519_verify(oracle.public_key, b"payload", flipped))

    def test_mock_signer_deterministic_and_seed_validated(self):
        oracle = MockOracleSigner()
        self.assertEqual(len(oracle.public_key), 32)
        self.assertEqual(oracle(b"a"), oracle(b"a"))  # Ed25519 deterministic
        self.assertNotEqual(oracle(b"a"), oracle(b"b"))
        with self.assertRaises(ValueError):
            MockOracleSigner(b"short")
        with self.assertRaises(ValueError):
            oracle(b"")


class EndToEnd(unittest.TestCase):
    def test_all_carriers_signed_webhook_to_signed_attestation(self):
        for carrier in ("ups", "fedex", "usps", "dhl"):
            signer = CountingSigner()
            service = mock_service(signer=signer, contract_id=CONTRACT)
            tracking = f"MOCK-{carrier.upper()}-0001"
            signed = deliver(service, carrier, tracking, nonce=1)
            self.assertEqual(signer.calls, 1, carrier)
            self.assertTrue(signed.verify(), carrier)
            # Payload independently rebuilt from the contract layout.
            want = (b"stellar-escrow:delivery-attestation:v1"
                    + CONTRACT.encode() + (7).to_bytes(8, "big")
                    + (1).to_bytes(4, "big")
                    + hashlib.sha256(f"{carrier}:{tracking}".encode()).digest()
                    + signed.attestation.occurred_at.to_bytes(8, "big")
                    + (1).to_bytes(8, "big"))
            self.assertEqual(signed.attestation.payload(), want, carrier)
            invoke = signed.invoke()
            self.assertIn("attest_delivery", invoke)
            self.assertIn(signed.signature_hex, invoke)
            self.assertIn(signed.attestation.tracking_hash_hex, invoke)
            evidence = signed.evidence()
            self.assertTrue(evidence["mock"])
            self.assertEqual(evidence["signature"], signed.signature_hex)
            self.assertNotIn(tracking, json.dumps(evidence))  # stays off-chain
            json.dumps(evidence)  # serializable

    def test_shipped_then_delivered_same_escrow_nonce_increases(self):
        service = mock_service(contract_id=CONTRACT)
        shipped = deliver(service, step=1, stage="shipped", milestone=0,
                          nonce=1)
        delivered = deliver(service, step=3, stage="delivered", milestone=1,
                            nonce=2)
        self.assertTrue(shipped.verify() and delivered.verify())
        self.assertNotEqual(shipped.signature, delivered.signature)
        self.assertEqual(service.pending_count, 0)


class WebhookAndStageExceptions(unittest.TestCase):
    def test_bad_hmac_and_stale_never_reach_signer(self):
        signer = CountingSigner()
        service = mock_service(signer=signer, contract_id=CONTRACT)
        raw, sig, ts = mock_webhook("ups", 3, "MOCK-1", BASE)
        with self.assertRaises(WebhookRejected):
            service.handle("ups", raw, "sha256=" + "0" * 64, ts,
                           escrow_id=7, milestone=1, stage="delivered",
                           nonce=1, now=ts)
        with self.assertRaises(WebhookRejected):  # replay window
            service.handle("ups", raw, sig, ts, escrow_id=7, milestone=1,
                           stage="delivered", nonce=1, now=ts + 301)
        self.assertEqual(signer.calls, 0)
        self.assertEqual(service.pending_count, 0)

    def test_exception_status_each_carrier_never_signs(self):
        cases = [
            ("ups", {"statusType": "X"}),
            ("fedex", {"derivedStatusCode": "DE"}),
            ("usps", {"status": "Undelivered - Return to Sender"}),
            ("dhl", {"statusCode": "failure"}),
        ]
        for carrier, fields in cases:
            signer = CountingSigner()
            service = mock_service(signer=signer, contract_id=CONTRACT)
            payload = {"eventId": "exc-1", "trackingNumber": "MOCK-1",
                       "occurredAt": BASE, **fields}
            raw, sig, ts = signed_payload(carrier, payload)
            with self.assertRaises(ValueError, msg=carrier):
                service.handle(carrier, raw, sig, ts, escrow_id=7,
                               milestone=1, stage="delivered", nonce=1, now=ts)
            self.assertEqual(signer.calls, 0, carrier)

    def test_underpowered_event_refused_then_delivered_still_signs(self):
        signer = CountingSigner()
        service = mock_service(signer=signer, contract_id=CONTRACT)
        with self.assertRaises(ValueError):  # in-transit != delivered
            deliver(service, step=1, stage="delivered", nonce=1)
        self.assertEqual(signer.calls, 0)
        signed = deliver(service, step=3, stage="delivered", nonce=1)
        self.assertTrue(signed.verify())
        self.assertEqual(signer.calls, 1)

    def test_missing_contract_id_refused_before_signing(self):
        signer = CountingSigner()
        service = mock_service(signer=signer, contract_id="")
        with self.assertRaises(ValueError):
            deliver(service)
        self.assertEqual(signer.calls, 0)


class SignerExceptionsAndRetry(unittest.TestCase):
    def test_signer_raises_pending_then_redelivery_retries_same_nonce(self):
        oracle = MockOracleSigner()
        flaky = FlakyMockSigner(oracle, fail_times=1)
        service = mock_service(signer=flaky, contract_id=CONTRACT)
        raw, sig, ts = mock_webhook("fedex", 3, "MOCK-1", BASE)
        with self.assertRaises(SignerUnavailableError) as ctx:
            service.handle("fedex", raw, sig, ts, escrow_id=7, milestone=1,
                           stage="delivered", nonce=5, now=ts)
        self.assertIsInstance(ctx.exception.__cause__, RuntimeError)
        self.assertEqual(service.pending_count, 1)
        # Carrier redelivers the identical signed webhook (duplicate at
        # the receiver): pending attestation retries, nonce not burned.
        signed = service.handle("fedex", raw, sig, ts, escrow_id=7,
                                milestone=1, stage="delivered", nonce=5,
                                now=ts)
        self.assertTrue(signed.verify())
        self.assertEqual(signed.attestation.nonce, 5)
        self.assertEqual(service.pending_count, 0)
        # Third redelivery: already signed, signer not called again.
        with self.assertRaises(DuplicateAttestationError):
            service.handle("fedex", raw, sig, ts, escrow_id=7, milestone=1,
                           stage="delivered", nonce=5, now=ts)
        self.assertEqual(flaky.calls, 2)

    def test_invalid_signer_output_pending_and_recoverable(self):
        for bad in (b"short", "ab" * 32, None, 64):
            service = mock_service(signer=lambda payload, b=bad: b,
                                   contract_id=CONTRACT)
            raw, sig, ts = mock_webhook("ups", 3, "MOCK-1", BASE)
            with self.assertRaises(InvalidSignerOutputError, msg=repr(bad)):
                service.handle("ups", raw, sig, ts, escrow_id=7, milestone=1,
                               stage="delivered", nonce=1, now=ts)
            self.assertEqual(service.pending_count, 1, repr(bad))
            service.signer = MockOracleSigner()  # signer service fixed
            signed = service.handle("ups", raw, sig, ts, escrow_id=7,
                                    milestone=1, stage="delivered", nonce=1,
                                    now=ts)
            self.assertTrue(signed.verify(), repr(bad))

    def test_pending_retry_binding_mismatch_refused(self):
        service = mock_service(signer=FailingMockSigner(),
                               contract_id=CONTRACT)
        raw, sig, ts = mock_webhook("dhl", 3, "MOCK-1", BASE)
        with self.assertRaises(SignerUnavailableError):
            service.handle("dhl", raw, sig, ts, escrow_id=7, milestone=1,
                           stage="delivered", nonce=1, now=ts)
        service.signer = CountingSigner()
        with self.assertRaises(ValueError):  # different milestone binding
            service.handle("dhl", raw, sig, ts, escrow_id=7, milestone=2,
                           stage="delivered", nonce=1, now=ts)
        self.assertEqual(service.signer.calls, 0)
        self.assertEqual(service.pending_count, 1)  # still retryable
        signed = service.handle("dhl", raw, sig, ts, escrow_id=7,
                                milestone=1, stage="delivered", nonce=1,
                                now=ts)
        self.assertTrue(signed.verify())

    def test_duplicate_after_success_never_resigns(self):
        signer = CountingSigner()
        service = mock_service(signer=signer, contract_id=CONTRACT)
        deliver(service, nonce=1)
        with self.assertRaises(DuplicateAttestationError):
            deliver(service, nonce=2)
        self.assertEqual(signer.calls, 1)


class NonceGate(unittest.TestCase):
    def test_nonce_replay_refused_before_signer(self):
        signer = CountingSigner()
        service = mock_service(signer=signer, contract_id=CONTRACT)
        deliver(service, tracking="MOCK-1", nonce=5)
        for replay in (5, 4):  # fresh event, then redelivery, both refused
            with self.assertRaises(NonceReplayError):
                deliver(service, tracking="MOCK-2", nonce=replay)
        self.assertEqual(signer.calls, 1)  # replays never reached signer
        self.assertEqual(service.pending_count, 1)  # not consumed unsigned
        # Redelivery with a corrected higher nonce recovers the event.
        signed = deliver(service, tracking="MOCK-2", nonce=6)
        self.assertTrue(signed.verify())
        self.assertEqual(signed.attestation.nonce, 6)
        self.assertEqual(service.pending_count, 0)
        # A different escrow has its own nonce sequence.
        other = deliver(service, tracking="MOCK-4", nonce=1, escrow_id=8)
        self.assertTrue(other.verify())

    def test_pending_nonce_overtaken_by_later_commit(self):
        oracle = MockOracleSigner()
        flaky = FlakyMockSigner(oracle, fail_times=1)
        service = mock_service(signer=flaky, contract_id=CONTRACT)
        raw, sig, ts = mock_webhook("ups", 3, "MOCK-1", BASE)
        with self.assertRaises(SignerUnavailableError):
            service.handle("ups", raw, sig, ts, escrow_id=7, milestone=1,
                           stage="delivered", nonce=1, now=ts)
        deliver(service, tracking="MOCK-2", nonce=2)  # commits past pending
        with self.assertRaises(NonceReplayError):
            service.handle("ups", raw, sig, ts, escrow_id=7, milestone=1,
                           stage="delivered", nonce=1, now=ts)
        self.assertEqual(service.pending_count, 1)  # kept for correction
        signed = service.handle("ups", raw, sig, ts, escrow_id=7,
                                milestone=1, stage="delivered", nonce=3,
                                now=ts)
        self.assertTrue(signed.verify())
        self.assertEqual(signed.attestation.nonce, 3)
        self.assertEqual(service.pending_count, 0)


if __name__ == "__main__":
    unittest.main()
