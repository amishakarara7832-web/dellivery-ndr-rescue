import os
import sys

import httpx

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app.tms import TMSClient  # noqa: E402


def test_write_retries_with_same_idempotency_key():
    keys, calls = [], {"n": 0}

    def handler(request):
        calls["n"] += 1
        keys.append(request.headers.get("Idempotency-Key"))
        if calls["n"] < 3:
            return httpx.Response(500, json={"error": "flaky"})
        return httpx.Response(200, json={"status": "REATTEMPT_SCHEDULED"})

    client = TMSClient("key", "https://tms.test", transport=httpx.MockTransport(handler))
    result = client.schedule_reattempt("AWB1", "2026-12-28", "morning")
    assert result["status"] == "REATTEMPT_SCHEDULED"
    assert len(set(keys)) == 1 and keys[0]


def test_lost_write_response_confirmed_by_readback():
    def handler(request):
        if request.method == "POST":
            return httpx.Response(500, json={"error": "response lost"})
        return httpx.Response(200, json={
            "awb": "AWB1", "status": "REATTEMPT_SCHEDULED", "opted_out": False,
            "timeline": [{"event": "REATTEMPT_SCHEDULED", "detail": "2026-12-28 morning"}]})

    client = TMSClient("key", "https://tms.test", max_retries=2,
                       transport=httpx.MockTransport(handler))
    result = client.schedule_reattempt("AWB1", "2026-12-28", "morning")
    assert result["status"] == "REATTEMPT_SCHEDULED"


def test_pagination():
    pages = {
        "1": {"data": [{"awb": "A1"}], "next_page": 2},
        "2": {"data": [{"awb": "A2"}], "next_page": None},
    }

    def handler(request):
        page = dict(request.url.params)["page"]
        return httpx.Response(200, json=pages[page])

    client = TMSClient("key", "https://tms.test", transport=httpx.MockTransport(handler))
    assert [r["awb"] for r in client.list_open_ndr()] == ["A1", "A2"]
