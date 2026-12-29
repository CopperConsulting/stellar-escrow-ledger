#!/usr/bin/env python3
"""Carrier adapter tests: status mapping (incl. UNDELIVERED regression),
webhook signature/idempotency/monotonic state, and exact on-chain
attestation payload wiring. Offline, mock payloads only.
Run: python3 -m unittest discover -s demo -p 'test_carrier*.py' -v"""
import hashlib
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from carrier_adapter import (  # noqa: E402
    ADAPTERS, MOCK_SECRETS, NormalizedStatus, WebhookReceiver,
    WebhookRejected, attestation_for, attestation_from_result,
    attestation_payload, mock_webhook, tracking_hash)

CONTRACT = "CAAIMBF7JSFEWLYKRAWGWB6ORLNNMD5HHCXZJQEJ2GNNGAAQRXAYJXIB"
BASE = 1_767_000_000


def receiver():
    return WebhookReceiver(secrets=dict(MOCK_SECRETS))


def signed(carrier, payload, ts=BASE):
    raw = json.dumps(payload, sort_keys=True).encode()
    return raw, WebhookReceiver.sign(MOCK_SECRETS[carrier], ts, raw), ts


class StatusMapping(unittest.TestCase):
    def test_usps_undelivered_never_maps_to_delivered(self):
        usps = ADAPTERS["usps"]
        for text in ("Undelivered", "UNDELIVERED - RETURNED TO SENDER",
                      "Not Delivered", "Undeliverable as Addressed",
                      "Delivery Attempted - No Access",
                      "Attempted Delivery", "Delivery Failed"):
            self.assertEqual(usps.map_status(text),
                             NormalizedStatus.EXCEPTION, text)
        self.assertEqual(usps.map_status("Delivered, In/At Mailbox"),
                         NormalizedStatus.DELIVERED)
        self.assertEqual(usps.map_status("Out for Delivery"),
                         NormalizedStatus.OUT_FOR_DELIVERY)

    def test_all_carriers_full_sequence(self):
        for carrier in ("ups", "fedex", "usps", "dhl"):
            r = receiver()
            seen = []
            for step in range(4):
                raw, sig, ts = mock_webhook(carrier, step, "MOCK-1", BASE)
                seen.append(r.receive(carrier, raw, sig, ts, now=ts)
                            .event.status)
            self.assertEqual(seen, [NormalizedStatus.LABEL_CREATED,
                                    NormalizedStatus.IN_TRANSIT,
                                    NormalizedStatus.OUT_FOR_DELIVERY,
                                    NormalizedStatus.DELIVERED], carrier)

    def test_unknown_status_never_advances_or_attests(self):
        raw, sig, ts = signed("ups", {"eventId": "e1", "trackingNumber": "T1",
                                      "statusType": "ZZ", "occurredAt": BASE})
        res = receiver().receive("ups", raw, sig, ts, now=ts)
        self.assertEqual(res.event.status, NormalizedStatus.UNKNOWN)
        self.assertFalse(res.state_advanced)
        with self.assertRaises(ValueError):
            attestation_from_result(res, 7, 0, "shipped", CONTRACT, 1)


class WebhookGate(unittest.TestCase):
    def test_bad_signature_stale_and_unknown_carrier_rejected(self):
        raw, sig, ts = mock_webhook("ups", 3, "MOCK-1", BASE)
        r = receiver()
        with self.assertRaises(WebhookRejected):
            r.receive("ups", raw, "sha256=" + "0" * 64, ts, now=ts)
        with self.assertRaises(WebhookRejected):  # replay window
            r.receive("ups", raw, sig, ts, now=ts + 301)
        with self.assertRaises(WebhookRejected):
            r.receive("pony", raw, sig, ts, now=ts)

    def test_duplicate_idempotent_but_changed_payload_rejected(self):
        r = receiver()
        raw, sig, ts = mock_webhook("fedex", 3, "MOCK-1", BASE)
        first = r.receive("fedex", raw, sig, ts, now=ts)
        again = r.receive("fedex", raw, sig, ts, now=ts)
        self.assertTrue(again.duplicate)
        self.assertEqual(again.current_status, NormalizedStatus.DELIVERED)
        with self.assertRaises(ValueError):  # duplicate cannot re-attest
            attestation_from_result(again, 7, 1, "delivered", CONTRACT, 2)
        attestation_from_result(first, 7, 1, "delivered", CONTRACT, 1)
        payload = json.loads(raw); payload["location"] = "elsewhere"
        raw2, sig2, _ = signed("fedex", payload, ts)
        with self.assertRaises(WebhookRejected):
            r.receive("fedex", raw2, sig2, ts, now=ts)

    def test_out_of_order_and_exception_never_regress(self):
        r = receiver()
        for step in (3, 1):  # delivered, then stale in-transit
            raw, sig, ts = mock_webhook("dhl", step, "MOCK-1", BASE)
            res = r.receive("dhl", raw, sig, ts, now=ts)
        self.assertFalse(res.state_advanced)
        self.assertEqual(res.current_status, NormalizedStatus.DELIVERED)
        with self.assertRaises(ValueError):
            attestation_from_result(res, 7, 0, "shipped", CONTRACT, 1)

    def test_event_ids_scoped_per_carrier(self):
        r = receiver()
        for carrier, payload in (
                ("ups", {"eventId": "same", "trackingNumber": "T",
                         "statusType": "D", "occurredAt": BASE}),
                ("fedex", {"eventId": "same", "trackingNumber": "T",
                           "derivedStatusCode": "DL", "occurredAt": BASE})):
            raw, sig, ts = signed(carrier, payload)
            res = r.receive(carrier, raw, sig, ts, now=ts)
            self.assertFalse(res.duplicate, carrier)


