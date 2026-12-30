#!/usr/bin/env python3
"""End-to-end signed carrier webhook -> attestation signer (MOCK ONLY).

Closes the seam demo/carrier_adapter.py deliberately left open: that
module verifies the (mock) carrier webhook HMAC, dedupes, maps status,
and mints a DeliveryAttestation, but holds no oracle key and its
``sign()`` takes an injected callable. This module supplies the signer
side of the seam and the service that joins them:

  signed carrier webhook
    -> WebhookReceiver.receive()      (HMAC, replay window, idempotency,
                                       monotonic state; carrier_adapter)
    -> attestation_from_result()      (stage gate: exception / returned /
                                       under-powered events never attest)
    -> oracle signer                  (Ed25519 over the exact contract
                                       payload; MOCK key here)
    -> SignedAttestation              (signature + payload + tracking_hash
                                       + attest_delivery invoke template;
                                       template only, never submitted)

Honest labels: no live carrier, account, credential, partnership, or
API call exists. MockOracleSigner is a pure-Python RFC 8032 signer with
a deterministic, publicly-known mock seed: it is slow, not
constant-time, and must never hold a real oracle key. Production key
custody is an external signer service / HSM behind the same callable
interface ``signer(payload: bytes) -> bytes`` (64-byte signature), and
production must still verify carrier events server-side against the
carrier polling API before signing "delivered" (see
docs/delivery-attestation.md). Attestation marks a milestone Delivered;
it is not a release trigger.

Failure semantics (the part a naive join gets wrong): the receiver
marks an event seen before signing, so if the signer then fails, a
carrier redelivery arrives as a duplicate and attestation_from_result
would refuse it -- the delivery could never attest. This service keeps
the minted attestation as *pending* on signer failure and lets the
duplicate redelivery retry exactly that attestation (same escrow /
milestone / stage / nonce binding; a mismatched retry is refused).
Nonces are committed only after a successful signature, so a failed
sign does not burn the nonce; a nonce at or below the last committed
nonce for the escrow is refused before the signer is called (mirrors
the contract replay gate) and likewise kept pending, so redelivery
with a corrected higher nonce (same escrow/milestone/stage) recovers
instead of the event being consumed unsigned. One carrier event signs
at most once: redelivery after success raises
DuplicateAttestationError.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field, replace
from functools import lru_cache
from typing import Callable

from carrier_adapter import (  # noqa: E402  (demo-local module)
    MOCK_SECRETS, DeliveryAttestation, WebhookReceiver,
    attestation_from_result, mock_webhook)


class CarrierSignerError(Exception):
    """Base for signer-service failures (webhook rejections stay
    carrier_adapter.WebhookRejected; stage refusals stay ValueError)."""


class SignerUnavailableError(CarrierSignerError):
    """The injected signer raised; attestation kept pending for retry."""


class InvalidSignerOutputError(CarrierSignerError):
    """Signer returned a non-bytes or non-64-byte signature; pending."""


class NonceReplayError(CarrierSignerError):
    """Nonce not strictly greater than the last committed for escrow."""


class DuplicateAttestationError(CarrierSignerError):
    """This carrier event already produced a signed attestation (or was
    already processed without one); it cannot attest again."""


# --- Pure-Python Ed25519 (RFC 8032 reference math; MOCK signer only) -----
# Same construction as scripts/attestation_demo.py (kept self-contained
# so demo/ does not import scripts/); verified against the RFC 8032
# test vector in test_carrier_signer.py. Not constant-time.
_b, _q = 256, 2 ** 255 - 19
_l = 2 ** 252 + 27742317777372353535851937790883648493
_d = -121665 * pow(121666, _q - 2, _q) % _q
_I = pow(2, (_q - 1) // 4, _q)


def _xrecover(y: int) -> int:
    xx = (y * y - 1) * pow(_d * y * y + 1, _q - 2, _q)
    x = pow(xx, (_q + 3) // 8, _q)
    if (x * x - xx) % _q != 0:
        x = (x * _I) % _q
    if x % 2 != 0:
        x = _q - x
    return x


_By = 4 * pow(5, _q - 2, _q) % _q
_Bx = _xrecover(_By) % _q
# Extended coordinates (X, Y, Z, T), x=X/Z, y=Y/Z, T=XY/Z: addition
# needs no modular inverse (affine math made each sign/verify ~1s).
_B = (_Bx, _By, 1, _Bx * _By % _q)
_IDENTITY = (0, 1, 1, 0)


def _edwards(P, Q):
    # Hisil et al. extended addition for a=-1 twisted Edwards.
    X1, Y1, Z1, T1 = P
    X2, Y2, Z2, T2 = Q
    A = (Y1 - X1) * (Y2 - X2) % _q
    B = (Y1 + X1) * (Y2 + X2) % _q
    C = 2 * _d * T1 * T2 % _q
    D = 2 * Z1 * Z2 % _q
    E, F, G, H = B - A, D - C, D + C, B + A
    return (E * F % _q, G * H % _q, F * G % _q, E * H % _q)


def _double(P):
    X1, Y1, Z1, _ = P
    A = X1 * X1 % _q
    B = Y1 * Y1 % _q
    C = 2 * Z1 * Z1 % _q
    D = -A % _q
    E = ((X1 + Y1) ** 2 - A - B) % _q
    G = (D + B) % _q
    F = (G - C) % _q
    H = (D - B) % _q
    return (E * F % _q, G * H % _q, F * G % _q, E * H % _q)


def _scalarmult(P, e: int):
    Q = _IDENTITY
    while e:
        if e & 1:
            Q = _edwards(Q, P)
        P = _double(P)
        e >>= 1
    return Q


def _points_equal(P, Q) -> bool:
    return (P[0] * Q[2] - Q[0] * P[2]) % _q == 0 \
        and (P[1] * Q[2] - Q[1] * P[2]) % _q == 0


def _encodeint(y: int) -> bytes:
    return bytes((y >> (8 * i)) & 0xFF for i in range(_b // 8))


def _encodepoint(P) -> bytes:
    zinv = pow(P[2], _q - 2, _q)
    x, y = P[0] * zinv % _q, P[1] * zinv % _q
    bits = [(y >> i) & 1 for i in range(_b - 1)] + [x & 1]
    return bytes(sum(bits[i * 8 + j] << j for j in range(8))
                 for i in range(_b // 8))


def _decodepoint(data: bytes):
    if len(data) != 32:
        raise ValueError("point must be 32 bytes")
    y = int.from_bytes(data, "little") & ((1 << 255) - 1)
    sign = data[31] >> 7
    if y >= _q:
        raise ValueError("y out of field")
    x = _xrecover(y)
    # _xrecover returns the even root; flip to the encoded sign bit.
    if (x & 1) != sign:
        x = _q - x
    # Reject y with no curve point: -x^2 + y^2 == 1 + d x^2 y^2 (mod q).
    if (-x * x + y * y - 1 - _d * x * x * y * y) % _q != 0:
        raise ValueError("point not on curve")
    return (x, y, 1, x * y % _q)


def _bit(h: bytes, i: int) -> int:
    return (h[i // 8] >> (i % 8)) & 1


@lru_cache(maxsize=8)  # mock seeds only; avoids re-deriving per sign
def _publickey(seed32: bytes):
    h = hashlib.sha512(seed32).digest()
    a = 2 ** (_b - 2) + sum(2 ** i * _bit(h, i) for i in range(3, _b - 2))
    return _encodepoint(_scalarmult(_B, a)), a, h


def ed25519_public_key(seed32: bytes) -> bytes:
    if len(seed32) != 32:
        raise ValueError("Ed25519 seed must be 32 bytes")
    return _publickey(seed32)[0]


def ed25519_sign(seed32: bytes, msg: bytes) -> bytes:
    if len(seed32) != 32:
        raise ValueError("Ed25519 seed must be 32 bytes")
    pub, a, h = _publickey(seed32)
    r = int.from_bytes(hashlib.sha512(h[32:] + msg).digest(), "little") % _l
    R = _encodepoint(_scalarmult(_B, r))
    k = int.from_bytes(hashlib.sha512(R + pub + msg).digest(), "little") % _l
    S = (r + k * a) % _l
    return R + _encodeint(S)


def ed25519_verify(pubkey: bytes, msg: bytes, signature: bytes) -> bool:
    """RFC 8032 verification: [S]B == R + [k]A. False (never raises)
    for malformed keys/signatures, S >= l, or a mismatched equation --
    the same checks the contract's ed25519_verify performs on-chain."""
    try:
        if len(pubkey) != 32 or len(signature) != 64:
            return False
        A = _decodepoint(pubkey)
        R_enc, S = signature[:32], int.from_bytes(signature[32:], "little")
        if S >= _l:
            return False
        R = _decodepoint(R_enc)
        k = int.from_bytes(
            hashlib.sha512(R_enc + pubkey + msg).digest(), "little") % _l
        return _points_equal(_scalarmult(_B, S),
                             _edwards(R, _scalarmult(A, k)))
    except (ValueError, TypeError):
        return False


