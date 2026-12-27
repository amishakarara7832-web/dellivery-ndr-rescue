"""Per-brand configuration (G2): tone, allowed actions, languages."""
import os

ALL_ACTIONS = ["reattempt", "address_update", "prepaid", "rto", "opt_out"]

BRAND_CONFIG = {
    "Bewakoof": {"tone": "friendly", "allowed_actions": ALL_ACTIONS, "languages": ["en", "hinglish", "hi", "ta"]},
    "boAt": {"tone": "friendly", "allowed_actions": ALL_ACTIONS, "languages": ["en", "hinglish", "hi", "ta"]},
    "Mamaearth": {"tone": "warm", "allowed_actions": ALL_ACTIONS, "languages": ["en", "hinglish", "hi", "ta"]},
    "Plum": {"tone": "warm", "allowed_actions": ALL_ACTIONS, "languages": ["en", "hinglish", "hi", "ta"]},
    "Snitch": {"tone": "friendly", "allowed_actions": ALL_ACTIONS, "languages": ["en", "hinglish", "hi", "ta"]},
    "Wakefit": {"tone": "formal", "allowed_actions": ALL_ACTIONS, "languages": ["en", "hinglish", "hi", "ta"]},
}
DEFAULT_CONFIG = {"tone": "friendly", "allowed_actions": ALL_ACTIONS, "languages": ["en", "hinglish", "hi", "ta"]}


def brand_config(brand: str | None) -> dict:
    return BRAND_CONFIG.get(brand or "", DEFAULT_CONFIG)


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


def env_bool(name: str, default: bool = False) -> bool:
    return os.environ.get(name, str(default)).strip().lower() in ("1", "true", "yes", "on")
