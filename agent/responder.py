"""Writes the customer-facing reply from tool results (the 'respond' step)."""
from __future__ import annotations

import json

from agent.formatting import format_observations
from agent.guards import guard_reply
from agent.language import reply_language, t
from agent.prompt_loader import load_prompt, system_prompt
from agent.token_budget import PromptBudget, Section
from config import settings


def _compact(obs: dict) -> str:
    keep = {k: obs.get(k) for k in ("tool", "ok", "status", "data", "error", "message", "action_description") if obs.get(k) is not None}
    return json.dumps(keep, ensure_ascii=False, default=str)


def _assemble(session_date: str, lang: str, message: str, observations: list[dict], memory: list[str],
              history: list[str], summary: str, purpose: str, extra_system: str = "") -> tuple[str, str, dict]:
    system = system_prompt(session_date) + (("\n\n" + extra_system) if extra_system else "")
    sections = [
        Section("system", [system], priority=10, required=True),
        Section("memory", list(memory), priority=3),
        Section("summary", [summary] if summary else [], priority=2),
        Section("history", list(history), priority=1),
        Section("tool_results", [_compact(o) for o in observations], priority=8, required=True),
        Section("message", [message], priority=10, required=True),
    ]
    texts, report = PromptBudget().fit(sections, purpose=purpose)
    user = "\n\n".join(part for part in [
        f"CUSTOMER MEMORY:\n{texts['memory']}" if texts["memory"] else "",
        f"EARLIER IN THIS CONVERSATION (summary):\n{texts['summary']}" if texts["summary"] else "",
        f"CONVERSATION SO FAR:\n{texts['history']}" if texts["history"] else "",
        f"TOOL RESULTS:\n{texts['tool_results']}" if texts["tool_results"] else "TOOL RESULTS: (none)",
        f"REPLY LANGUAGE: {reply_language(lang)}",
        f"CUSTOMER MESSAGE: {texts['message']}",
        "Write ServiceMate's reply.",
    ] if part)
    return texts["system"], user, report


def compose_reply(llm, *, session_date: str, lang: str, message: str, observations: list[dict],
                  memory: list[str] | None = None, history: list[str] | None = None, summary: str = "",
                  notes: list[str] | None = None) -> tuple[str, bool, dict | None]:
    """Return (reply, guard_triggered, budget_report)."""
    notes = [n for n in (notes or []) if n]
    template = format_observations(observations, lang)
    if llm is None or settings.response_mode == "template":
        return " ".join([template] + notes).strip(), False, None
    system, user, report = _assemble(session_date, lang, message, observations, memory or [], history or [],
                                     summary, "respond")
    response = llm.generate(system, [{"role": "user", "content": user}], temperature=settings.temperature_response,
                            purpose="respond", max_tokens=settings.reply_reserve)
    text = response.text.strip() if response.ok else ""
    if not text:
        text = template
    text, triggered = guard_reply(text, observations, lang)
    return " ".join([text] + notes).strip(), triggered, report


def direct_reply(llm, *, session_date: str, lang: str, message: str, kind: str, history: list[str] | None = None,
                 memory: list[str] | None = None) -> str:
    """Replies that need no tools: greetings and FAQ (the 'not an agent' pattern)."""
    if llm is None or settings.response_mode == "template":
        if kind == "faq":
            facts = [line[2:] for line in load_prompt("faq").splitlines() if line.startswith("- ")]
            return " ".join(facts)
        return t("greeting", lang)
    extra = load_prompt("faq") if kind == "faq" else ""
    system, user, _ = _assemble(session_date, lang, message, [], memory or [], history or [], "", kind, extra)
    response = llm.generate(system, [{"role": "user", "content": user}], temperature=settings.temperature_response,
                            purpose=kind, max_tokens=settings.reply_reserve)
    return response.text.strip() if response.ok and response.text.strip() else t("greeting", lang)
