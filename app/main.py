"""Dellivery NDR Rescue Agent -- FastAPI app.

Surfaces:
  /                     ops console (M5)
  /conversations/{id}   conversation + timeline + human takeover
  /chat/{id}            WhatsApp-style customer web chat
  /api/eval/...         exact test hooks from the brief (env-flagged)
  /api/sync             poll TMS for open NDRs and start conversations
  /api/webhooks/tms     ndr.created webhook receiver (polling is backup)
  /health
"""
import asyncio
import html
import json
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel

from . import db
from .agent import Agent, opening_message, reminder_message
from .config import brand_config, env, env_bool
from .safety import mask_phone, mask_pii
from .tms import DEFAULT_BASE, TMSClient, TMSError

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("app")

TMS_BASE = env("TMS_BASE_URL", DEFAULT_BASE)
REMINDER_AFTER_MIN = int(env("REMINDER_AFTER_MINUTES", "30"))


# ------------------------------------------------------------------ core
def state_of(conv: dict) -> dict:
    state = json.loads(conv.get("state_json") or "{}")
    state.update({
        "awb": conv["awb"], "brand": conv["brand"], "reason_code": conv["reason_code"],
        "language": conv["language"], "status": conv["status"],
        "customer_first_name": conv["customer_first_name"], "city": conv["city"],
    })
    return state


def persist(conv_id: str, state: dict):
    fields = {
        "language": state.get("language") or "en",
        "status": state.get("status") or "open",
        "state": {k: state.get(k) for k in ("pending", "partial", "outcome_hint")},
    }
    if state.get("outcome") is not None:
        fields["outcome"] = state["outcome"]
    if fields["status"] == "resolved":
        fields["resolved_at"] = db.now_iso()
    db.update_conversation(conv_id, **fields)


def make_agent(conv: dict) -> Agent:
    api_key = conv.get("tms_api_key") or env("TMS_API_KEY")
    client = TMSClient(api_key, TMS_BASE) if api_key else None
    awb = conv["awb"]

    def write(action, payload):
        db.add_timeline(awb, conv["id"], "writeback_attempt", action)
        if client is None:
            raise TMSError("No TMS API key configured")
        if action == "reattempt":
            result = client.schedule_reattempt(awb, payload["date"], payload["slot"])
        elif action == "address_update":
            result = client.update_address(awb, payload["line1"], payload.get("landmark") or "",
                                           payload.get("city") or conv.get("city") or "",
                                           payload["pincode"])
        elif action == "prepaid":
            result = client.switch_to_prepaid(awb)
        elif action == "rto":
            result = client.confirm_rto(awb, payload.get("note") or "Customer refused / did not order")
        elif action == "opt_out":
            result = client.opt_out(awb)
        else:
            raise TMSError(f"Unknown action {action}")
        db.add_timeline(awb, conv["id"], "writeback_success", action)
        return {"status": result.get("status"), "next_attempt": result.get("next_attempt"),
                "payment_link": result.get("payment_link")}

    def pincode_ok(pin):
        return client.pincode_serviceable(pin) if client else True

    cfg = brand_config(conv.get("brand"))
    return Agent(write=write, pincode_ok=pincode_ok, allowed_actions=cfg["allowed_actions"])


def start_conversation(ndr: dict, api_key: str | None) -> dict:
    customer = ndr.get("customer") or {}
    address = ndr.get("address") or {}
    first_name = (customer.get("name") or "").split(" ")[0]
    conv = db.create_conversation(
        awb=ndr["awb"], ndr_id=ndr.get("ndr_id"), brand=ndr.get("brand"),
        reason_code=ndr.get("reason_code"),
        language=customer.get("preferred_language") or "en",
        customer_first_name=first_name,
        phone_masked=mask_phone(customer.get("phone")),
        city=address.get("city"), cod_amount=ndr.get("cod_amount"),
        tms_api_key=api_key, state={"pending": None, "partial": {}})
    state = state_of(conv)
    opening = opening_message(state)
    db.add_message(conv["id"], "agent", opening)
    db.add_timeline(conv["awb"], conv["id"], "ndr_received", ndr.get("reason_code") or "")
    db.add_timeline(conv["awb"], conv["id"], "conversation_started", state["language"])
    conv["opening"] = opening
    return conv


