"""Output checks that stop ServiceMate from claiming results that did not happen.

``guard_reply`` runs on every LLM-written reply:
  * a success claim ("submitted", "registered", "ho gaya" ...) is only allowed if an
    observation in this turn has status executed / already_done;
  * every reference number in the reply (MR-..., CMP-..., B-CUST...) must appear in
    the tool observations, otherwise it was invented.
If a check fails, the reply is replaced by the deterministic wording of the actual
tool results, and a guard_triggered event is logged.
"""
from __future__ import annotations

import json
import re

from agent.formatting import format_observations
from logging_utils import log_event

SUCCESS_RE = re.compile(r"\b(submitted|registered|recorded|logged|booked|completed|successful(?:ly)?|"
                        r"has been (?:done|saved|filed)|ho gaya|ho gayi|kar diya|kar di|darj ho)\b", re.I)
REF_RE = re.compile(r"\b(?:MR|CMP)-[A-Z0-9-]{4,}\b|\bB-CUST\d{3}-\d{4}-\d{2}\b", re.I)


def check_reply(text: str, observations: list[dict]) -> list[str]:
    blob = json.dumps(observations, default=str).upper()
    executed = any(o.get("ok") and o.get("status") in ("executed", "already_done") for o in observations)
    risky = any(o.get("mutating") or not o.get("ok") for o in observations)
    problems = []
    if SUCCESS_RE.search(text) and not executed and risky:
        problems.append("unbacked_success_claim")
    for ref in REF_RE.findall(text):
        if ref.upper() not in blob:
            problems.append(f"invented_reference:{ref}")
    return problems


def guard_reply(text: str, observations: list[dict], lang: str) -> tuple[str, bool]:
    problems = check_reply(text, observations)
    if not problems:
        return text, False
    log_event("guard_triggered", problems=problems)
    return format_observations(observations, lang), True
