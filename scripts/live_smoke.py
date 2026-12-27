"""Live smoke test against the real TMS sandbox (needs TMS_API_KEY env)."""
import os
import time

import httpx
from fastapi.testclient import TestClient

from app.main import app

BASE = os.environ.get("TMS_BASE_URL", "https://d2fx6o52qv8n2b.cloudfront.net")
KEY = os.environ["TMS_API_KEY"]
H = {"Authorization": f"Bearer {KEY}"}


def retry(fn):
    for _ in range(6):
        try:
            r = fn()
            if r.status_code < 500:
                return r
        except Exception as exc:
            print("retry", type(exc).__name__)
        time.sleep(2)
    return r


CASES = [
    ("CUSTOMER_NOT_REACHABLE", ["Main ghar pe nahi tha, parso subah theek hai", "Haan sahi hai"]),
    ("ADDRESS_ISSUE", ["Address galat hai. Flat 302, Shanti Apartments, Sector 21, SBI ATM ke paas, pincode 41102",
                       "Sorry, 411021 hai", "Haan sahi hai"]),
    ("COD_NOT_READY", ["Cash nahi tha. Online pay kar sakta hoon kya?", "Haan sahi hai"]),
    ("CUSTOMER_REFUSED", ["I never ordered this. Cancel it.", "Yes, correct"]),
    ("CUSTOMER_NOT_REACHABLE", ["STOP"]),
]

with TestClient(app) as c:
    print("health", c.get("/health").status_code, "console", c.get("/").status_code)
    for reason, turns in CASES:
        r = retry(lambda: httpx.post(BASE + "/v1/sandbox/ndr", headers=H, timeout=15,
                                     json={"reason_code": reason, "language": "hinglish",
                                           "customer_name": "Test Customer"}))
        awb = r.json()["awb"]
        print("\n", reason, awb)
        r = c.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": KEY})
        print("start", r.status_code, r.json())
        cid = r.json()["conversation_id"]
        for turn in turns:
            r = c.post(f"/api/eval/conversations/{cid}/messages", json={"text": turn})
            print(">", turn, "\n<", r.json())
        r = retry(lambda: httpx.get(BASE + f"/v1/shipments/{awb}", headers=H, timeout=15))
        print("TMS:", r.text[:700])
    print("\nmetrics", c.get("/health").json()["metrics"])