# --- Mock signers ---------------------------------------------------------
# Publicly-known deterministic seed: a label, not a credential. Anyone
# can reproduce this key, which is exactly why it must never be
# registered as a real oracle.
MOCK_ORACLE_SEED = hashlib.sha256(
    b"mock-oracle-seed-not-a-credential").digest()


class MockOracleSigner:
    """Callable signer(payload)->64B Ed25519 signature, mock key only."""

    def __init__(self, seed: bytes = MOCK_ORACLE_SEED):
        if len(seed) != 32:
            raise ValueError("mock oracle seed must be 32 bytes")
        self._seed = seed
        self.public_key = ed25519_public_key(seed)

    @property
    def public_key_hex(self) -> str:
        return self.public_key.hex()

    def __call__(self, payload: bytes) -> bytes:
        if not isinstance(payload, (bytes, bytearray)) or not payload:
            raise ValueError("payload to sign must be non-empty bytes")
        return ed25519_sign(self._seed, bytes(payload))


class FailingMockSigner:
    """Signer double that always raises (signer-service outage mock)."""

    def __init__(self, exc: Exception | None = None):
        self.exc = exc or RuntimeError("mock signer unavailable")
        self.calls = 0

    def __call__(self, payload: bytes) -> bytes:
        self.calls += 1
        raise self.exc


