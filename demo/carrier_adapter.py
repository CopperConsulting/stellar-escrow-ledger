#!/usr/bin/env python3
"""Carrier tracking -> delivery attestation adapter (MOCK / SANDBOX ONLY).

No live carrier account, partnership, credential, or API call exists in
this demo. Payload shapes below are *illustrative mocks* modelled on each
carrier's documented status vocabulary (see docs/delivery-attestation.md);
they are not captured live payloads and must be re-validated against each
carrier's current schema during a real integration.

What it proves: the seam between a carrier webhook and this escrow.
  carrier webhook -> signature check -> idempotency -> status mapping
  -> DeliveryAttestation -> exact on-chain attestation payload
     ("stellar-escrow:delivery-attestation:v1" || contract strkey ||
      escrow u64be || milestone u32be || tracking_hash ||
      attested_at u64be || nonce u64be)
  -> oracle Ed25519 signer (injected callable; stdlib has no Ed25519,
     and this demo holds no oracle key)
  -> attest_delivery(id, milestone, tracking_hash, attested_at, nonce,
     signature), after the buyer one-shot registers the oracle key via
     enable_delivery_attestation(id, oracle_pubkey, tracking_hash,
     max_age_secs). tracking_hash = sha256("<carrier>:<tracking>") so
     the identifier stays off-chain and carriers cannot collide.
  The contract stores deliverable_hash = sha256(signed payload).

Honest trust boundary: attestation marks a milestone Delivered; it is
not a release trigger. Funds still move only on buyer
approve_milestone, the ZK acceptance code, challenge-window claim, or
arbitrator ruling. Once attestation is enabled the seller's
self-asserted deliver_milestone reverts (AttestationRequired), so a
forged carrier event cannot pay the seller; at worst a compromised
oracle starts the challenge window, where dispute protects the buyer.
The payload binds no stage/status: the signer service must only sign
when the carrier event meets the milestone stage (attestation_for /
attestation_from_result enforce that here). Production must also
verify events server-side against the carrier's polling API before
signing "delivered".
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Callable
from enum import Enum


class NormalizedStatus(str, Enum):
    LABEL_CREATED = "label_created"
    IN_TRANSIT = "in_transit"
    OUT_FOR_DELIVERY = "out_for_delivery"
    DELIVERED = "delivered"
    EXCEPTION = "exception"
    RETURNED = "returned"
    UNKNOWN = "unknown"


# Monotonic progress rank; EXCEPTION/RETURNED/UNKNOWN never advance state.
_RANK = {
    NormalizedStatus.UNKNOWN: -1,
    NormalizedStatus.EXCEPTION: -1,
    NormalizedStatus.LABEL_CREATED: 0,
    NormalizedStatus.IN_TRANSIT: 1,
    NormalizedStatus.OUT_FOR_DELIVERY: 2,
    NormalizedStatus.DELIVERED: 3,
    NormalizedStatus.RETURNED: 3,
}

# Milestone stage -> minimum normalized status that may attest it.
STAGE_REQUIREMENT = {
    "shipped": NormalizedStatus.IN_TRANSIT,
    "delivered": NormalizedStatus.DELIVERED,
}


@dataclass(frozen=True)
class CarrierEvent:
    carrier: str
    event_id: str
    tracking_number: str
    raw_status: str
    status: NormalizedStatus
    occurred_at: int  # unix seconds, as reported by the (mock) carrier
    location: str = ""


ATTESTATION_DOMAIN = b"stellar-escrow:delivery-attestation:v1"


def tracking_hash(carrier: str, tracking_number: str) -> bytes:
    """BytesN<32> registered on-chain; identifier itself stays off-chain."""
    return hashlib.sha256(f"{carrier}:{tracking_number}".encode()).digest()


def attestation_payload(contract_id: str, escrow_id: int, milestone: int,
                        tracking_hash_bytes: bytes, attested_at: int,
                        nonce: int) -> bytes:
    """Exact bytes the oracle signs; mirrors attestation_message in
    contracts/escrow/src/lib.rs (and attestation_payload getter)."""
    if len(tracking_hash_bytes) != 32:
        raise ValueError("tracking_hash must be 32 bytes")
    return (ATTESTATION_DOMAIN + contract_id.encode()
            + escrow_id.to_bytes(8, "big")
            + milestone.to_bytes(4, "big")
            + tracking_hash_bytes
            + attested_at.to_bytes(8, "big")
            + nonce.to_bytes(8, "big"))


@dataclass(frozen=True)
class DeliveryAttestation:
    """Escrow-bound carrier evidence, ready for the oracle signer.

    With contract_id set, payload() is the exact on-chain signing
    payload and deliverable_hash_hex is sha256(payload) -- the value
    attest_delivery stores. Without it, deliverable_hash_hex falls
    back to the canonical-JSON evidence hash (off-chain record only;
    it cannot be submitted as an attestation)."""

    escrow_id: int
    milestone: int
    stage: str
    carrier: str
    tracking_number: str
    event_id: str
    status: str
    occurred_at: int
    contract_id: str = ""
    nonce: int = 1

    def canonical_json(self) -> str:
        return json.dumps(self.__dict__, sort_keys=True, separators=(",", ":"))

    @property
    def evidence_hash_hex(self) -> str:
        return hashlib.sha256(self.canonical_json().encode()).hexdigest()

    @property
    def tracking_hash_hex(self) -> str:
        return tracking_hash(self.carrier, self.tracking_number).hex()

    def payload(self) -> bytes:
        if not self.contract_id:
            raise ValueError("contract_id required: payload binds the "
                             "contract strkey")
        return attestation_payload(
            self.contract_id, self.escrow_id, self.milestone,
            tracking_hash(self.carrier, self.tracking_number),
            self.occurred_at, self.nonce)

    @property
    def deliverable_hash_hex(self) -> str:
        if self.contract_id:
            return hashlib.sha256(self.payload()).hexdigest()
        return self.evidence_hash_hex

    def sign(self, signer: Callable[[bytes], bytes]) -> bytes:
        """Oracle Ed25519 signature over payload(). Signer is injected
        (key custody lives in the oracle service, never in this demo)."""
        sig = signer(self.payload())
        if not isinstance(sig, (bytes, bytearray)) or len(sig) != 64:
            raise ValueError("oracle signer must return a 64-byte "
                             "Ed25519 signature")
        return bytes(sig)

    def enable_invoke(self, oracle_pubkey_hex: str, max_age_secs: int,
                      buyer: str = "<BUYER>") -> str:
        """Buyer one-shot registration template (before any delivery)."""
        if len(oracle_pubkey_hex) != 64:
            raise ValueError("oracle_pubkey must be 32 bytes hex")
        int(oracle_pubkey_hex, 16)
        if not 1 <= max_age_secs <= 30 * 24 * 3600:
            raise ValueError("max_age_secs must be 1..2592000 (contract)")
        return (
            f"stellar contract invoke --id {self.contract_id or '<CONTRACT_ID>'} "
            f"--source {buyer} -- enable_delivery_attestation "
            f"--id {self.escrow_id} --oracle-pubkey {oracle_pubkey_hex} "
            f"--tracking-hash {self.tracking_hash_hex} "
            f"--max-age-secs {max_age_secs}")

    def stellar_invoke(self, contract_id: str = "", source: str = "<RELAYER>",
                       signature_hex: str = "<ORACLE_SIGNATURE_HEX>") -> str:
        """attest_delivery relay template only -- never executed here.
        Anyone may relay; the oracle signature is the authorization."""
        return (
            f"stellar contract invoke --id {contract_id or self.contract_id or '<CONTRACT_ID>'} "
            f"--source {source} -- attest_delivery --id {self.escrow_id} "
            f"--milestone {self.milestone} "
            f"--tracking-hash {self.tracking_hash_hex} "
            f"--attested-at {self.occurred_at} --nonce {self.nonce} "
            f"--signature {signature_hex}")


class CarrierAdapter(ABC):
    """One subclass per carrier: translate its webhook vocabulary into a
    CarrierEvent. Production subclasses also own OAuth/API-key polling
    verification; the mock subclasses here do no network I/O."""

    name: str = "abstract"
    STATUS_MAP: dict[str, NormalizedStatus] = {}

    def map_status(self, raw: str) -> NormalizedStatus:
        return self.STATUS_MAP.get(raw.strip().upper(), NormalizedStatus.UNKNOWN)

    @abstractmethod
    def parse_webhook(self, payload: dict) -> CarrierEvent: ...


class UpsAdapter(CarrierAdapter):
    """UPS Track Alert-style mock. Status type codes: M=manifest,
    I=in transit, O=out for delivery, D=delivered, X=exception."""

    name = "ups"
    STATUS_MAP = {
        "M": NormalizedStatus.LABEL_CREATED,
        "I": NormalizedStatus.IN_TRANSIT,
        "O": NormalizedStatus.OUT_FOR_DELIVERY,
        "D": NormalizedStatus.DELIVERED,
        "X": NormalizedStatus.EXCEPTION,
        "RS": NormalizedStatus.RETURNED,
    }

    def parse_webhook(self, p: dict) -> CarrierEvent:
        raw = str(p["statusType"])
        return CarrierEvent(self.name, str(p["eventId"]), str(p["trackingNumber"]),
                            raw, self.map_status(raw), int(p["occurredAt"]),
                            str(p.get("location", "")))


class FedExAdapter(CarrierAdapter):
    """FedEx Advanced Integrated Visibility-style mock. Derived status
    codes: OC=order created, IT=in transit, OD=out for delivery,
    DL=delivered, DE=delivery exception, RS=return to shipper."""

    name = "fedex"
    STATUS_MAP = {
        "OC": NormalizedStatus.LABEL_CREATED,
        "IT": NormalizedStatus.IN_TRANSIT,
        "OD": NormalizedStatus.OUT_FOR_DELIVERY,
        "DL": NormalizedStatus.DELIVERED,
        "DE": NormalizedStatus.EXCEPTION,
        "RS": NormalizedStatus.RETURNED,
    }

    def parse_webhook(self, p: dict) -> CarrierEvent:
        raw = str(p["derivedStatusCode"])
        return CarrierEvent(self.name, str(p["eventId"]), str(p["trackingNumber"]),
                            raw, self.map_status(raw), int(p["occurredAt"]),
                            str(p.get("location", "")))


class UspsAdapter(CarrierAdapter):
    """USPS-style mock: USPS tracking vocabulary is text status/category
    based rather than short codes, so mapping is substring-based.
    Production USPS integration is polling-first (see doc)."""

    name = "usps"
    # Negative phrases first: "UNDELIVERED"/"NOT DELIVERED" contain the
    # substring "DELIVERED" and must never map to DELIVERED.
    _TEXT_RULES = [
        ("UNDELIVERABLE", NormalizedStatus.EXCEPTION),
        ("UNDELIVERED", NormalizedStatus.EXCEPTION),
        ("NOT DELIVERED", NormalizedStatus.EXCEPTION),
        ("DELIVERY ATTEMPTED", NormalizedStatus.EXCEPTION),
        ("ATTEMPTED DELIVERY", NormalizedStatus.EXCEPTION),
        ("DELIVERY FAILED", NormalizedStatus.EXCEPTION),
        ("FAILED DELIVERY", NormalizedStatus.EXCEPTION),
        ("OUT FOR DELIVERY", NormalizedStatus.OUT_FOR_DELIVERY),
        ("DELIVERED", NormalizedStatus.DELIVERED),
        ("RETURN", NormalizedStatus.RETURNED),
        ("ALERT", NormalizedStatus.EXCEPTION),
        ("EXCEPTION", NormalizedStatus.EXCEPTION),
        ("PRE-SHIPMENT", NormalizedStatus.LABEL_CREATED),
        ("LABEL CREATED", NormalizedStatus.LABEL_CREATED),
        ("IN TRANSIT", NormalizedStatus.IN_TRANSIT),
        ("ACCEPTED", NormalizedStatus.IN_TRANSIT),
        ("ARRIVED", NormalizedStatus.IN_TRANSIT),
        ("DEPARTED", NormalizedStatus.IN_TRANSIT),
    ]

    def map_status(self, raw: str) -> NormalizedStatus:  # type: ignore[override]
        text = raw.strip().upper()
        for needle, status in self._TEXT_RULES:
            if needle in text:
                return status
        return NormalizedStatus.UNKNOWN

    def parse_webhook(self, p: dict) -> CarrierEvent:
        raw = str(p["status"])
        return CarrierEvent(self.name, str(p["eventId"]), str(p["trackingNumber"]),
                            raw, self.map_status(raw), int(p["occurredAt"]),
                            str(p.get("location", "")))


class DhlAdapter(CarrierAdapter):
    """DHL Shipment Tracking - Unified-style mock. statusCode values:
    pre-transit / transit / delivered / failure / unknown."""

    name = "dhl"
    STATUS_MAP = {
        "PRE-TRANSIT": NormalizedStatus.LABEL_CREATED,
        "TRANSIT": NormalizedStatus.IN_TRANSIT,
        "OUT-FOR-DELIVERY": NormalizedStatus.OUT_FOR_DELIVERY,
        "DELIVERED": NormalizedStatus.DELIVERED,
        "FAILURE": NormalizedStatus.EXCEPTION,
        "RETURNED": NormalizedStatus.RETURNED,
    }

    def parse_webhook(self, p: dict) -> CarrierEvent:
        raw = str(p["statusCode"])
        return CarrierEvent(self.name, str(p["eventId"]), str(p["trackingNumber"]),
                            raw, self.map_status(raw), int(p["occurredAt"]),
                            str(p.get("location", "")))


ADAPTERS: dict[str, CarrierAdapter] = {
    a.name: a for a in (UpsAdapter(), FedExAdapter(), UspsAdapter(), DhlAdapter())
}


class WebhookRejected(Exception):
    pass


@dataclass
class WebhookResult:
    event: CarrierEvent
    duplicate: bool = False
    state_advanced: bool = False
    current_status: NormalizedStatus = NormalizedStatus.UNKNOWN


@dataclass
class WebhookReceiver:
    """Signature + replay + idempotency + monotonic-state gate.

    Demo signature scheme (ours, not any carrier's): header
    `X-Carrier-Signature: sha256=<hmac_sha256(secret, "<ts>.<raw_body>")>`
    plus `X-Carrier-Timestamp`. Production must implement each carrier's
    own scheme (e.g. FedEx HMAC security token, UPS webhook credential)
    exactly as its portal documents -- see docs/delivery-attestation.md.
    """

    secrets: dict[str, str]  # carrier -> shared secret (env/vault in prod)
    tolerance_seconds: int = 300
    # Keys are (carrier, id): event/tracking ids are only unique within
    # one carrier, so cross-carrier collisions must not alias.
    _seen: dict[tuple, str] = field(default_factory=dict)
    _state: dict[tuple, NormalizedStatus] = field(default_factory=dict)

    @staticmethod
    def sign(secret: str, timestamp: int, raw_body: bytes) -> str:
        mac = hmac.new(secret.encode(), f"{timestamp}.".encode() + raw_body,
                       hashlib.sha256)
        return "sha256=" + mac.hexdigest()

    def receive(self, carrier: str, raw_body: bytes, signature: str,
                timestamp: int, now: int | None = None) -> WebhookResult:
        now = int(time.time()) if now is None else now
        if carrier not in ADAPTERS or carrier not in self.secrets:
            raise WebhookRejected(f"unknown carrier {carrier!r}")
        if abs(now - timestamp) > self.tolerance_seconds:
            raise WebhookRejected("stale timestamp (replay window)")
        expected = self.sign(self.secrets[carrier], timestamp, raw_body)
        if not hmac.compare_digest(expected, signature):
            raise WebhookRejected("bad signature")
        try:
            payload = json.loads(raw_body)
            event = ADAPTERS[carrier].parse_webhook(payload)
        except (ValueError, KeyError, TypeError) as exc:
            raise WebhookRejected(f"malformed payload: {exc}") from exc

        body_hash = hashlib.sha256(raw_body).hexdigest()
        seen_key = (carrier, event.event_id)
        state_key = (carrier, event.tracking_number)
        prior = self._seen.get(seen_key)
        if prior is not None:
            if prior != body_hash:
                raise WebhookRejected(
                    f"event_id {event.event_id} replayed with different payload")
            return WebhookResult(event, duplicate=True,
                                 current_status=self._state.get(
                                     state_key, NormalizedStatus.UNKNOWN))
        self._seen[seen_key] = body_hash

        current = self._state.get(state_key, NormalizedStatus.UNKNOWN)
        advanced = _RANK[event.status] > _RANK[current]
        if advanced:  # out-of-order / exception events never regress state
            self._state[state_key] = event.status
            current = event.status
        return WebhookResult(event, state_advanced=advanced, current_status=current)


def attestation_for(event: CarrierEvent, escrow_id: int, milestone: int,
                    stage: str, contract_id: str = "",
                    nonce: int = 1) -> DeliveryAttestation:
    """Mint evidence for a milestone stage; refuses under-powered events
    (e.g. an in-transit scan cannot attest the 'delivered' milestone).
    Nonces must strictly increase per escrow (contract replay gate)."""
    required = STAGE_REQUIREMENT.get(stage)
    if required is None:
        raise ValueError(f"unknown stage {stage!r}")
    for name, value, bits in (("escrow_id", escrow_id, 64),
                              ("milestone", milestone, 32),
                              ("nonce", nonce, 64),
                              ("occurred_at", event.occurred_at, 64)):
        if not isinstance(value, int) or isinstance(value, bool) \
                or not 0 <= value < 2**bits:
            raise ValueError(f"{name} out of u{bits} range: {value!r}")
    if _RANK[event.status] < _RANK[required] or event.status is NormalizedStatus.RETURNED:
        raise ValueError(
            f"{event.status.value} event cannot attest stage {stage!r} "
            f"(needs >= {required.value})")
    return DeliveryAttestation(escrow_id, milestone, stage, event.carrier,
                               event.tracking_number, event.event_id,
                               event.status.value, event.occurred_at,
                               contract_id, nonce)


def attestation_from_result(result: WebhookResult, escrow_id: int,
                            milestone: int, stage: str,
                            contract_id: str = "",
                            nonce: int = 1) -> DeliveryAttestation:
    """Mint only from a fresh, state-advancing webhook result: a
    duplicate redelivery, an out-of-order/regressed event, or an
    exception that never advanced state cannot produce an attestation
    (so one carrier event attests at most once through this seam)."""
    if result.duplicate:
        raise ValueError("duplicate webhook event cannot attest again")
    if not result.state_advanced or result.current_status is not result.event.status:
        raise ValueError(
            f"event did not advance state (current="
            f"{result.current_status.value}); refusing to attest")
    return attestation_for(result.event, escrow_id, milestone, stage,
                           contract_id, nonce)


# --- Mock sandbox -----------------------------------------------------------
# Fictional tracking numbers / secrets, for the demo and tests only.
MOCK_SECRETS = {name: f"mock-{name}-secret-not-a-credential" for name in ADAPTERS}

_MOCK_SEQUENCES: dict[str, list[dict]] = {
    "ups": [
        {"statusType": "M", "location": "Baton Rouge, LA"},
        {"statusType": "I", "location": "New Orleans, LA"},
        {"statusType": "O", "location": "Houston, TX"},
        {"statusType": "D", "location": "Houston, TX"},
    ],
    "fedex": [
        {"derivedStatusCode": "OC"}, {"derivedStatusCode": "IT"},
        {"derivedStatusCode": "OD"}, {"derivedStatusCode": "DL"},
    ],
    "usps": [
        {"status": "Pre-Shipment, USPS Awaiting Item"},
        {"status": "Accepted at USPS Origin Facility"},
        {"status": "Out for Delivery"},
        {"status": "Delivered, In/At Mailbox"},
    ],
    "dhl": [
        {"statusCode": "pre-transit"}, {"statusCode": "transit"},
        {"statusCode": "out-for-delivery"}, {"statusCode": "delivered"},
    ],
}


def mock_webhook(carrier: str, step: int, tracking: str, base_ts: int):
    """Return (raw_body, signature, timestamp) for one signed mock event."""
    payload = dict(_MOCK_SEQUENCES[carrier][step])
    payload.update(eventId=f"mock-{carrier}-{tracking}-{step}",
                   trackingNumber=tracking, occurredAt=base_ts + step * 3600)
    raw = json.dumps(payload, sort_keys=True).encode()
    ts = base_ts + step * 3600
    return raw, WebhookReceiver.sign(MOCK_SECRETS[carrier], ts, raw), ts


def main() -> None:
    base = 1_767_000_000  # fixed demo clock; no wall-clock dependence
    contract_id = "CAAIMBF7JSFEWLYKRAWGWB6ORLNNMD5HHCXZJQEJ2GNNGAAQRXAYJXIB"
    nonce = 0  # strictly increasing per escrow (contract replay gate)
    receiver = WebhookReceiver(secrets=dict(MOCK_SECRETS))
    print("MOCK carrier webhook demo -- no live carrier, account, or API call")
    for carrier in ("ups", "fedex", "usps", "dhl"):
        tracking = f"MOCK-{carrier.upper()}-0001"
        for step in range(4):
            raw, sig, ts = mock_webhook(carrier, step, tracking, base)
            r = receiver.receive(carrier, raw, sig, ts, now=ts)
            print(f"{carrier:5} {r.event.raw_status:38} -> "
                  f"{r.event.status.value:18} advanced={r.state_advanced}")
            stage = {1: "shipped", 3: "delivered"}.get(step)
            if stage:
                milestone = 0 if stage == "shipped" else 1
                nonce += 1
                att = attestation_from_result(
                    r, escrow_id=7, milestone=milestone, stage=stage,
                    contract_id=contract_id, nonce=nonce)
                print(f"      attestation[{stage}] tracking_hash="
                      f"{att.tracking_hash_hex}")
                print(f"      payload={att.payload().hex()}")
                print(f"      deliverable_hash(sha256 payload)="
                      f"{att.deliverable_hash_hex}")
                # 'ab'*32 is placeholder oracle pubkey hex, not a key.
                print(f"      {att.enable_invoke('ab' * 32, 3600)}")
                print(f"      {att.stellar_invoke()}")
        # Idempotent redelivery of the delivered event (carrier retry).
        raw, sig, ts = mock_webhook(carrier, 3, tracking, base)
        r = receiver.receive(carrier, raw, sig, ts, now=ts)
        print(f"{carrier:5} redelivered delivered event -> duplicate={r.duplicate} "
              f"state={r.current_status.value} (no double attestation)")
    print("No oracle key/signer in this demo: payload above is what the "
          "oracle Ed25519-signs; signature placeholder in invoke template.")
    print("Release still requires buyer approval / ZK code / challenge "
          "window / arbitrator -- attestation marks Delivered, not payment.")


if __name__ == "__main__":
    main()
