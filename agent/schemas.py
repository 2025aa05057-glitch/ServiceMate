"""Structured-output formats and their validators (Task 2b/2c).

The LLM must return JSON in these shapes. ``validate_nlu`` and ``validate_react_step``
check the format in code before anything is used; errors are returned as readable
messages so the recovery step can send them back to the model.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

from tools.schema import ValidationFailed

INTENTS = [
    "check_bill", "list_bills", "check_outage", "report_outage", "submit_meter_reading", "last_meter_reading",
    "account_info", "memory_save", "memory_recall", "memory_forget", "greeting", "faq", "out_of_scope",
    "confirm", "deny", "other",
]
SLOT_NAMES = ["billing_month", "bill_id", "service_area", "reading_value", "reading_date", "description",
              "memory_key", "memory_value"]
LANGUAGES = ["en", "hinglish", "hi", "other"]

NLU_SCHEMA_TEXT = """{
  "reasoning": "<optional, one short sentence>",
  "intents": [
    {"intent": "<one of: %s>",
     "slots": {"billing_month": "YYYY-MM or null", "bill_id": "string or null", "service_area": "string or null",
               "reading_value": "number or null", "reading_date": "YYYY-MM-DD or null", "description": "string or null",
               "memory_key": "preferred_language | contact_channel | preferred_name | bill_reminder | all | null",
               "memory_value": "string or null"}}
  ],
  "language": "en | hinglish | hi | other",
  "missing_slots": ["names of required slots the customer has not given"]
}""" % " | ".join(INTENTS)


@dataclass
class IntentItem:
    intent: str
    slots: dict = field(default_factory=dict)


@dataclass
class NLUResult:
    intents: list[IntentItem]
    language: str = "en"
    missing_slots: list[str] = field(default_factory=list)
    reasoning: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def validate_nlu(data: dict) -> NLUResult:
    errors: list[str] = []
    raw_intents = data.get("intents")
    if not isinstance(raw_intents, list) or not raw_intents:
        raise ValidationFailed(["'intents' must be a non-empty list"])
    items: list[IntentItem] = []
    for i, raw in enumerate(raw_intents[:4]):
        if not isinstance(raw, dict):
            errors.append(f"intents[{i}] must be an object")
            continue
        name = str(raw.get("intent", "")).strip().lower()
        if name not in INTENTS:
            errors.append(f"intents[{i}].intent '{name}' is not one of the allowed intents")
            continue
        slots_raw = raw.get("slots") or {}
        if not isinstance(slots_raw, dict):
            errors.append(f"intents[{i}].slots must be an object")
            continue
        slots = {k: slots_raw.get(k) for k in SLOT_NAMES}
        for key, value in list(slots.items()):
            if isinstance(value, str) and value.strip().lower() in ("", "null", "none", "unknown"):
                slots[key] = None
        items.append(IntentItem(name, slots))
    language = str(data.get("language", "en")).lower()
    if language not in LANGUAGES:
        errors.append(f"language '{language}' must be one of {LANGUAGES}")
    missing = data.get("missing_slots") or []
    if not isinstance(missing, list):
        errors.append("missing_slots must be a list")
        missing = []
    if errors:
        raise ValidationFailed(errors)
    reasoning = data.get("reasoning")
    return NLUResult(items, language, [str(m) for m in missing], str(reasoning) if reasoning else None)


def validate_react_step(data: dict) -> dict:
    """{"thought": str, "action": {"tool": str, "args": {}}} or {"thought": str, "final_answer": str}."""
    errors = []
    thought = data.get("thought", "")
    action = data.get("action")
    final = data.get("final_answer")
    if action and final:
        errors.append("give either 'action' or 'final_answer', not both")
    if not action and not final:
        errors.append("one of 'action' or 'final_answer' is required")
    if action:
        if not isinstance(action, dict) or not isinstance(action.get("tool"), str):
            errors.append("'action' must be an object with a string 'tool'")
        elif action.get("args") is not None and not isinstance(action.get("args"), dict):
            errors.append("'action.args' must be an object")
    if final is not None and not isinstance(final, str):
        errors.append("'final_answer' must be a string")
    if errors:
        raise ValidationFailed(errors)
    if action:
        return {"thought": str(thought), "action": {"tool": action["tool"], "args": action.get("args") or {}}}
    return {"thought": str(thought), "final_answer": final}
