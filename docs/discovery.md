# Discovery note — Dellivery NDR rescue pilot

*Sources: client brief (Ritu Malhotra, Head of Last-Mile Operations) and the
kick-off call transcript with Ritu, Karan (TMS engineer) and Fatima (NDR desk
lead). Pilot data: 2,000 NDR events, 300 sample conversations.*

## Problem
About 18% of COD shipments fail on the first attempt (an NDR). Each
return-to-origin costs the brand ₹150–200 in two-way freight, brands are
leaving over RTO rates, and the pilot brands' RTO rate is 31%. In the pilot
data the failure mix is: customer not reachable 38%, address issue 23%,
future delivery requested 14%, customer refused 13%, COD not ready 12%.

## Users
- **Customers** who missed a delivery. North India largely replies in
  Hinglish (Roman script); Tamil Nadu in Tamil script; older customers in
  UP/Bihar in Hindi script. Some are angry or abusive; some say they never
  ordered (sometimes true — then we must not fight, we mark RTO).
- **The 40-person NDR desk** in Gurugram, who today call from a spreadsheet,
  reach ~35% of customers, usually after the shipment is already marked
  for return. They need to see every conversation and take over any of them.
- **Ritu (ops head)**, who needs rescued counts and cost per rescued
  shipment (finance threshold: ₹10).
- **Couriers**, who get penalised if a re-attempt is double-booked — so
  idempotent write-backs are a hard requirement, not a nicety.
- **Brands** (2,000 D2C brands), touchy about promises: nobody may promise
  refunds, discounts or free delivery.

## Today's process
Courier marks NDR → row lands in a spreadsheet → desk calls by hand, late →
~35% reached → the rest go RTO. No structured outcome reaches the courier
app, so the next run repeats the same failure (wrong pincode, no landmark,
cash not ready).

## What we built for the pilot
Chat-first rescue within minutes of the failed attempt, in the customer's
language (English, Hinglish, Hindi script, Tamil script), collecting one
structured outcome per conversation — new slot (today to +3 days, no
Sundays), corrected address with house number + landmark + serviceable
6-digit pincode, switch to prepaid (TMS sends the payment link), or RTO —
confirmed back to the customer before anything is written to the TMS.
One reminder if there is no reply, then the conversation goes to the desk;
we do not spam. STOP opts the customer out immediately and permanently.

## Success metrics
- **RTO rate** on pilot brands: 31% → below 24% in 4 weeks (primary).
- **Re-attempt success** above 70%.
- **Median time to resolve** under 2 hours (contact within 30 minutes).
- Supporting: contacted %, response %, rescued % (re-attempt / address /
  prepaid outcomes), outcome accuracy on the 300 sample conversations,
  cost per rescued shipment (target < ₹10; this build is ~₹0, see
  ARCHITECTURE.md), opt-out and abuse-close rates as safety guardrails.

## Scope / non-scope
**In scope:** TMS polling + webhook intake, multilingual conversation
agent, structured outcomes with confirmation, idempotent TMS write-backs,
per-shipment timeline, ops console with filters, takeover and metrics,
PII masking, per-brand config, eval harness.
**Out of scope for the pilot:** real WhatsApp Business API onboarding
(we ship a WhatsApp-style web chat; the channel is an adapter), outbound
voice calls, refunds/discounts of any kind, address changes to a different
city, and training an ML model — the outcome space is small and structured,
so a deterministic agent is safer and auditable.

## Risks and mitigations
- **Flaky TMS** (random 500s, 30 req/min, dropped webhooks, lost write
  responses): client-side rate limiting, retries with backoff, polling as
  the source of truth, deterministic Idempotency-Keys, and read-back
  verification before declaring a write failed.
- **Double-booked re-attempts** penalise couriers: same idempotency key on
  every retry of the same logical write; outcome confirmed with the
  customer before writing.
- **PII / legal:** no phone numbers or addresses in third-party AI logs —
  the agent is deterministic and runs on our server, logs mask PII, and
  STOP calls the TMS opt-out endpoint.
- **Brand promises:** the agent has no refund/discount path at all; a
  discount demand gets a polite refusal plus re-attempt/return choices.
- **Abuse / off-topic:** close politely with no write-back; steer
  off-topic messages back to the delivery.
- **Wrong pincode** (very common): format check, then the TMS pincode
  serviceability endpoint, before the address is written.

## Week-1 rollout measurement
Contact rate and time-to-first-message, response rate by language,
rescued % and RTO rate vs the 31% baseline on pilot brands, re-attempt
success, median resolve time, takeover rate and reasons, and cost per
rescued shipment. If rescued % is high but re-attempt success is low, the
problem is courier execution, not the conversation — that distinction is
the first thing to check.

## Case study that shaped one flow (real customer experience)
A customer ordered a pack of two in purple. What arrived was a single
piece, blue, and slightly damaged. She requested a return; the system
showed "return proceeded". But at the door, the delivery agent refused to
take it: his system showed pack of two, purple, and the item in hand did
not match. She had to go through chat support, explain everything again,
and get the return rescheduled. The failure was not delivery — it was the
record not matching reality, and the courier having no way to accept the
actual item. So the agent has a doorstep-mismatch flow: when a customer
reports wrong colour/quantity or damage, it records what was actually
received, confirms, and writes a courier note with the corrected details
so the pickup matches at the door the first time.
