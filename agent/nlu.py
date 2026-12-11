"""Understanding step (Task 2b/2c).

Pipeline for every customer message:
  1. LLM structured output (zero-shot, few-shot or step-by-step prompt, NLU_METHOD).
  2. Format check in code (agent.schemas.validate_nlu).
  3. Recovery: on a format failure the error is sent back to the model once
     ("repair"); if that also fails, the deterministic rule-based parser is used.
  4. Business normalisation in code (``post_process``): months become YYYY-MM relative
     to the session date, areas are mapped to canonical names, readings are parsed,
     memory keys are canonicalised, known details are filled from the profile, and
     required-but-missing details are listed.
The rule-based parser is also a cheap, LLM-free baseline (NLU_METHOD=rules).
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import date

from agent.language import classify_confirmation, detect_language, extract_reading, normalise, resolve_month
from agent.memory_keys import canonical_memory_key, guess_memory_from_text, normalise_memory_value
from agent.prompt_loader import render
from agent.schemas import NLU_SCHEMA_TEXT, IntentItem, NLUResult, validate_nlu
from config import settings
from database.db import connect
from logging_utils import log_event
from tools.common import known_areas, resolve_area
from tools.schema import ValidationFailed

REQUIRED = {
    "check_bill": ["billing_month"],
    "check_outage": ["service_area"],
    "report_outage": ["service_area"],
    "submit_meter_reading": ["reading_value"],
    "memory_save": ["memory_key", "memory_value"],
    "memory_forget": ["memory_key"],
}


@dataclass
class ParsedIntent:
    intent: str
    slots: dict
    missing: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    defaulted: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def missing_slots(intent: str, slots: dict) -> list[str]:
    if intent == "check_bill" and slots.get("bill_id"):
        return []
    return [s for s in REQUIRED.get(intent, []) if slots.get(s) in (None, "")]


# ---------------------------------------------------------------- rule-based NLU

OOS_RE = re.compile(r"\b(weather|flight|pizza|cricket|poem|joke|movie|recipe|stock|train|hotel|song|score|football|"
                    r"news|taxi|cab|restaurant|homework)\b")
FAQ_RE = re.compile(r"\bhow (?:do|can) i pay\b|\bpayment (?:methods?|options?)\b|\boffice hours\b|"
                    r"\bcustomer (?:service )?cent(?:re|er)\b|\bhelpline\b|\bemergency\b|"
                    r"\bwhen (?:is|are) (?:the |my )?bills? (?:issued|due|generated)\b")
GREETING_RE = re.compile(r"^(hi|hello|hey|namaste|namaskar|good (?:morning|afternoon|evening))\b")
BILL_ID_RE = re.compile(r"\bB-CUST\d{3}-\d{4}-\d{2}\b", re.I)


def rule_based_nlu(message: str, session_date: date) -> NLUResult:
    norm = normalise(message)
    lang = detect_language(message)["lang"]
    words = norm.split()
    confirmation = classify_confirmation(message)
    if confirmation != "unclear" and len(words) <= 3:
        return NLUResult([IntentItem("confirm" if confirmation == "yes" else "deny", {})], lang)

    intents: list[IntentItem] = []
    if FAQ_RE.search(norm):
        intents.append(IntentItem("faq", {}))
    else:
        if re.search(r"what do you (?:remember|know)|remember about me|what (?:data|information) do you have", norm):
            intents.append(IntentItem("memory_recall", {}))
        elif re.search(r"\bforget\b|\berase\b|\bdelete my\b", norm):
            intents.append(IntentItem("memory_forget", {"memory_key": canonical_memory_key(norm)}))
        elif re.search(r"\bremember\b|\bi prefer\b|\bprefer\b|\bcall me\b", norm):
            key, value = guess_memory_from_text(norm)
            intents.append(IntentItem("memory_save", {"memory_key": key, "memory_value": value}))

        if re.search(r"\boutage\b|\bno power\b|\bpower (?:is )?(?:off|gone|cut)\b|\bblackout\b|\bno electricity\b|"
                     r"\blight\b|\bno current\b", norm) or re.search(r"\bcomplaint\b", norm):
            if re.search(r"\b(report|complaint|complain|register)\b", norm):
                intents.append(IntentItem("report_outage", {"description": "No power supply at the premises"}))
            else:
                intents.append(IntentItem("check_outage", {}))

        if re.search(r"\breading\b|\bmeter\b", norm):
            number = extract_reading(message)
            added = False
            if re.search(r"\b(last|previous|latest|pichli|current)\b", norm):
                intents.append(IntentItem("last_meter_reading", {}))
                added = True
            if re.search(r"\bsubmit\b|\bnew reading\b|\breading is\b", norm) or number is not None:
                intents.append(IntentItem("submit_meter_reading", {"reading_value": number}))
                added = True
            if not added:
                intents.append(IntentItem("submit_meter_reading", {"reading_value": None}))

        if re.search(r"\bbills?\b", norm):
            bill_id = BILL_ID_RE.search(message)
            month = resolve_month(message, session_date)
            if not month and not bill_id and re.search(r"\bbills\b|\bhistory\b|\blast \d+\b|\brecent\b", norm):
                intents.append(IntentItem("list_bills", {}))
            else:
                intents.append(IntentItem("check_bill", {"billing_month": month,
                                                         "bill_id": bill_id.group(0) if bill_id else None}))

        if not intents and GREETING_RE.search(norm):
            intents.append(IntentItem("greeting", {}))

    if OOS_RE.search(norm):
        intents.append(IntentItem("out_of_scope", {}))
    if not intents:
        month, number = resolve_month(message, session_date), extract_reading(message)
        if month or number is not None:
            intents.append(IntentItem("other", {"billing_month": month, "reading_value": number}))
        elif len(words) >= 3:
            intents.append(IntentItem("out_of_scope", {}))
        else:
            intents.append(IntentItem("other", {}))
    return NLUResult(intents[:4], lang)


# ---------------------------------------------------------------- LLM NLU with recovery

def _user_block(message: str, history_lines: list[str], pending: list[dict]) -> str:
    parts = []
    if history_lines:
        parts.append("Recent conversation:\n" + "\n".join(history_lines[-4:]))
    if pending:
        waiting = "; ".join(f"{p['intent']} needs {', '.join(p['missing'])}" for p in pending)
        parts.append(f"Waiting for details: {waiting}")
    parts.append(f'Customer message: "{message}"')
    hint = normalise(message)
    if hint != message.lower().strip():
        parts.append(f'Normalised hint (Hinglish mapped to English): "{hint}"')
    return "\n\n".join(parts)


def understand(message: str, session_date: date, home_area: str | None, history_lines: list[str],
               pending: list[dict], llm, method: str | None = None) -> tuple[NLUResult, dict]:
    method = method or settings.nlu_method
    meta = {"method": method, "attempts": 0, "repaired": False, "fallback": False, "errors": []}
    if method == "rules" or llm is None:
        meta["method"] = "rules"
        return rule_based_nlu(message, session_date), meta

    with connect() as conn:
        areas = ", ".join(known_areas(conn))
    system = render(f"nlu_{method}", session_date=session_date.isoformat(), home_area=home_area or "unknown",
                    areas=areas, schema=NLU_SCHEMA_TEXT)
    messages = [{"role": "user", "content": _user_block(message, history_lines, pending)}]
    for attempt in range(2):
        meta["attempts"] += 1
        purpose = f"nlu_{method}" if attempt == 0 else "nlu_repair"
        data, response, error = llm.generate_json(system, messages, temperature=settings.temperature_nlu, purpose=purpose)
        if error is None:
            try:
                result = validate_nlu(data)
                meta["repaired"] = attempt > 0
                log_event("nlu_validation", ok=True, attempt=attempt, intents=[i.intent for i in result.intents],
                          language=result.language)
                return result, meta
            except ValidationFailed as exc:
                error = str(exc)
        meta["errors"].append(error)
        log_event("nlu_validation", ok=False, attempt=attempt, error=error[:200])
        if not response.ok:
            break
        messages = messages + [
            {"role": "assistant", "content": response.text or "(empty)"},
            {"role": "user", "content": f"Your output was rejected: {error}. Return ONLY the corrected JSON object."},
        ]
    meta["fallback"] = True
    log_event("nlu_fallback", reason=(meta["errors"][-1] if meta["errors"] else "unknown")[:200])
    return rule_based_nlu(message, session_date), meta


# ---------------------------------------------------------------- business normalisation

def _to_float(value) -> float | None:
    if value is None:
        return None
    try:
        return float(str(value).replace(",", "").strip())
    except ValueError:
        return extract_reading(str(value))


def post_process(nlu: NLUResult, message: str, session_date: date, home_area: str | None) -> list[ParsedIntent]:
    parsed: list[ParsedIntent] = []
    with connect() as conn:
        areas = known_areas(conn)
        for item in nlu.intents:
            slots = {k: v for k, v in (item.slots or {}).items() if v not in (None, "")}
            errors: list[str] = []
            defaulted: list[str] = []
            intent = item.intent

            if intent in ("check_bill", "other"):
                if slots.get("bill_id"):
                    slots["bill_id"] = str(slots["bill_id"]).strip().upper()
                month = resolve_month(str(slots["billing_month"]), session_date) if slots.get("billing_month") else None
                if not month and not slots.get("bill_id"):
                    month = resolve_month(message, session_date)
                if month:
                    slots["billing_month"] = month

            if intent in ("check_outage", "report_outage"):
                if slots.get("service_area"):
                    area = resolve_area(conn, str(slots["service_area"]))
                    if area is None:
                        errors.append(f"'{slots['service_area']}' is not an area we serve. Areas: {', '.join(areas)}.")
                    slots["service_area"] = area
                else:
                    area = resolve_area(conn, message)
                    if area:
                        slots["service_area"] = area
                    elif home_area:
                        slots["service_area"] = home_area
                        defaulted.append("service_area")

            if intent in ("submit_meter_reading", "other"):
                value = _to_float(slots.get("reading_value"))
                if value is None and intent == "submit_meter_reading":
                    value = extract_reading(message)
                if value is None and intent == "other":
                    value = extract_reading(message)
                if value is not None:
                    slots["reading_value"] = value
                else:
                    slots.pop("reading_value", None)

            if intent == "memory_forget":
                key = canonical_memory_key(str(slots.get("memory_key") or "")) or canonical_memory_key(normalise(message))
                slots["memory_key"] = key
            if intent == "memory_save":
                key = canonical_memory_key(str(slots.get("memory_key") or ""))
                value = slots.get("memory_value")
                if not key or not value:
                    guessed_key, guessed_value = guess_memory_from_text(normalise(message))
                    key = key or guessed_key
                    value = value or guessed_value
                slots["memory_key"] = key
                slots["memory_value"] = normalise_memory_value(key, value) if key else value

            parsed.append(ParsedIntent(intent, slots, missing_slots(intent, slots), errors, defaulted))
    return parsed
