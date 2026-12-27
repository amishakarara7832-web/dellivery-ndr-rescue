"""Dellivery TMS client (M2).

The sandbox is flaky on purpose: random 500s, 30 req/min per key,
paginated lists, and a write response can be lost after the write
succeeded. Defences, in order:
  1. client-side rate limiting (token spacing, per API key),
  2. retries with exponential backoff + jitter on 429 / 5xx / timeout,
  3. a deterministic Idempotency-Key on every write, reused across
     retries, so a lost response can never double-book a re-attempt,
  4. after an ambiguous write failure, read the shipment back and
     treat the write as done if the TMS timeline already shows it.
"""
import hashlib
import json
import logging
import threading
import time

import httpx

from .safety import mask_pii

log = logging.getLogger("tms")

DEFAULT_BASE = "https://d2fx6o52qv8n2b.cloudfront.net"


class TMSError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class RateLimiter:
    """Simple spacing limiter: at most `per_minute` calls per key."""

    def __init__(self, per_minute: int = 28):  # stay under the 30/min cap
        self.interval = 60.0 / max(per_minute, 1)
        self._lock = threading.Lock()
        self._next_at: dict[str, float] = {}

    def wait(self, key: str):
        with self._lock:
            now = time.monotonic()
            start = max(now, self._next_at.get(key, now))
            self._next_at[key] = start + self.interval
        delay = start - now
        if delay > 0:
            time.sleep(delay)


_LIMITER = RateLimiter()


def idempotency_key(awb: str, action: str, payload: dict) -> str:
    """Same logical write -> same key, across retries and restarts."""
    raw = json.dumps({"awb": awb, "action": action, "payload": payload}, sort_keys=True)
    return "ndr-" + hashlib.sha256(raw.encode()).hexdigest()[:32]


class TMSClient:
    def __init__(self, api_key: str, base_url: str = DEFAULT_BASE,
                 timeout: float = 12.0, max_retries: int = 5, transport=None):
        self.api_key = api_key
        self.base = base_url.rstrip("/")
        self.max_retries = max_retries
        self._client = httpx.Client(timeout=timeout, transport=transport)

    # -- low level -----------------------------------------------------
    def _request(self, method: str, path: str, json_body=None, idem_key=None):
        headers = {"Authorization": f"Bearer {self.api_key}"}
        if idem_key:
            headers["Idempotency-Key"] = idem_key
        last_err = None
        for attempt in range(self.max_retries):
            _LIMITER.wait(self.api_key)
            try:
                resp = self._client.request(method, self.base + path,
                                            json=json_body, headers=headers)
            except httpx.HTTPError as exc:  # timeout / connection: ambiguous for writes
                last_err = TMSError(f"TMS unreachable: {type(exc).__name__}")
                log.warning("TMS %s %s attempt %s failed: %s", method, path, attempt + 1, type(exc).__name__)
                self._sleep(attempt)
                continue
            if resp.status_code == 429 or resp.status_code >= 500:
                last_err = TMSError(f"TMS {resp.status_code}", status=resp.status_code)
                retry_after = resp.headers.get("Retry-After")
                self._sleep(attempt, retry_after)
                continue
            if resp.status_code >= 400:
                raise TMSError(mask_pii(resp.text[:300]) or f"TMS {resp.status_code}",
                               status=resp.status_code)
            return resp.json() if resp.content else {}
        raise last_err or TMSError("TMS request failed")

    @staticmethod
    def _sleep(attempt: int, retry_after=None):
        try:
            delay = float(retry_after) if retry_after else min(0.6 * (2 ** attempt), 6.0)
        except (TypeError, ValueError):
            delay = min(0.6 * (2 ** attempt), 6.0)
        time.sleep(min(delay, 10.0))

    # -- reads ---------------------------------------------------------
    def get_ndr_by_awb(self, awb: str) -> dict | None:
        data = self._request("GET", f"/v1/ndr?awb={awb}")
        rows = data.get("data") or []
        return rows[0] if rows else None

    def get_shipment(self, awb: str) -> dict:
        return self._request("GET", f"/v1/shipments/{awb}")

    def list_open_ndr(self, max_pages: int = 40, per_page: int = 50):
        """Paginated poll of open NDRs (webhooks drop events, so poll)."""
        page, out = 1, []
        while page and page <= max_pages:
            data = self._request("GET", f"/v1/ndr?status=open&page={page}&per_page={per_page}")
            out.extend(data.get("data") or [])
            page = data.get("next_page")
        return out

    def pincode_serviceable(self, pincode: str) -> bool:
        data = self._request("GET", f"/v1/pincodes/{pincode}")
        return bool(data.get("serviceable"))

    # -- writes (all idempotent) --------------------------------------
    def _write(self, awb: str, action: str, path: str, payload: dict, verify_event: str):
        key = idempotency_key(awb, action, payload)
        try:
            return self._request("POST", path, json_body=payload, idem_key=key)
        except TMSError:
            # The response may have been lost after the write succeeded.
            # Read back before declaring failure; never re-book blindly.
            try:
                shipment = self.get_shipment(awb)
            except TMSError:
                raise
            events = [e.get("event") for e in shipment.get("timeline", [])]
            if verify_event in events or shipment.get("opted_out"):
                log.info("TMS write %s for %s confirmed by read-back", action, awb)
                return shipment
            raise

    def schedule_reattempt(self, awb, date, slot, note="Customer confirmed on chat"):
        return self._write(awb, "reattempt", f"/v1/shipments/{awb}/reattempt",
                           {"date": date, "slot": slot, "note": note}, "REATTEMPT_SCHEDULED")

    def update_address(self, awb, line1, landmark, city, pincode):
        return self._write(awb, "address_update", f"/v1/shipments/{awb}/address",
                           {"line1": line1, "landmark": landmark, "city": city, "pincode": pincode},
                           "ADDRESS_UPDATED")

    def switch_to_prepaid(self, awb):
        return self._write(awb, "prepaid", f"/v1/shipments/{awb}/payment-mode",
                           {"mode": "prepaid"}, "PAYMENT_LINK_SENT")

    def confirm_rto(self, awb, reason="Customer refused / did not order"):
        return self._write(awb, "rto", f"/v1/shipments/{awb}/rto",
                           {"reason": reason}, "RTO_CONFIRMED")

    def opt_out(self, awb):
        return self._write(awb, "opt_out", f"/v1/shipments/{awb}/opt-out", {}, "CUSTOMER_OPTED_OUT")
