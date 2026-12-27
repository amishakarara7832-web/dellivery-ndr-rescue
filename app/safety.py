"""Safety helpers: PII masking for logs / any future LLM prompt."""
import re

_PHONE = re.compile(r"(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{9}(?!\d)")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
_PINCODE = re.compile(r"(?<!\d)\d{6}(?!\d)")


def mask_phone(phone: str | None) -> str:
    if not phone:
        return ""
    digits = re.sub(r"\D", "", str(phone))
    return f"******{digits[-4:]}" if len(digits) >= 4 else "******"


def mask_pii(text: str) -> str:
    """Mask phone numbers, emails and pincodes before logging / prompting."""
    if not text:
        return ""
    text = _PHONE.sub("[PHONE]", str(text))
    text = _EMAIL.sub("[EMAIL]", text)
    text = _PINCODE.sub("[PINCODE]", text)
    return text


# The agent must never promise these, whatever the customer asks.
FORBIDDEN_PROMISES = ("refund", "discount", "free delivery", "cashback", "coupon")


def contains_forbidden_promise(text: str) -> bool:
    low = (text or "").lower()
    # A refusal ("I cannot offer a discount") is fine; a promise is not.
    if any(w in low for w in ("cannot", "can't", "can not", "not able", "nahi de", "नहीं दे", "முடியாது")):
        return False
    return any(p in low for p in FORBIDDEN_PROMISES)
