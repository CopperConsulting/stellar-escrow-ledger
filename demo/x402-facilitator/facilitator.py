#!/usr/bin/env python3
"""x402 facilitator interface for the Stellar escrow evidence gate.

HONEST SCOPE (read before claiming anything):
- `HttpFacilitatorClient` speaks the real x402 v2 facilitator protocol
  (POST /verify, POST /settle, GET /supported) to a hosted facilitator,
  e.g. Built-on-Stellar / OpenZeppelin testnet:
  https://channels.openzeppelin.com/x402/testnet  (API key required;
  unauthenticated /supported answered 401 on 2026-12-29).
  It is NOT yet proven end-to-end here: no facilitator API key was
  generated in this lane (key generation = account/registration step,
  owner-gated), and no Soroban auth-entry payload was settled through it.
- `LocalFacilitator` is a local proof of the same interface: /verify
  checks a payer-settled testnet USDC payment against Horizon (asset,
  issuer, recipient, EXACT amount -- overpayment rejects too, success,
  and fresh: an old payment predating the challenge window cannot be
  reused by minting a new expiresAt) and /settle records the one-time
  redemption in a persistent replay store (survives restart; default
  ~/.cache/stellar-escrow/x402-redeemed.json, override
  X402_REPLAY_STORE). It does NOT submit a Soroban
  SAC `transfer` authorization entry and does NOT sponsor fees.
  Label it "local facilitator proof", never "facilitator-backed".
- The resource server fails closed: any facilitator error, mismatch,
  expiry, or replay yields 402 and no resource body.
"""
from __future__ import annotations

import base64
import json
import os
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from dataclasses import asdict, dataclass, field
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Callable, Optional, Protocol

NETWORK = "stellar:testnet"
SCHEME = "exact"
USDC_ISSUER = "GBBD47IF6LWK7P7MDEVSCWR7DPUWV3NY3DTQEVFL4NAT4AQH3ZLLFLA5"
USDC_SAC = "CBIELTK6YBZJU5UP2WWQEUCYKLPU6AUNZ2BQ4WWFEIE3USCIHMXQDAMA"
HORIZON = "https://horizon-testnet.stellar.org"
OZ_TESTNET_FACILITATOR = "https://channels.openzeppelin.com/x402/testnet"


@dataclass(frozen=True)
class PaymentRequirements:
    scheme: str = SCHEME
    network: str = NETWORK
    asset: str = USDC_SAC
    pay_to: str = ""
    amount: str = "1000000"  # base units, 0.10 USDC @ 7dp
    resource: str = "/escrow/3/evidence"
    description: str = "Escrow evidence bundle"
    max_timeout_seconds: int = 120

    def to_wire(self) -> dict:
        return {
            "scheme": self.scheme, "network": self.network,
            "asset": self.asset, "payTo": self.pay_to,
            "amount": self.amount, "resource": self.resource,
            "description": self.description,
            "maxTimeoutSeconds": self.max_timeout_seconds,
        }


@dataclass
class VerifyResult:
    is_valid: bool
    invalid_reason: Optional[str] = None
    payer: Optional[str] = None


@dataclass
class SettleResult:
    success: bool
    transaction: Optional[str] = None
    network: str = NETWORK
    payer: Optional[str] = None
    error_reason: Optional[str] = None


class Facilitator(Protocol):
    def supported(self) -> dict: ...
    def verify(self, payload: dict, req: PaymentRequirements) -> VerifyResult: ...
    def settle(self, payload: dict, req: PaymentRequirements) -> SettleResult: ...


def validate_payload_shape(payload: dict, req: PaymentRequirements,
                           now: Optional[float] = None) -> Optional[str]:
    """Return an invalid_reason string, or None if shape matches req exactly.

    Payload (local-proof form): {x402Version, scheme, network, asset,
    payTo, amount, txHash, expiresAt}. The hosted-facilitator form carries
    a signed Soroban auth entry instead of txHash; shape fields above are
    still checked client-side before any facilitator call (defense in
    depth: a facilitator bug must not widen what the seller accepts).
    """
    now = time.time() if now is None else now
    if not isinstance(payload, dict):
        return "invalid_payload_not_object"
    if payload.get("x402Version") != 2:
        return "invalid_x402_version"
    if payload.get("scheme") != req.scheme:
        return "invalid_scheme"
    if payload.get("network") != req.network:
        return "invalid_network"
    if payload.get("asset") != req.asset:
        return "invalid_asset"
    if payload.get("payTo") != req.pay_to:
        return "invalid_recipient"
    # exact scheme: amount must equal, not merely cover, the price
    if str(payload.get("amount")) != str(req.amount):
        return "invalid_amount_exact_required"
    exp = payload.get("expiresAt")
    if not isinstance(exp, (int, float)) or exp <= now:
        return "invalid_expired"
    if exp > now + req.max_timeout_seconds + 60:
        return "invalid_expiry_too_far"
    return None