class FlakyMockSigner:
    """Fails the first ``fail_times`` calls, then delegates (retry mock)."""

    def __init__(self, delegate: Callable[[bytes], bytes], fail_times: int = 1):
        self.delegate, self.fail_times, self.calls = delegate, fail_times, 0

    def __call__(self, payload: bytes) -> bytes:
        self.calls += 1
        if self.calls <= self.fail_times:
            raise RuntimeError("mock signer transient failure")
        return self.delegate(payload)


# --- Signed result + service ----------------------------------------------
@dataclass(frozen=True)
class SignedAttestation:
    attestation: DeliveryAttestation
    signature: bytes
    oracle_pubkey_hex: str = ""

    @property
    def signature_hex(self) -> str:
        return self.signature.hex()

    @property
    def payload_hex(self) -> str:
        return self.attestation.payload().hex()

    def verify(self, pubkey: bytes | None = None) -> bool:
        key = pubkey if pubkey is not None else bytes.fromhex(
            self.oracle_pubkey_hex)
        return ed25519_verify(key, self.attestation.payload(), self.signature)

    def invoke(self, source: str = "<RELAYER>") -> str:
        """attest_delivery template with the real (mock) signature filled
        in -- a template only; nothing here submits it."""
        return self.attestation.stellar_invoke(
            source=source, signature_hex=self.signature_hex)

    def evidence(self) -> dict:
        """JSON-serializable record; raw tracking number stays out
        (only its on-chain tracking_hash is recorded). event_id is
        hashed too: carrier event ids may embed the tracking number."""
        a = self.attestation
        return {
            "escrow_id": a.escrow_id, "milestone": a.milestone,
            "stage": a.stage, "carrier": a.carrier,
            "event_id_hash": hashlib.sha256(
                f"{a.carrier}:{a.event_id}".encode()).hexdigest(),
            "status": a.status, "occurred_at": a.occurred_at,
            "contract_id": a.contract_id, "nonce": a.nonce,
            "tracking_hash": a.tracking_hash_hex,
            "payload": self.payload_hex,
            "deliverable_hash": a.deliverable_hash_hex,
            "oracle_pubkey": self.oracle_pubkey_hex,
            "signature": self.signature_hex,
            "mock": True,
        }