class AttestationWiring(unittest.TestCase):
    def delivered_event(self, carrier="usps", tracking="9400-MOCK"):
        r = receiver()
        raw, sig, ts = mock_webhook(carrier, 3, tracking, BASE)
        return r.receive(carrier, raw, sig, ts, now=ts)

    def test_payload_is_exact_contract_layout(self):
        res = self.delivered_event()
        att = attestation_from_result(res, 7, 1, "delivered", CONTRACT, 5)
        # Independently rebuilt from docs/delivery-attestation.md layout.
        want = (b"stellar-escrow:delivery-attestation:v1"
                + CONTRACT.encode()
                + (7).to_bytes(8, "big") + (1).to_bytes(4, "big")
                + hashlib.sha256(b"usps:9400-MOCK").digest()
                + res.event.occurred_at.to_bytes(8, "big")
                + (5).to_bytes(8, "big"))
        self.assertEqual(att.payload(), want)
        self.assertEqual(att.payload(), attestation_payload(
            CONTRACT, 7, 1, tracking_hash("usps", "9400-MOCK"),
            res.event.occurred_at, 5))
        # Contract stores deliverable_hash = sha256(signed payload).
        self.assertEqual(att.deliverable_hash_hex,
                         hashlib.sha256(want).hexdigest())
        self.assertEqual(att.tracking_hash_hex,
                         hashlib.sha256(b"usps:9400-MOCK").hexdigest())

    def test_signer_interface_and_invoke_templates(self):
        att = attestation_from_result(self.delivered_event(), 7, 1,
                                      "delivered", CONTRACT, 5)
        seen = []
        sig = att.sign(lambda payload: seen.append(payload) or b"\x01" * 64)
        self.assertEqual(seen, [att.payload()])
        self.assertEqual(len(sig), 64)
        with self.assertRaises(ValueError):
            att.sign(lambda payload: b"short")
        invoke = att.stellar_invoke(signature_hex=sig.hex())
        self.assertIn("attest_delivery", invoke)
        self.assertIn("--nonce 5", invoke)
        self.assertIn(att.tracking_hash_hex, invoke)
        self.assertNotIn("deliver_milestone", invoke)
        enable = att.enable_invoke("ab" * 32, 3600)
        self.assertIn("enable_delivery_attestation", enable)
        self.assertIn("--max-age-secs 3600", enable)
        with self.assertRaises(ValueError):
            att.enable_invoke("ab" * 32, 0)
        with self.assertRaises(ValueError):
            att.enable_invoke("zz" * 32, 3600)

    def test_stage_requirements_and_returned_blocked(self):
        r = receiver()
        raw, sig, ts = mock_webhook("ups", 1, "MOCK-1", BASE)  # in transit
        res = r.receive("ups", raw, sig, ts, now=ts)
        attestation_from_result(res, 7, 0, "shipped", CONTRACT, 1)
        with self.assertRaises(ValueError):  # cannot attest delivered
            attestation_from_result(res, 7, 1, "delivered", CONTRACT, 1)
        raw, sig, ts = signed("ups", {"eventId": "r1", "trackingNumber": "T",
                                      "statusType": "RS", "occurredAt": BASE})
        returned = receiver().receive("ups", raw, sig, ts, now=ts).event
        with self.assertRaises(ValueError):
            attestation_for(returned, 7, 1, "delivered", CONTRACT, 1)
        with self.assertRaises(ValueError):
            attestation_for(res.event, 7, 0, "accepted", CONTRACT, 1)
        with self.assertRaises(ValueError):  # nonce/ids are u64/u32
            attestation_for(res.event, 7, 0, "shipped", CONTRACT, -1)

    def test_payload_binds_escrow_milestone_nonce_contract(self):
        res = self.delivered_event()
        base = attestation_from_result(res, 7, 1, "delivered", CONTRACT, 5)
        for over in ({"escrow_id": 8}, {"milestone": 2}, {"nonce": 6}):
            kw = dict(escrow_id=7, milestone=1, stage="delivered",
                      contract_id=CONTRACT, nonce=5)
            kw.update(over)
            other = attestation_from_result(
                self.delivered_event(), **kw)
            self.assertNotEqual(base.payload(), other.payload(), over)


if __name__ == "__main__":
    unittest.main()
