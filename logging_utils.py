"""JSONL execution log.

Every LLM call, tool call, memory operation and turn is written as one JSON line so
that every number in the report can be recomputed from the log
(see evaluation/analyze_log.py).

Privacy: customer IDs are replaced by a salted hash, and phone numbers, e-mail
addresses and known customer names are masked before anything is written.
Memory values are never logged, only memory keys.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
from datetime import datetime, timezone
from pathlib import Path

from config import settings

_lock = threading.Lock()
_context: dict = {}
_known_names: set[str] = set()

PHONE_RE = re.compile(r"(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?!\d)")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
WORD_RE = re.compile(r"[A-Za-z]+")
# Synthetic IDs that can leak into reply_preview / free text (e.g. B-CUST001-2026-10).
CUSTOMER_ID_RE = re.compile(r"\bCUST\d+\b", re.IGNORECASE)
BILL_REF_RE = re.compile(r"\bB-CUST\d+(?:-\d{4}-\d{2})?\b", re.IGNORECASE)
HASHED_KEYS = {"customer_id", "owner_id"}


def register_names(names) -> None:
    """Register synthetic customer names so they are masked in the log."""
    for name in names:
        for part in str(name).split():
            if len(part) > 2:
                _known_names.add(part.lower())


def cust_ref(customer_id) -> str | None:
    if not customer_id:
        return None
    digest = hashlib.sha256((settings.log_salt + str(customer_id)).encode()).hexdigest()
    return "c_" + digest[:10]


def redact(text: str) -> str:
    text = EMAIL_RE.sub("[EMAIL]", text)
    text = PHONE_RE.sub("[PHONE]", text)
    text = BILL_REF_RE.sub("[BILL_REF]", text)
    text = CUSTOMER_ID_RE.sub("[CUSTOMER_ID]", text)
    if _known_names:
        text = WORD_RE.sub(lambda m: "[NAME]" if m.group(0).lower() in _known_names else m.group(0), text)
    return text


def _scrub(obj, key=None):
    if key in HASHED_KEYS and isinstance(obj, str):
        return cust_ref(obj)
    if isinstance(obj, str):
        return redact(obj)
    if isinstance(obj, dict):
        return {k: _scrub(v, k) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_scrub(v) for v in obj]
    return obj


def preview(text, limit: int = 160) -> str | None:
    if not settings.log_previews or text is None:
        return None
    text = redact(str(text).replace("\n", " "))
    return text if len(text) <= limit else text[:limit] + "..."


def set_context(**kwargs) -> None:
    """Fields added to every following log line (run, case, session, turn ...)."""
    _context.update(kwargs)


def clear_context(*keys) -> None:
    if not keys:
        _context.clear()
    for key in keys:
        _context.pop(key, None)


def get_context() -> dict:
    return dict(_context)


def log_event(event: str, **fields) -> dict:
    record = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "run_id": settings.run_id,
        **_scrub(dict(_context)),
        "event": event,
        **_scrub(fields),
    }
    path = Path(settings.log_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _lock, path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
    return record