def handle_customer_message(conv: dict, text: str) -> list[str]:
    db.add_message(conv["id"], "customer", text)
    db.update_conversation(conv["id"], customer_replied=1)
    db.add_timeline(conv["awb"], conv["id"], "customer_message", mask_pii(text)[:120])
    state = state_of(conv)
    replies = make_agent(conv).handle(state, text)
    for reply in replies:
        db.add_message(conv["id"], "agent", reply)
    if state.get("outcome") and state["outcome"].get("write_status") == "success":
        db.add_timeline(conv["awb"], conv["id"], "outcome", state["outcome"].get("action", ""))
        note = courier_note(state["outcome"])
        state["outcome"]["courier_note"] = note
        db.add_timeline(conv["awb"], conv["id"], "courier_note", note)
    persist(conv["id"], state)
    return replies


def courier_note(outcome: dict) -> str:
    """One-line instruction the courier sees on the next run."""
    action = outcome.get("action")
    if outcome.get("mismatch"):
        return "Return pickup: item differs from system record - accept actual item, see mismatch note."
    if action == "reattempt":
        return f"Re-attempt {outcome.get('date')} {outcome.get('slot')}; call customer on arrival."
    if action == "address_update":
        return f"New address confirmed; landmark: {outcome.get('landmark') or 'ask customer'}."
    if action == "prepaid":
        return "Switched to prepaid; do not collect cash."
    if action == "rto":
        return "Customer refused; collect and return to brand."
    return ""