@dataclass
class CarrierAttestationService:
    """Signed webhook -> signed attestation, with signer-failure retry.

    ``signer`` is any callable payload->64B signature (MockOracleSigner
    here; an HSM/signer-service client in production). ``contract_id``
    is required: the payload binds the contract strkey."""

    receiver: WebhookReceiver
    signer: Callable[[bytes], bytes]
    contract_id: str
    oracle_pubkey_hex: str = ""
    _pending: dict = field(default_factory=dict)      # (carrier,event)->att
    _signed_events: set = field(default_factory=set)  # (carrier,event)
    _last_nonce: dict = field(default_factory=dict)   # escrow_id -> nonce

    def handle(self, carrier: str, raw_body: bytes, signature: str,
               timestamp: int, *, escrow_id: int, milestone: int,
               stage: str, nonce: int,
               now: int | None = None) -> SignedAttestation:
        """One signed webhook in, one signed attestation out.

        Raises WebhookRejected (bad HMAC / stale / malformed / changed
        replay), ValueError (stage gate, mismatched pending retry),
        DuplicateAttestationError, NonceReplayError,
        SignerUnavailableError / InvalidSignerOutputError (attestation
        kept pending; redeliver the same webhook to retry)."""
        if not self.contract_id:
            raise ValueError("contract_id required: payload binds it")
        result = self.receiver.receive(carrier, raw_body, signature,
                                       timestamp, now=now)
        key = (carrier, result.event.event_id)
        if result.duplicate:
            att = self._pending.get(key)
            if att is None:
                raise DuplicateAttestationError(
                    f"{carrier} event {result.event.event_id} already "
                    f"processed; it cannot attest again")
            bound = (att.escrow_id, att.milestone, att.stage)
            if bound != (escrow_id, milestone, stage):
                raise ValueError(
                    f"pending retry binding mismatch: pending "
                    f"(escrow, milestone, stage)={bound}, got "
                    f"{(escrow_id, milestone, stage)}")
            if nonce != att.nonce:
                # Only the nonce may be corrected on retry (e.g. the
                # pending nonce was refused/overtaken); _sign re-checks
                # it against the last committed nonce.
                if not isinstance(nonce, int) or isinstance(nonce, bool) \
                        or not 0 <= nonce < 2 ** 64:
                    raise ValueError(f"nonce out of u64 range: {nonce!r}")
                att = replace(att, nonce=nonce)
            return self._sign(key, att)
        if key in self._signed_events:  # defensive; receiver dedupes first
            raise DuplicateAttestationError(
                f"{carrier} event {result.event.event_id} already signed")
        att = attestation_from_result(result, escrow_id, milestone, stage,
                                      self.contract_id, nonce)
        return self._sign(key, att)

    def _sign(self, key: tuple, att: DeliveryAttestation) -> SignedAttestation:
        last = self._last_nonce.get(att.escrow_id, 0)
        if att.nonce <= last:
            self._pending[key] = att  # recoverable: retry, higher nonce
            raise NonceReplayError(
                f"nonce {att.nonce} <= last committed {last} for "
                f"escrow {att.escrow_id}; attestation pending, "
                f"redeliver webhook with a higher nonce")
        try:
            sig = self.signer(att.payload())
        except Exception as exc:
            self._pending[key] = att
            raise SignerUnavailableError(
                f"oracle signer failed for {key[0]} event {key[1]}; "
                f"attestation pending, redeliver webhook to retry: {exc}"
            ) from exc
        if not isinstance(sig, (bytes, bytearray)) or len(sig) != 64:
            self._pending[key] = att
            raise InvalidSignerOutputError(
                f"oracle signer must return a 64-byte Ed25519 signature, "
                f"got {type(sig).__name__} len="
                f"{len(sig) if hasattr(sig, '__len__') else 'n/a'}; "
                f"attestation pending, redeliver webhook to retry")
        self._pending.pop(key, None)
        self._signed_events.add(key)
        self._last_nonce[att.escrow_id] = att.nonce
        return SignedAttestation(att, bytes(sig), self.oracle_pubkey_hex)

    @property
    def pending_count(self) -> int:
        return len(self._pending)