def default_replay_path() -> str:
    return os.environ.get("X402_REPLAY_STORE") or str(
        Path.home() / ".cache" / "stellar-escrow" / "x402-redeemed.json")


class ReplayStore:
    """One-time redemption store; JSON file persistence by default in
    LocalFacilitator (in-memory only when path=None is passed
    explicitly, e.g. tests). A redemption that cannot be persisted is
    NOT granted: claim() returns False and rolls back, so a restart
    can never resurrect a spent payment."""

    def __init__(self, path: Optional[str] = None):
        self.path = path
        self._lock = threading.Lock()
        self._seen: set[str] = set()
        if path and os.path.exists(path):
            with open(path) as fh:
                data = json.load(fh)
            if not isinstance(data, list) or not all(
                    isinstance(x, str) for x in data):
                raise ValueError(f"corrupt replay store {path}: "
                                 "expected JSON list of tx hashes")
            self._seen = set(data)

    def claim(self, key: str) -> bool:
        """True if first claim (and durably records it), False on
        replay or if persistence fails (fail closed)."""
        with self._lock:
            if key in self._seen:
                return False
            self._seen.add(key)
            if self.path:
                try:
                    parent = os.path.dirname(os.path.abspath(self.path))
                    os.makedirs(parent, exist_ok=True)
                    tmp = self.path + ".tmp"
                    with open(tmp, "w") as fh:
                        json.dump(sorted(self._seen), fh)
                        fh.flush()
                        os.fsync(fh.fileno())
                    os.replace(tmp, self.path)
                except OSError:
                    self._seen.discard(key)
                    return False
            return True

    def __contains__(self, key: str) -> bool:
        with self._lock:
            return key in self._seen


def op_created_at(op: dict) -> Optional[float]:
    raw = op.get("created_at")
    if not isinstance(raw, str):
        return None
    try:
        return datetime.fromisoformat(
            raw.replace("Z", "+00:00")).astimezone(timezone.utc).timestamp()
    except ValueError:
        return None


def horizon_payment_lookup(tx_hash: str) -> list[dict]:
    with urllib.request.urlopen(
            f"{HORIZON}/transactions/{tx_hash}/operations", timeout=20) as r:
        return json.load(r)["_embedded"]["records"]


class LocalFacilitator:
    """Local facilitator proof over payer-settled Horizon payments.

    verify: shape + Horizon op must be a successful USDC payment of
    exactly req.amount base units to req.pay_to, not yet redeemed.
    settle: atomically claims txHash in the replay store. No on-chain
    submission happens here (payer already settled); see module scope.
    """

    def __init__(self, replay: Optional[ReplayStore] = None,
                 lookup: Callable[[str], list[dict]] = horizon_payment_lookup):
        self.replay = replay if replay is not None else ReplayStore(
            default_replay_path())
        self.lookup = lookup

    def supported(self) -> dict:
        return {"kinds": [{"x402Version": 2, "scheme": SCHEME,
                            "network": NETWORK}],
                "facilitator": "local-proof (not hosted, no fee sponsorship)"}

    def verify(self, payload: dict, req: PaymentRequirements) -> VerifyResult:
        reason = validate_payload_shape(payload, req)
        if reason:
            return VerifyResult(False, reason)
        tx = payload.get("txHash")
        if not isinstance(tx, str) or len(tx) != 64:
            return VerifyResult(False, "invalid_tx_hash")
        if tx in self.replay:
            return VerifyResult(False, "invalid_replay_already_redeemed")
        try:
            ops = self.lookup(tx)
        except Exception as exc:  # fail closed
            return VerifyResult(False, f"invalid_horizon_lookup:{exc}")
        # Exact scheme: Decimal equality, never >= and never float
        # (overpayment is a different payment than the one priced).
        try:
            want = Decimal(req.amount) / Decimal(10_000_000)
        except InvalidOperation:
            return VerifyResult(False, "invalid_requirements_amount")
        # Freshness: the payment must belong to this challenge window,
        # not be an old payment to the same recipient for the same
        # amount re-presented with a fresh expiresAt. Window =
        # maxTimeoutSeconds + 300s ledger/clock grace; 60s future skew.
        now = time.time()
        oldest = now - req.max_timeout_seconds - 300
        saw_stale = False
        for op in ops:
            try:
                amount_ok = Decimal(str(op.get("amount"))) == want
            except InvalidOperation:
                amount_ok = False
            if not (op.get("type") == "payment"
                    and op.get("asset_code") == "USDC"
                    and op.get("asset_issuer") == USDC_ISSUER
                    and op.get("to") == req.pay_to
                    and amount_ok
                    and op.get("transaction_successful", True)):
                continue
            created = op_created_at(op)
            if created is None or created < oldest or created > now + 60:
                saw_stale = True
                continue
            return VerifyResult(True, payer=op.get("from"))
        if saw_stale:
            return VerifyResult(False, "invalid_payment_too_old_or_undated")
        return VerifyResult(False, "invalid_no_matching_payment_operation")

    def settle(self, payload: dict, req: PaymentRequirements) -> SettleResult:
        v = self.verify(payload, req)
        if not v.is_valid:
            return SettleResult(False, error_reason=v.invalid_reason)
        if not self.replay.claim(payload["txHash"]):
            return SettleResult(False, error_reason="invalid_replay_already_redeemed")
        return SettleResult(True, transaction=payload["txHash"], payer=v.payer)


