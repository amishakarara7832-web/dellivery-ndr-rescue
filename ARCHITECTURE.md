# Architecture — Dellivery NDR Rescue Agent

## Diagram

```
                 +---------------------- Dellivery TMS (sandbox) ----------------------+
                 |  GET /v1/ndr (paginated)   GET /v1/shipments/{awb}                  |
                 |  POST reattempt/address/payment-mode/rto/opt-out (Idempotency-Key) |
                 |  GET /v1/pincodes/{pin}    POST /v1/webhooks                       |
                 +----^-------------------------------------------^-------------------+
                      | poll (source of truth)                    | write-backs
                      | webhook (fast path, may drop)             | (idempotent)
                 +----+-------------------------------------------+-------------------+
                 |  FastAPI app (one service)                                        |
                 |                                                                   |
   customer ---> |  /chat/{id}  WhatsApp-style web chat                              |
   (browser)     |       |                                                           |
                 |       v                                                           |
   eval tests -> |  /api/eval/conversations[/{id}/messages]  (exact test hooks)      |
                 |       |                                                           |
                 |       v                                                           |
                 |  Conversation agent (app/agent.py)                                |
                 |  deterministic state machine, en/hinglish/hi/ta,                  |
                 |  collect -> confirm -> write                                      |
                 |       |                                                           |
                 |       v                                                           |
                 |  TMS client (app/tms.py): rate limit, retry+backoff,              |
                 |  idempotency keys, read-back verification                         |
                 |                                                                   |
   ops desk ---> |  /  ops console: filters, metrics, conversation, takeover         |
                 |  SQLite: conversations, messages, per-shipment timeline           |
                 +-------------------------------------------------------------------+
```

## Key decision: deterministic agent, not an LLM
The outcome space is small and structured (slot / address / prepaid / RTO /
opt-out), and the client constraints point the same way: no customer PII in
third-party AI logs (legal), cost per rescued shipment under ₹10 (finance),
and automated tests that check exact outcomes in four languages. A
multilingual rule-based state machine is testable (300/300 on the sample
conversations), auditable line by line, and costs ~₹0 per rescue. The
trade-off is coverage of truly free-form phrasing; the mitigation is a
clarifying question with structured choices and human takeover in the
console. If an LLM is added later, `app/safety.mask_pii` is the gate every
prompt must pass, and the LLM may only *classify* into the same structured
outcomes — never write to the TMS directly.

## Data model (SQLite)
- `conversations`: id, awb, ndr_id, brand, reason_code, language, status
  (open / awaiting_confirmation / resolved / closed / opted_out /
  handed_to_ops / human_takeover), customer first name, masked phone,
  city, COD amount, agent state (pending outcome, partial answers),
  outcome JSON, reminder count, timestamps.
- `messages`: every agent / customer / human message, in order.
- `timeline`: per-shipment event log (NDR received, conversation started,
  customer message, write-back attempt/success, outcome, reminder,
  takeover, handed to ops) — the audit trail ops asked for.

Only the customer's first name and a masked phone are stored; the full
phone/address from the TMS are never persisted or logged.

## TMS integration defences (the sandbox is flaky on purpose)
1. **Rate limiting:** client-side spacing at 28 req/min per API key
   (cap is 30), honouring `Retry-After` on 429.
2. **Retries:** exponential backoff with a cap on 429 / 5xx / timeouts.
3. **Idempotency:** every write carries a deterministic
   `Idempotency-Key = hash(awb, action, payload)`, reused across retries,
   so a lost response can never double-book a re-attempt.
4. **Read-back verification:** if a write still fails after retries, we
   `GET /v1/shipments/{awb}` and treat the write as done if the TMS
   timeline already shows it (the "response lost after success" case).
5. **Polling over webhooks:** the webhook is a fast path; `POST /api/sync`
   polls the paginated NDR feed as the source of truth.

## Conversation flow
Opening message is specific to the failure reason and the customer's
preferred language. The agent then, in priority order: honours STOP
(opt-out write, one confirmation, silence after), closes politely on
abuse (no write-back), confirms a pending outcome on yes / cancels on no,
rejects incomplete or unserviceable pincodes, refuses discount/refund
demands without promising anything, redirects off-topic messages, and
collects address / prepaid / RTO / re-attempt outcomes. Partial answers
(day without slot, address without pincode) are remembered across turns.
Re-attempt dates are today to +3 days IST, never Sunday. Nothing is
written to the TMS before the customer confirms the outcome back.
One reminder after 30 minutes of no reply, then hand to ops.

## Trade-offs
- **SQLite, one service:** right-sized for a 5-day pilot and a single
  deploy; the schema ports to Postgres unchanged when volume demands it.
- **Web chat instead of WhatsApp API:** WhatsApp Business onboarding
  cannot finish inside the pilot window; the channel is isolated behind
  `/chat/{id}` and the eval hooks, so a WhatsApp/Telegram/Twilio adapter
  is a new front door, not a rewrite.
- **Confirm-before-write adds a turn:** deliberate — a wrong reschedule
  costs more (courier penalties, another failed attempt) than one extra
  message, and the sample conversations show customers confirming.
- **Per-brand config** (`app/config.py`): tone, allowed actions and
  languages per brand, defaulting to all actions in all four languages.

## Evaluation
`scripts/eval_harness.py` runs the agent over the 300 sample
conversations and reports outcome accuracy overall / by language / by
action, plus cost per rescued shipment. `scripts/live_smoke.py` runs the
five outcome flows end to end against the real TMS sandbox.
