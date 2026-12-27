# Dellivery NDR Rescue Agent

WhatsApp-style chat agent that rescues failed COD deliveries (NDRs) for
Dellivery: it reaches the customer in their language (English, Hinglish,
Hindi script, Tamil script), collects a structured outcome — new delivery
slot, corrected address, switch to prepaid, or return — confirms it back,
and writes it to the Dellivery TMS idempotently. An ops console shows every
conversation, per-shipment timelines, human takeover, and rescue metrics.

Built for the India AI Open Round 2 (FDE Build). Discovery: `docs/discovery.md`.
Design and trade-offs: `ARCHITECTURE.md`.

## Run locally
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # fill TMS_API_KEY if you have one
ENABLE_EVAL_ENDPOINTS=true uvicorn app.main:app --reload --port 8000
```
Open http://localhost:8000 — the ops console (seeded with 5 demo
conversations). Click a conversation, or open its customer chat link and
reply as the customer, e.g. `kal shaam bhej do`, then `haan sahi hai`.

No login is required for the demo console. If `TMS_API_KEY` is set,
`POST /api/sync?limit=50` polls the TMS for open NDRs and starts
conversations for them.

## Environment variables
| Variable | Meaning |
|---|---|
| `ENABLE_EVAL_ENDPOINTS` | `true` enables the exact eval test hooks below |
| `TMS_BASE_URL` | TMS sandbox base URL (default: the hosted sandbox) |
| `TMS_API_KEY` | Key for sync/webhook flows (eval calls pass their own key) |
| `DATABASE_PATH` | SQLite file path (default `data/app.db`) |
| `REMINDER_AFTER_MINUTES` | No-reply reminder delay (default 30, one reminder only) |
| `SEED_DEMO` | Seed 5 demo conversations on an empty DB (default true) |
| `PORT` | Port to listen on (default 8000) |

## Eval test hooks (exact, env-flagged)
```bash
curl -X POST $BASE/api/eval/conversations \
  -H 'Content-Type: application/json' \
  -d '{"awb": "<awb>", "tms_api_key": "<key>"}'
# -> {"conversation_id": "...", "messages": [{"text": "..."}]}

curl -X POST $BASE/api/eval/conversations/<id>/messages \
  -H 'Content-Type: application/json' -d '{"text": "kal subah aa jao"}'
# -> {"messages": [{"text": "..."}]}   (after any TMS write-back)
```

## Tests and evaluation
```bash
pip install pytest
python -m pytest tests -q                 # agent + TMS client unit tests
python scripts/eval_harness.py            # 300 sample conversations
TMS_API_KEY=<key> PYTHONPATH=. python scripts/live_smoke.py   # live TMS flows
```

Eval harness result on the 300 sample conversations: **300/300 outcome
accuracy** (en 94/94, hinglish 88/88, hi 69/69, ta 49/49), cost per
rescued shipment **₹0.00** (deterministic agent, no third-party AI calls).

## Feature status
- [x] M1 Discovery note (`docs/discovery.md`)
- [x] M2 TMS client: retries + backoff, rate limiting, pagination, idempotent write-backs
- [x] M3 Conversation agent: per-reason openings, 4 languages, structured outcomes, confirm-back, one reminder, polite close on refusal/abuse
- [x] M4 Write-backs (re-attempt, address, prepaid, RTO, opt-out) + per-shipment timeline
- [x] M5 Ops console: live list + filters, conversation view, human takeover, metrics (contacted, resolved, rescued %, time to resolve)
- [x] M6 Safety: PII masked in logs, no refund/discount promises, STOP opts out
- [x] G1 Eval harness on 300 sample conversations + ₹ cost per rescued shipment
- [x] G2 Per-brand config (tone, allowed actions, languages) in `app/config.py`
- [x] Bonus: pincode serviceability check before address write; Hindi-script and Tamil-script replies
- [x] Unique: rescue-first priority queue (money at risk + failure type + wait time), estimated money-saved metric, quick-reply buttons in the customer chat, one-line courier note per outcome, and a doorstep-mismatch flow (wrong colour/quantity/damaged item) from a real customer case study in `docs/discovery.md`
- [ ] Bonus: outbound voice call for no-reply customers (not built; one reminder + ops handover instead)

## AI usage log
Built with AI pair-programming assistance (Muse) under my direction:
problem analysis, architecture choices, and code were reviewed, tested
against the TMS sandbox, and are explained in `ARCHITECTURE.md`. The
running agent itself makes no third-party AI calls, so no customer data
leaves the server.