class HttpFacilitatorClient:
    """Real x402 v2 facilitator client (hosted, e.g. OpenZeppelin).

    API key comes only from the environment; never hardcode or log it.
    Any transport/HTTP/parse error fails closed.
    """

    def __init__(self, base_url: str = OZ_TESTNET_FACILITATOR,
                 api_key: Optional[str] = None, timeout: float = 20.0):
        self.base = base_url.rstrip("/")
        self.api_key = api_key if api_key is not None else os.environ.get(
            "X402_FACILITATOR_API_KEY", "")
        self.timeout = timeout

    def _call(self, method: str, path: str, body: Optional[dict] = None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        if self.api_key:
            req.add_header("Authorization", f"Bearer {self.api_key}")
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return json.load(r)

    def supported(self) -> dict:
        return self._call("GET", "/supported")

    def _body(self, payload: dict, req: PaymentRequirements) -> dict:
        return {"x402Version": 2, "paymentPayload": payload,
                "paymentRequirements": req.to_wire()}

    def verify(self, payload: dict, req: PaymentRequirements) -> VerifyResult:
        reason = validate_payload_shape(payload, req)
        if reason:
            return VerifyResult(False, reason)
        try:
            out = self._call("POST", "/verify", self._body(payload, req))
        except Exception as exc:
            return VerifyResult(False, f"facilitator_unreachable:{type(exc).__name__}")
        return VerifyResult(bool(out.get("isValid")),
                            out.get("invalidReason"), out.get("payer"))

    def settle(self, payload: dict, req: PaymentRequirements) -> SettleResult:
        reason = validate_payload_shape(payload, req)
        if reason:
            return SettleResult(False, error_reason=reason)
        try:
            out = self._call("POST", "/settle", self._body(payload, req))
        except Exception as exc:
            return SettleResult(False,
                                error_reason=f"facilitator_unreachable:{type(exc).__name__}")
        return SettleResult(bool(out.get("success")), out.get("transaction"),
                            out.get("network", NETWORK), out.get("payer"),
                            out.get("errorReason"))


def b64(obj: dict) -> str:
    return base64.b64encode(json.dumps(obj).encode()).decode()


def unb64(s: str) -> dict:
    return json.loads(base64.b64decode(s, validate=True))


def make_handler(facilitator: Facilitator, req: PaymentRequirements,
                 evidence: dict):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            if self.path != req.resource:
                return self._json(404, {"error": "not found"})
            sig = self.headers.get("PAYMENT-SIGNATURE")
            if not sig:
                challenge = {"x402Version": 2, "accepts": [req.to_wire()],
                             "error": "PAYMENT-SIGNATURE header is required"}
                return self._json(402, {}, {"PAYMENT-REQUIRED": b64(challenge)})
            try:
                payload = unb64(sig)
            except Exception:
                return self._json(402, {"error": "malformed PAYMENT-SIGNATURE"})
            v = facilitator.verify(payload, req)
            if not v.is_valid:
                return self._json(402, {"error": v.invalid_reason})
            s = facilitator.settle(payload, req)
            if not s.success:
                return self._json(402, {"error": s.error_reason})
            receipt = {"success": True, "transaction": s.transaction,
                       "network": s.network, "payer": s.payer}
            return self._json(200, {"paid": True, "evidence": evidence},
                              {"PAYMENT-RESPONSE": b64(receipt)})

        def _json(self, code, body, headers=None):
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            for k, val in (headers or {}).items():
                self.send_header(k, val)
            self.end_headers()
            self.wfile.write(data)
    return Handler


def serve(facilitator: Facilitator, req: PaymentRequirements,
          evidence: dict, port: int = 0) -> HTTPServer:
    server = HTTPServer(("127.0.0.1", port), make_handler(facilitator, req, evidence))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
