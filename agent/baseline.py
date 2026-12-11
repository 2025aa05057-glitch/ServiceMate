"""Baseline for Task 3c: plan-then-execute.

One LLM call writes the whole plan before seeing any result; the plan is then executed
in order without looking at observations (no adaptation, no retries, no re-planning),
and one LLM call writes the reply. It is cheaper and more predictable than ReAct, but
cannot use one result to decide the next call (e.g. "check outage, then report only if
no known outage") and cannot recover from errors.
"""
from __future__ import annotations

from agent.formatting import format_observation
from agent.prompt_loader import render
from agent.react_loop import ReActOutcome
from agent.responder import compose_reply
from config import settings
from logging_utils import log_event
from tools.registry import execute_tool, tool_catalog_text


def run_plan_execute(llm, ctx, home_area: str | None, goal: str, intents_hint: str, lang: str,
                     memory: list[str], history: list[str]) -> ReActOutcome:
    system = render("baseline_plan", session_date=ctx.session_date.isoformat(), home_area=home_area or "unknown",
                    tools=tool_catalog_text())
    user = f"CUSTOMER REQUEST: {goal}\nUNDERSTOOD AS: {intents_hint}\nCUSTOMER MEMORY: {'; '.join(memory) or 'none'}"
    data, _, error = llm.generate_json(system, [{"role": "user", "content": user}], temperature=settings.temperature_react,
                                       purpose="baseline_plan")
    plan = (data or {}).get("plan") or []
    plan = [p for p in plan if isinstance(p, dict) and isinstance(p.get("tool"), str)][:5]
    log_event("baseline_plan", steps=len(plan), error=error)
    observations, steps = [], []
    for call in plan:
        obs = execute_tool(call["tool"], call.get("args") or {}, ctx)
        observations.append(obs)
        steps.append({"thought": "(planned)", "action": {"tool": call["tool"], "args": call.get("args") or {}}, "observation": obs})
        if obs.get("ok") and obs.get("status") == "confirmation_required":
            earlier = [format_observation(o, lang) for o in observations[:-1] if o.get("ok")]
            return ReActOutcome(" ".join(earlier + [format_observation(obs, lang)]), "confirmation_required", steps,
                                observations, obs["pending_action_id"], obs.get("action_description"))
    reply, triggered, _ = compose_reply(llm, session_date=ctx.session_date.isoformat(), lang=lang, message=goal,
                                        observations=observations, memory=memory, history=history)
    return ReActOutcome(reply, "plan_complete" if plan else "empty_plan", steps, observations, guard_triggered=triggered)