def priority_score(conv: dict) -> int:
    """Rescue-first queue: money at risk + failure type + waiting time."""
    score = 0
    score += min((conv.get("cod_amount") or 0) // 100, 20)
    score += {"CUSTOMER_REFUSED": 5, "ADDRESS_ISSUE": 8, "COD_NOT_READY": 6,
              "CUSTOMER_NOT_REACHABLE": 10, "FUTURE_DELIVERY_REQUESTED": 4}.get(conv.get("reason_code"), 5)
    try:
        age_h = (datetime.now(timezone.utc) - datetime.fromisoformat(conv["created_at"])).total_seconds() / 3600
        score += min(int(age_h), 24)
    except Exception:
        pass
    if conv.get("status") in ("resolved", "closed", "opted_out"):
        score = 0
    return score


def send_reminder(conv: dict) -> bool:
    """One reminder only, then hand to ops (per client brief)."""
    if conv["reminder_count"] >= 1 or conv["customer_replied"]:
        return False
    if conv["status"] not in ("open", "awaiting_confirmation"):
        return False
    msg = reminder_message(state_of(conv))
    db.add_message(conv["id"], "agent", msg)
    db.update_conversation(conv["id"], reminder_count=1)
    db.add_timeline(conv["awb"], conv["id"], "reminder_sent", "")
    return True


async def reminder_loop():
    while True:
        await asyncio.sleep(60)
        try:
            now = datetime.now(timezone.utc)
            for conv in db.list_conversations(limit=500):
                if conv["status"] not in ("open", "awaiting_confirmation"):
                    continue
                age_min = (now - datetime.fromisoformat(conv["updated_at"])).total_seconds() / 60
                if age_min >= REMINDER_AFTER_MIN and not conv["customer_replied"]:
                    if conv["reminder_count"] == 0:
                        send_reminder(conv)
                    else:
                        db.update_conversation(conv["id"], status="handed_to_ops")
                        db.add_timeline(conv["awb"], conv["id"], "handed_to_ops", "no reply after reminder")
        except Exception:
            log.exception("reminder loop error")


def seed_demo():
    if db.list_conversations(limit=1):
        return
    demos = [
        ("DEMO100001", "Bewakoof", "CUSTOMER_NOT_REACHABLE", "hinglish", "Aarav", "Mumbai"),
        ("DEMO100002", "boAt", "ADDRESS_ISSUE", "en", "Priya", "Pune"),
        ("DEMO100003", "Mamaearth", "COD_NOT_READY", "hi", "Rahul", "Lucknow"),
        ("DEMO100004", "Plum", "CUSTOMER_REFUSED", "en", "Sneha", "Delhi"),
        ("DEMO100005", "Snitch", "FUTURE_DELIVERY_REQUESTED", "ta", "Karthik", "Chennai"),
    ]
    for awb, brand, reason, lang, name, city in demos:
        start_conversation({"awb": awb, "brand": brand, "reason_code": reason,
                            "customer": {"name": name, "phone": "9000000000",
                                         "preferred_language": lang},
                            "address": {"city": city}, "cod_amount": 749}, None)


@asynccontextmanager
async def lifespan(app):
    db.init_db()
    if env_bool("SEED_DEMO", True):
        seed_demo()
    task = asyncio.create_task(reminder_loop())
    yield
    task.cancel()


app = FastAPI(title="Dellivery NDR Rescue Agent", lifespan=lifespan)


# ------------------------------------------------------------------ eval
class EvalStart(BaseModel):
    awb: str
    tms_api_key: str


class EvalMessage(BaseModel):
    text: str


def require_eval():
    if not env_bool("ENABLE_EVAL_ENDPOINTS", False):
        raise HTTPException(404, "Eval endpoints disabled")


@app.post("/api/eval/conversations")
def eval_start(body: EvalStart):
    require_eval()
    client = TMSClient(body.tms_api_key, TMS_BASE)
    try:
        ndr = client.get_ndr_by_awb(body.awb)
    except TMSError as exc:
        raise HTTPException(502, f"TMS read failed: {exc}") from exc
    if not ndr:
        raise HTTPException(404, "NDR not found for AWB")
    conv = start_conversation(ndr, body.tms_api_key)
    return {"conversation_id": conv["id"], "messages": [{"text": conv["opening"]}]}


@app.post("/api/eval/conversations/{cid}/messages")
def eval_message(cid: str, body: EvalMessage):
    require_eval()
    conv = db.get_conversation(cid)
    if not conv:
        raise HTTPException(404, "Conversation not found")
    replies = handle_customer_message(conv, body.text)
    return {"messages": [{"text": r} for r in replies]}


# ------------------------------------------------------------- sync/hooks
@app.post("/api/sync")
def sync(limit: int = 50):
    api_key = env("TMS_API_KEY")
    if not api_key:
        raise HTTPException(400, "TMS_API_KEY not configured")
    client = TMSClient(api_key, TMS_BASE)
    created = 0
    existing = {c["awb"] for c in db.list_conversations(limit=10000)}
    for ndr in client.list_open_ndr(max_pages=max(1, limit // 50 + 1)):
        if created >= limit:
            break
        if ndr["awb"] in existing:
            continue
        start_conversation(ndr, api_key)
        created += 1
    return {"created": created}


@app.post("/api/webhooks/tms")
async def tms_webhook(request: Request):
    payload = await request.json()
    ndr = payload.get("ndr") or payload.get("data") or payload
    if ndr.get("awb"):
        start_conversation(ndr, env("TMS_API_KEY") or None)
        return {"ok": True}
    return JSONResponse({"ok": False, "error": "no awb"}, status_code=400)


@app.get("/health")
def health():
    return {"status": "ok", "metrics": db.metrics()}


# ------------------------------------------------------------------- ops
def esc(x):
    return html.escape(str(x or ""))


PAGE = """<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Dellivery NDR Rescue</title>
<style>
body{font-family:system-ui,Arial,sans-serif;margin:0;background:#f4f6f8;color:#17202a}
header{background:#123c69;color:#fff;padding:16px 24px}header a{color:#fff;text-decoration:none}
main{max-width:1100px;margin:20px auto;padding:0 16px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px}
.card{background:#fff;border-radius:10px;padding:16px;box-shadow:0 1px 3px #0002}
.card b{font-size:28px;display:block}
table{width:100%;border-collapse:collapse;background:#fff;border-radius:10px;overflow:hidden}
th,td{padding:10px;border-bottom:1px solid #e5e8eb;text-align:left;font-size:14px}
.badge{background:#e8f0fe;border-radius:12px;padding:2px 9px;font-size:12px}
.msg{max-width:75%;padding:10px 14px;border-radius:14px;margin:8px 0;white-space:pre-wrap}
.agent,.human{background:#dcf8c6;margin-left:auto}.customer{background:#fff}
input,select,button{padding:9px;border:1px solid #ccd;border-radius:8px}
button{background:#123c69;color:#fff;border:0;cursor:pointer}
.filters{display:flex;gap:8px;flex-wrap:wrap;margin:16px 0}
small{color:#667}
</style></head><body><header><a href="/"><b>Dellivery NDR Rescue</b> · Ops Console</a></header>
<main>{body}</main></body></html>"""


@app.get("/", response_class=HTMLResponse)
def console(status: str = "", reason: str = "", brand: str = "", search: str = ""):
    m = db.metrics()
    convs = db.list_conversations(status or None, reason or None, brand or None, search or None)
    convs.sort(key=priority_score, reverse=True)  # rescue-first queue
    cards = "".join(
        f'<div class="card"><small>{label}</small><b>{value}</b></div>'
        for label, value in [
            ("Contacted", m["contacted"]), ("Resolved", m["resolved"]),
            ("Rescued", m["rescued"]), ("Rescued %", f'{m["rescued_pct"]}%'),
            ("Median min to resolve", m["median_minutes_to_resolve"] or "-"),
            ("Cost / rescued", f'₹{m["cost_per_rescued_inr"]:.2f}'),
            ("Est. money saved", f'₹{m["rescued"] * 175}'),
            ("Open", m["open"]), ("Handed to ops", m["handed_to_ops"])])
    rows = "".join(
        f'<tr><td><a href="/conversations/{c["id"]}">{esc(c["awb"])}</a></td>'
        f'<td>{esc(c["brand"])}</td><td>{esc(c["reason_code"])}</td>'
        f'<td>{esc(c["customer_first_name"])}<br><small>{esc(c["phone_masked"])}</small></td>'
        f'<td>{esc(c["language"])}</td><td><span class="badge">{esc(c["status"])}</span></td>'
        f'<td><a href="/chat/{c["id"]}">customer chat</a></td></tr>' for c in convs)
    body = f"""<div class="cards">{cards}</div>
    <form class="filters" method="get">
      <input name="search" placeholder="Search AWB / brand / name" value="{esc(search)}">
      <select name="status"><option value="">All statuses</option>
      {''.join(f'<option {"selected" if status==s else ""}>{s}</option>' for s in
               ["open","awaiting_confirmation","resolved","closed","opted_out","handed_to_ops","human_takeover"])}</select>
      <select name="reason"><option value="">All reasons</option>
      {''.join(f'<option {"selected" if reason==s else ""}>{s}</option>' for s in
               ["CUSTOMER_NOT_REACHABLE","ADDRESS_ISSUE","COD_NOT_READY","CUSTOMER_REFUSED","FUTURE_DELIVERY_REQUESTED"])}</select>
      <input name="brand" placeholder="Brand" value="{esc(brand)}">
      <button>Filter</button></form>
    <table><tr><th>AWB</th><th>Brand</th><th>Reason</th><th>Customer</th><th>Lang</th><th>Priority</th><th>Status</th><th></th></tr>
    {rows or '<tr><td colspan="8">No conversations yet. POST /api/sync to poll the TMS.</td></tr>'}</table>"""
    return PAGE.replace("{body}", body)


@app.get("/conversations/{cid}", response_class=HTMLResponse)
def conversation_page(cid: str):
    conv = db.get_conversation(cid)
    if not conv:
        raise HTTPException(404, "Conversation not found")
    msgs = "".join(f'<div class="msg {esc(m["sender"])}"><small>{esc(m["sender"])}</small><br>{esc(m["text"])}</div>'
                   for m in db.list_messages(cid))
    timeline = "".join(f'<tr><td>{esc(e["created_at"])}</td><td>{esc(e["event"])}</td><td>{esc(e["detail"])}</td></tr>'
                       for e in db.list_timeline(conv["awb"]))
    body = f"""<h2>{esc(conv['awb'])} · {esc(conv['brand'])}</h2>
    <p>{esc(conv['reason_code'])} · {esc(conv['customer_first_name'])} · {esc(conv['phone_masked'])}
    · <span class="badge">{esc(conv['status'])}</span> · <a href="/chat/{cid}">customer chat</a></p>
    <div>{msgs}</div>
    <form method="post" action="/conversations/{cid}/takeover" style="display:inline">
      <button>Human takeover</button></form>
    <form method="post" action="/conversations/{cid}/resume" style="display:inline">
      <button>Resume agent</button></form>
    <form method="post" action="/conversations/{cid}/reminder" style="display:inline">
      <button>Send one reminder</button></form>
    <form method="post" action="/conversations/{cid}/reply" style="margin-top:12px">
      <input name="text" placeholder="Reply as human agent" style="width:70%" required>
      <button>Send</button></form>
    <h3>Shipment timeline</h3>
    <table><tr><th>Time</th><th>Event</th><th>Detail</th></tr>{timeline}</table>"""
    return PAGE.replace("{body}", body)


@app.post("/conversations/{cid}/takeover")
def takeover(cid: str):
    conv = db.get_conversation(cid)
    db.update_conversation(cid, status="human_takeover")
    db.add_timeline(conv["awb"], cid, "human_takeover", "")
    return RedirectResponse(f"/conversations/{cid}", status_code=303)


@app.post("/conversations/{cid}/resume")
def resume(cid: str):
    conv = db.get_conversation(cid)
    db.update_conversation(cid, status="open")
    db.add_timeline(conv["awb"], cid, "agent_resumed", "")
    return RedirectResponse(f"/conversations/{cid}", status_code=303)


@app.post("/conversations/{cid}/reminder")
def reminder(cid: str):
    send_reminder(db.get_conversation(cid))
    return RedirectResponse(f"/conversations/{cid}", status_code=303)


@app.post("/conversations/{cid}/reply")
def human_reply(cid: str, text: str = Form(...)):
    conv = db.get_conversation(cid)
    db.add_message(cid, "human", text)
    db.update_conversation(cid, status="human_takeover")
    db.add_timeline(conv["awb"], cid, "human_message", mask_pii(text)[:120])
    return RedirectResponse(f"/conversations/{cid}", status_code=303)


@app.get("/chat/{cid}", response_class=HTMLResponse)
def chat_page(cid: str):
    conv = db.get_conversation(cid)
    if not conv:
        raise HTTPException(404, "Conversation not found")
    msgs = "".join(f'<div class="msg {"customer" if m["sender"]=="customer" else "agent"}">{esc(m["text"])}</div>'
                   for m in db.list_messages(cid) if m["sender"] != "system")
    quick = {
        "en": ["Tomorrow morning", "Tomorrow evening", "Pay online", "Return it"],
        "hinglish": ["Kal subah", "Kal shaam", "Online pay karna hai", "Wapas le jao"],
        "hi": ["कल सुबह", "कल शाम", "ऑनलाइन भुगतान करना है", "वापस ले जाइए"],
        "ta": ["நாளை காலை", "நாளை மாலை", "ஆன்லைனில் செலுத்தலாம்", "திருப்பி அனுப்புங்கள்"],
    }.get(conv["language"], ["Tomorrow morning", "Tomorrow evening", "Pay online", "Return it"])
    buttons = "".join(
        f'<form method="post" action="/chat/{cid}/send" style="display:inline">'
        f'<input type="hidden" name="text" value="{esc(q)}"><button>{esc(q)}</button></form> '
        for q in quick)
    body = f"""<h2>Dellivery delivery help</h2><p><small>{esc(conv['brand'])} · {esc(conv['awb'])}</small></p>
    <div>{msgs}</div>
    <div style="margin:12px 0">{buttons}</div>
    <form method="post" action="/chat/{cid}/send">
      <input name="text" placeholder="Type your reply" style="width:75%" required autofocus>
      <button>Send</button></form>
    <p><small>Reply STOP to opt out.</small></p>"""
    return PAGE.replace("{body}", body)


@app.post("/chat/{cid}/send")
def chat_send(cid: str, text: str = Form(...)):
    conv = db.get_conversation(cid)
    if not conv:
        raise HTTPException(404, "Conversation not found")
    handle_customer_message(conv, text)
    return RedirectResponse(f"/chat/{cid}", status_code=303)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))
