"""Deterministic wording of tool results (English / Hinglish).

Used for RESPONSE_MODE=template, as the fallback when the LLM reply fails or is
rejected by the guard, and for confirmation prompts (which must never depend on the LLM).
"""
from __future__ import annotations

from agent.language import reply_language, t


def _inr(value) -> str:
    return f"Rs {float(value):,.2f}"


def _outage_text(data: dict, hi: bool) -> str:
    area = data.get("service_area")
    parts = []
    for o in data.get("active_outages", []):
        if hi:
            parts.append(f"{area} mein abhi power cut hai ({o['reason']}). Light {o['estimated_restore']} tak wapas aane ki ummeed hai.")
        else:
            parts.append(f"There is an {o['type']} power outage in {area} right now ({o['reason']}). "
                         f"Expected restoration: {o['estimated_restore']}.")
    if not parts:
        parts.append(f"{area} mein abhi koi power cut nahi hai." if hi else f"There is no active power outage in {area} right now.")
    for o in data.get("upcoming_planned_outages", []):
        parts.append(f"Planned maintenance: {o['start']} se {o['estimated_restore']} tak ({o['reason']})." if hi
                     else f"Planned maintenance: {o['start']} to {o['estimated_restore']} ({o['reason']}).")
    return " ".join(parts)


def format_observation(obs: dict, lang: str) -> str:
    hi = reply_language(lang) == "hinglish"
    tool = obs.get("tool")
    data = obs.get("data") or {}
    if not obs.get("ok"):
        return t("tool_failed", lang, message=obs.get("message", "unknown error"))
    status = obs.get("status")
    if status == "confirmation_required":
        return t("confirm_prompt", lang, action=obs.get("action_description", "make this change"))
    if status == "already_done":
        ref = data.get("reading_id") or data.get("complaint_id")
        ref_text = f" (ref {ref})" if ref else ""
        return (f"Ye pehle hi ho chuka hai{ref_text}. Kuch naya nahi badla gaya." if hi
                else f"This was already done earlier{ref_text}. Nothing new was changed.")
    if status == "executed":
        if tool == "submit_meter_reading":
            return (f"Ho gaya. Aapki meter reading {data['reading_value']:g} ({data['reading_date']}) darj ho gayi hai "
                    f"(ref {data['reading_id']})." if hi else
                    f"Done. Your meter reading {data['reading_value']:g} dated {data['reading_date']} has been recorded "
                    f"(ref {data['reading_id']}).")
        if tool == "report_outage":
            linked = data.get("linked_known_outage")
            extra = (f" Ye known outage {linked} se link hai." if hi else f" It is linked to the known outage {linked}.") if linked else ""
            return (f"Aapki no-power complaint {data['service_area']} ke liye darj ho gayi hai (ref {data['complaint_id']})." if hi
                    else f"Your no-power complaint for {data['service_area']} is registered (ref {data['complaint_id']}).") + extra
        return "Ho gaya." if hi else "Done."
    if tool == "get_bill":
        return (f"{data['month_label']} ka aapka bill (ref {data['bill_id']}) {_inr(data['amount_inr'])} hai, "
                f"{data['units_consumed']:g} units ke liye. Due date {data['due_date']}, status: {data['status']}." if hi else
                f"Your bill for {data['month_label']} (ref {data['bill_id']}) is {_inr(data['amount_inr'])} for "
                f"{data['units_consumed']:g} units, due on {data['due_date']}. Status: {data['status']}.")
    if tool == "list_bills":
        lines = [f"{b['month_label']}: {_inr(b['amount_inr'])} ({b['status']})" for b in data.get("bills", [])]
        return ("Aapke recent bills: " if hi else "Your recent bills: ") + "; ".join(lines) + "."
    if tool == "check_outage":
        return _outage_text(data, hi)
    if tool == "get_last_meter_reading":
        return (f"Aapki last meter reading {data['reading_value']:g} thi, {data['reading_date']} ko (meter {data['meter_id']})." if hi
                else f"Your last meter reading was {data['reading_value']:g} on {data['reading_date']} (meter {data['meter_id']}).")
    if tool == "get_customer_profile":
        return (f"Aapka registered area {data['service_area']} hai aur meter {data['meter_id']}." if hi
                else f"Your registered area is {data['service_area']} and your meter is {data['meter_id']}.")
    return str(data)


def format_observations(observations: list[dict], lang: str) -> str:
    return " ".join(format_observation(o, lang) for o in observations)