def mock_service(signer: Callable[[bytes], bytes] | None = None,
                 contract_id: str = "") -> CarrierAttestationService:
    """Service wired to the mock secrets + mock oracle (demo/tests)."""
    oracle = MockOracleSigner()
    return CarrierAttestationService(
        receiver=WebhookReceiver(secrets=dict(MOCK_SECRETS)),
        signer=signer if signer is not None else oracle,
        contract_id=contract_id, oracle_pubkey_hex=oracle.public_key_hex)


def main() -> None:
    base = 1_767_000_000  # fixed demo clock; no wall-clock dependence
    contract_id = "CAAIMBF7JSFEWLYKRAWGWB6ORLNNMD5HHCXZJQEJ2GNNGAAQRXAYJXIB"
    oracle = MockOracleSigner()
    print("MOCK end-to-end: signed carrier webhook -> attestation signer")
    print(f"mock oracle pubkey={oracle.public_key_hex} "
          f"(deterministic mock seed, NOT a credential)")
    # Flaky signer: first sign attempt fails, redelivery retries pending.
    service = CarrierAttestationService(
        receiver=WebhookReceiver(secrets=dict(MOCK_SECRETS)),
        signer=FlakyMockSigner(oracle, fail_times=1),
        contract_id=contract_id, oracle_pubkey_hex=oracle.public_key_hex)
    nonce = 0
    for carrier in ("ups", "fedex", "usps", "dhl"):
        tracking = f"MOCK-{carrier.upper()}-0001"
        for step, stage, milestone in ((1, "shipped", 0), (3, "delivered", 1)):
            raw, sig, ts = mock_webhook(carrier, step, tracking, base)
            nonce += 1
            try:
                signed = service.handle(
                    carrier, raw, sig, ts, escrow_id=7, milestone=milestone,
                    stage=stage, nonce=nonce, now=ts)
            except SignerUnavailableError as exc:
                print(f"{carrier:5} {stage:9} signer failed ({exc}); "
                      f"redelivering same webhook to retry pending")
                signed = service.handle(
                    carrier, raw, sig, ts, escrow_id=7, milestone=milestone,
                    stage=stage, nonce=nonce, now=ts)
            print(f"{carrier:5} {stage:9} nonce={nonce} "
                  f"signature={signed.signature_hex[:32]}... "
                  f"verify={signed.verify()}")
            print(f"      {signed.invoke()}")
    print("Templates only -- nothing submitted. Attestation marks "
          "Delivered; release still needs buyer approval / ZK code / "
          "challenge window / arbitrator.")


if __name__ == "__main__":
    main()
