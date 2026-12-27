"""Eval harness (G1): run the agent over the 300 sample conversations.

Usage: python scripts/eval_harness.py [data/sample_conversations.jsonl]
Writes are mocked (no TMS calls); pincode check accepts any 6-digit pin.
Reports outcome accuracy overall, by language and by action, plus the
cost per rescued shipment (deterministic agent => Rs 0 LLM cost).
"""
import collections
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app.agent import Agent  # noqa: E402


def run_one(conv):
    state = {"awb": "EVALAWB", "brand": conv["brand"], "reason_code": conv["reason_code"],
             "language": "en", "status": "open", "customer_first_name": "Customer",
             "city": conv["city"], "pending": None, "partial": {}}
    writes = []
    agent = Agent(write=lambda a, p: writes.append((a, p)) or {"status": "OK"},
                  pincode_ok=lambda pin: True)
    replies = []
    for turn in conv["customer_turns"]:
        replies = agent.handle(state, turn)
    gold = conv["gold"]["action"]
    if not conv["customer_turns"]:
        return gold == "no_reply", "no_reply"
    if writes:
        action, payload = writes[-1]
        if gold == "reattempt":
            ok = payload.get("day_offset") == conv["gold"]["day_offset"] and \
                payload.get("slot") == conv["gold"]["slot"]
            return ok, action
        if gold == "address_update":
            ok = payload.get("line1") == conv["gold"]["line1"] and \
                payload.get("landmark") == conv["gold"]["landmark"] and \
                payload.get("pincode") == conv["gold"]["pincode"]
            return ok, action
        return action == gold, action
    # No write: behaviour outcomes
    hint = state.get("outcome_hint") or (state.get("outcome") or {}).get("action")
    if state["status"] == "opted_out":
        return gold == "opt_out", "opt_out"
    if state["status"] == "closed":
        return gold == "close_politely", "close_politely"
    return hint == gold, hint or "none"


def main(path):
    convs = [json.loads(line) for line in open(path, encoding="utf-8")]
    total = correct = 0
    by_lang, by_action = collections.defaultdict(lambda: [0, 0]), collections.defaultdict(lambda: [0, 0])
    failures = []
    for conv in convs:
        ok, got = run_one(conv)
        total += 1
        correct += ok
        by_lang[conv["language"]][0] += ok
        by_lang[conv["language"]][1] += 1
        by_action[conv["gold"]["action"]][0] += ok
        by_action[conv["gold"]["action"]][1] += 1
        if not ok:
            failures.append((conv["conversation_id"], conv["gold"]["action"], got, conv["customer_turns"]))
    print(f"Outcome accuracy: {correct}/{total} = {100*correct/total:.1f}%")
    print("\nBy language:")
    for lang, (c, n) in sorted(by_lang.items()):
        print(f"  {lang:9s} {c}/{n} = {100*c/n:.1f}%")
    print("\nBy gold action:")
    for action, (c, n) in sorted(by_action.items()):
        print(f"  {action:16s} {c}/{n} = {100*c/n:.1f}%")
    rescued = sum(1 for c in convs if c["gold"]["action"] in ("reattempt", "address_update", "prepaid"))
    print(f"\nRescued in sample: {rescued}; LLM cost per rescued shipment: Rs 0.00 "
          f"(deterministic agent, no third-party AI calls)")
    if failures:
        print(f"\nFailures ({len(failures)}):")
        for f in failures[:20]:
            print(" ", f)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "data/sample_conversations.jsonl")
