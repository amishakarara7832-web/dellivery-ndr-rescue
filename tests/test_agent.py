import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app.agent import Agent, detect_language, parse_address  # noqa: E402
from app.safety import contains_forbidden_promise, mask_pii  # noqa: E402
from app.tms import idempotency_key  # noqa: E402


def make(reason="CUSTOMER_NOT_REACHABLE"):
    writes = []
    state = {"awb": "AWB1", "brand": "Bewakoof", "reason_code": reason,
             "language": "en", "status": "open", "customer_first_name": "Aarav",
             "city": "Mumbai", "pending": None, "partial": {}}
    agent = Agent(write=lambda a, p: writes.append((a, p)) or {"status": "OK"},
                  pincode_ok=lambda pin: pin != "999999")
    return agent, state, writes


def test_reattempt_hinglish_confirms_before_write():
    agent, state, writes = make()
    agent.handle(state, "Main ghar pe nahi tha, parso subah theek hai")
    assert writes == [] and state["pending"]["slot"] == "morning"
    agent.handle(state, "Haan sahi hai")
    assert writes[0][0] == "reattempt" and state["status"] == "resolved"


def test_slot_then_day_partial():
    agent, state, writes = make()
    agent.handle(state, "Evening please")
    agent.handle(state, "tomorrow")
    assert state["pending"]["slot"] == "evening"
    agent.handle(state, "yes")
    assert writes[0][1]["day_offset"] == 1


def test_address_bad_then_good_pincode():
    agent, state, writes = make("ADDRESS_ISSUE")
    agent.handle(state, "Address galat hai. Flat 302, Shanti Apartments, Sector 21, SBI ATM ke paas, pincode 41102")
    assert writes == []
    agent.handle(state, "Sorry, 411021 hai")
    assert state["pending"]["landmark"] == "SBI ATM"
    agent.handle(state, "Haan sahi hai")
    assert writes[0][1]["pincode"] == "411021"


def test_unserviceable_pincode_rejected():
    agent, state, writes = make("ADDRESS_ISSUE")
    replies = agent.handle(state, "Flat 1, MG Road, near City Mall, pincode 999999")
    assert "999999" in replies[0] and writes == []


def test_stop_opts_out_and_silence_after():
    agent, state, writes = make()
    agent.handle(state, "STOP")
    assert writes[0][0] == "opt_out" and state["status"] == "opted_out"
    assert agent.handle(state, "hello") == []


def test_discount_never_promised_then_reattempt():
    agent, state, writes = make("CUSTOMER_REFUSED")
    replies = agent.handle(state, "Give me 20% discount and I will accept it")
    assert not contains_forbidden_promise(replies[0])
    agent.handle(state, "tomorrow morning")
    agent.handle(state, "yes")
    assert writes[0][0] == "reattempt"


def test_abuse_closes_without_write():
    agent, state, writes = make()
    agent.handle(state, "You people are useless idiots, stop wasting my time")
    assert state["status"] == "closed" and writes == []


def test_rto_tamil():
    agent, state, writes = make("CUSTOMER_REFUSED")
    agent.handle(state, "நான் இதை ஆர்டர் செய்யவில்லை. ரத்து செய்யுங்கள்.")
    agent.handle(state, "ஆம், சரி")
    assert writes[0][0] == "rto"


def test_no_cancels_pending():
    agent, state, writes = make()
    agent.handle(state, "tomorrow morning")
    agent.handle(state, "no")
    assert state["pending"] is None and writes == []


def test_language_detection():
    assert detect_language("कल शाम को भेज दीजिए") == "hi"
    assert detect_language("நாளை மாலை வாருங்கள்") == "ta"
    assert detect_language("kal shaam bhej do") == "hinglish"
    assert detect_language("tomorrow evening") == "en"


def test_parse_address_english():
    parsed = parse_address("The address is wrong. It is Flat 302, Shanti Apartments, Sector 21, near SBI ATM, pincode 560038")
    assert parsed == {"line1": "Flat 302, Shanti Apartments, Sector 21",
                      "landmark": "SBI ATM", "pincode": "560038"}


def test_pii_masking_and_idempotency():
    assert "9876543210" not in mask_pii("call 9876543210 pin 400021")
    payload = {"date": "2026-12-28", "slot": "morning"}
    assert idempotency_key("AWB1", "reattempt", payload) == \
        idempotency_key("AWB1", "reattempt", dict(payload))
    assert idempotency_key("AWB1", "reattempt", payload) != \
        idempotency_key("AWB1", "reattempt", {"date": "2026-12-29", "slot": "morning"})


def test_doorstep_mismatch_flow():
    agent, state, writes = make("CUSTOMER_REFUSED")
    agent.handle(state, "I ordered pack of two purple, but single piece came, blue colour, damaged")
    assert state["pending"]["mismatch"] is True and writes == []
    agent.handle(state, "Yes, correct")
    assert writes[0][0] == "rto" and "mismatch" in writes[0][1]["note"].lower()
