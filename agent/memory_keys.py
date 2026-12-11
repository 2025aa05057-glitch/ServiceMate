"""Canonical memory keys. Free-form keys from the LLM are mapped onto these, so that
'contact preference', 'alerts on SMS' and 'contact_channel' all refer to one fact
(which is what makes update and forget reliable)."""
from __future__ import annotations

import re

MEMORY_KEYS = {
    "preferred_language": ["preferred language", "language", "bhasha", "reply language", "hinglish", "hindi", "english"],
    "contact_channel": ["contact channel", "contact preference", "contact", "channel", "sms", "email", "e-mail",
                        "whatsapp", "notification", "alerts", "alert"],
    "preferred_name": ["preferred name", "call me", "nickname", "my name"],
    "bill_reminder": ["bill reminder", "reminder", "due date reminder"],
}
FORGET_ALL = re.compile(r"\b(everything|all of it|all my data|sab kuch|sabkuch|all)\b")


def canonical_memory_key(text: str | None) -> str | None:
    if not text:
        return None
    t = text.lower().replace("_", " ").strip()
    if t in ("all", "everything"):
        return "all"
    compact = t.replace(" ", "_")
    if compact in MEMORY_KEYS:
        return compact
    for key, synonyms in MEMORY_KEYS.items():
        if any(re.search(rf"\b{re.escape(s)}\b", t) for s in synonyms):
            return key
    if FORGET_ALL.search(t):
        return "all"
    return None


def normalise_memory_value(key: str, value: str | None) -> str | None:
    if value is None:
        return None
    v = str(value).strip().strip(".'\"")
    low = v.lower()
    if key == "contact_channel":
        for word, canonical in (("whatsapp", "WhatsApp"), ("sms", "SMS"), ("e-mail", "Email"), ("email", "Email"),
                                ("phone call", "Phone call"), ("call", "Phone call")):
            if word in low:
                return canonical
    if key == "preferred_language":
        for word in ("hinglish", "hindi", "english"):
            if word in low:
                return word.capitalize()
    return v[:80] if v else None


def guess_memory_from_text(text: str) -> tuple[str | None, str | None]:
    """Rule-based extraction used by the fallback NLU."""
    low = text.lower()
    for word in ("whatsapp", "sms", "email", "e-mail"):
        if re.search(rf"\b{word}\b", low):
            return "contact_channel", normalise_memory_value("contact_channel", word)
    for word in ("hinglish", "hindi", "english"):
        if re.search(rf"\b{word}\b", low):
            return "preferred_language", word.capitalize()
    match = re.search(r"\bcall me ([a-z]+)", low)
    if match:
        return "preferred_name", match.group(1).capitalize()
    if "reminder" in low:
        return "bill_reminder", "Yes"
    return None, None
