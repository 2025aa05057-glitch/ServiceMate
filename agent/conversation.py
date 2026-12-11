# Conv AI Assignment
# Group: 140
# Project: Electricity Customer Service

"""Conversation manager: the orchestration layer of ServiceMate.

Per turn (``ServiceMate.handle``):
  0. language detection (Hinglish challenge) and reply-language choice
  1. pending confirmation?  -> yes: execute the stored action exactly once
                               no: cancel; anything else: re-ask or drop it
  2. pending memory consent? -> save only on an explicit yes
  3. interrupted task + "continue" -> resume the saved ReAct task
  4. understand (structured NLU + checks + recovery) and merge with requests that
     were waiting for missing details
  5. route (Task 1c):
       out of scope           -> fixed polite refusal (no LLM agent)
       greeting / FAQ         -> single LLM reply, no tools (no agent)
       memory requests        -> handled in code (truthful recall, consent, forget)
       one simple request     -> fixed workflow: one tool call, then reply
       several requests or a
       request that needs a
       check before a change  -> ReAct agent (or the plan-execute baseline)
       missing details        -> ask for them and remember the half-filled request
  6. respond (LLM wording checked by guard_reply) and save state.
"""
from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from datetime import date

from agent.baseline import run_plan_execute
from agent.formatting import format_observation
from agent.language import (classify_confirmation, detect_language, is_resume_request, memory_label, reply_language,
                            slot_text, t)
from agent.memory import (add_event, forget, get_fact, memory_lines, recall_all, retrieve, save_fact,
                          scrub_session_messages)
from agent.nlu import ParsedIntent, missing_slots, post_process, understand
from agent.react_loop import ReActAgent, ReActOutcome
from agent.responder import compose_reply, direct_reply
from agent.short_term import build_history
from agent.state import add_message, get_messages, load_state, open_session, save_state
from config import settings
from database.db import connect, init_db
from llm.client import LLMClient
from logging_utils import log_event, preview, register_names, set_context
from tools.common import ToolContext, get_profile
from tools.registry import cancel_pending, execute_pending, execute_tool

INTENT_TOOL = {
    "check_bill": "get_bill", "list_bills": "list_bills", "check_outage": "check_outage",
    "report_outage": "report_outage", "submit_meter_reading": "submit_meter_reading",
    "last_meter_reading": "get_last_meter_reading", "account_info": "get_customer_profile",
}
TOOL_ARGS = {
    "check_bill": ("billing_month", "bill_id"), "check_outage": ("service_area",),
    "report_outage": ("service_area", "description"), "submit_meter_reading": ("reading_value", "reading_date"),
}
AGENT_INTENTS = {"report_outage"}  # needs "check outage first, then decide"
MEMORY_INTENTS = {"memory_save", "memory_recall", "memory_forget"}


@dataclass
class TurnResult:
    reply: str
    route: str = ""
    intents: list = field(default_factory=list)
    missing_slots: list = field(default_factory=list)
    tools: list = field(default_factory=list)
    tool_statuses: list = field(default_factory=list)
    language: str = "en"
    reply_language: str = "en"
    llm_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0
    latency_ms: float = 0.0
    nlu_meta: dict | None = None
    stop_reason: str | None = None
    react_steps: int = 0
    guard_triggered: bool = False
    budget: dict | None = None

    def to_dict(self) -> dict:
        return asdict(self)


class ServiceMate:
    def __init__(self, customer_id: str, session_date: str, llm: LLMClient | None = None, resume: bool = True):
        init_db()
        with connect() as conn:
            profile = get_profile(conn, customer_id)
            if profile is None:
                raise ValueError(f"Unknown customer '{customer_id}'. Run: python -m database.seed")
            register_names(r[0] for r in conn.execute("SELECT customer_name FROM customers"))
        self.customer_id = customer_id
        self.profile = profile
        self.session_date = session_date
        needs_llm = settings.nlu_method != "rules" or settings.response_mode == "llm"
        self.llm = llm if llm is not None else (LLMClient() if needs_llm else None)
        self.state = open_session(customer_id, session_date, resume=resume)
        self.ctx = ToolContext(customer_id, self.state.session_id, date.fromisoformat(session_date))
        set_context(customer_id=customer_id, session_id=self.state.session_id, session_date=session_date)
        log_event("session_open", resumed=self.state.turn > 0, turn=self.state.turn,
                  pending_action=bool(self.state.pending_action_id),
                  active_task=(self.state.active_task or {}).get("status"))

    # ------------------------------------------------------------------ helpers
    def _save(self) -> None:
        save_state(self.state)

    def _usage(self) -> dict:
        return dict(self.llm.usage) if self.llm else {"calls": 0, "input": 0, "output": 0, "thinking": 0, "latency_ms": 0}

    def _reply_language(self, detected: str) -> str:
        preferred = get_fact(self.customer_id, "preferred_language")
        if preferred:
            return "hinglish" if preferred.lower() in ("hinglish", "hindi") else "en"
        return reply_language(detected)

    def _clear_pending(self) -> None:
        self.state.pending_action_id = None
        self.state.pending_action_description = None

    def opening_message(self) -> str:
        lang = self._reply_language(self.state.language)
        if self.state.pending_action_id:
            return t("pending_offer", lang, action=self.state.pending_action_description or "make the change")
        task = self.state.active_task
        if task and task.get("status") == "running":
            return t("resume_offer", lang, goal=preview(task.get("goal", ""), 80))
        return t("greeting", lang)

    def history(self) -> list[dict]:
        return get_messages(self.state.session_id)

    # ------------------------------------------------------------------ main entry
    def handle(self, message: str) -> TurnResult:
        started = time.perf_counter()
        usage_before = self._usage()
        state = self.state
        state.turn += 1
        detected = detect_language(message)
        lang = self._reply_language(detected["lang"])
        state.language = lang
        set_context(customer_id=self.customer_id, session_id=state.session_id, session_date=self.session_date,
                    turn=state.turn, language=detected["lang"])
        log_event("turn_start", language=detected["lang"], hinglish_ratio=detected["hinglish_ratio"],
                  chars=len(message))
        history_msgs = get_messages(state.session_id)
        add_message(state, "user", message)
        result = TurnResult(reply="", language=detected["lang"], reply_language=lang)
        try:
            reply = self._route(message, lang, detected["lang"], history_msgs, result)
        except Exception as exc:  # never crash the chat; never claim success
            log_event("error", where="handle", error=type(exc).__name__, detail=str(exc)[:300])
            reply = t("system_error", lang)
            result.route = result.route or "error"
        result.reply = reply or t("clarify", lang)
        add_message(self.state, "assistant", result.reply)
        self._save()
        usage_after = self._usage()
        result.llm_calls = usage_after["calls"] - usage_before["calls"]
        result.input_tokens = usage_after["input"] - usage_before["input"]
        result.output_tokens = usage_after["output"] - usage_before["output"]
        result.thinking_tokens = usage_after["thinking"] - usage_before["thinking"]
        result.latency_ms = round((time.perf_counter() - started) * 1000, 1)
        log_event("turn_end", route=result.route, intents=result.intents, missing=result.missing_slots,
                  tools=result.tools, tool_statuses=result.tool_statuses, llm_calls=result.llm_calls,
                  input_tokens=result.input_tokens, output_tokens=result.output_tokens,
                  thinking_tokens=result.thinking_tokens, latency_ms=result.latency_ms,
                  stop_reason=result.stop_reason, react_steps=result.react_steps,
                  guard_triggered=result.guard_triggered, reply_language=lang,
                  nlu_fallback=(result.nlu_meta or {}).get("fallback"), nlu_repaired=(result.nlu_meta or {}).get("repaired"),
                  reply_preview=preview(result.reply))
        return result

    # ------------------------------------------------------------------ routing
    def _route(self, message: str, lang: str, detected: str, history_msgs: list[dict], res: TurnResult) -> str:
        state = self.state
        notes_before: list[str] = []

        # 1. waiting for a yes/no on a data change
        if state.pending_action_id:
            decision = classify_confirmation(message)
            if decision == "yes":
                res.route = "confirm"
                return self._confirm(lang, history_msgs, res)
            if decision == "no":
                cancel_pending(state.pending_action_id, self.ctx)
                self._clear_pending()
                if state.active_task and state.active_task.get("status") == "awaiting_confirmation":
                    state.active_task["status"] = "stopped"
                res.route = "cancel"
                return t("cancelled", lang)
            if len(message.split()) <= 4:
                res.route = "confirm_unclear"
                return t("confirm_unclear", lang, action=state.pending_action_description or "")
            cancel_pending(state.pending_action_id, self.ctx)
            self._clear_pending()
            if state.active_task and state.active_task.get("status") == "awaiting_confirmation":
                state.active_task["status"] = "stopped"
            notes_before.append(t("pending_dropped", lang))

        # 2. waiting for consent to remember a preference
        if state.pending_memory:
            decision = classify_confirmation(message)
            pending = state.pending_memory
            if decision in ("yes", "no"):
                state.pending_memory = None
                res.route = "memory_consent"
                if decision == "no":
                    scrub_session_messages(self.customer_id, state.session_id, [pending["value"]])
                    return t("memory_not_saved", lang)
                saved = save_fact(self.customer_id, pending["key"], pending["value"], session_id=state.session_id,
                                  session_date=self.session_date, consent=True)
                lang = self._reply_language(detected)
                label = memory_label(pending["key"], lang)
                if saved["action"] == "updated":
                    return t("memory_updated", lang, label=label, value=pending["value"])
                if saved["action"] == "unchanged":
                    return t("memory_unchanged", lang)
                return t("memory_saved", lang)
            state.pending_memory = None

        # 3. resume an interrupted multi-step task
        task = state.active_task
        if task and task.get("status") == "running" and is_resume_request(message) and self._agent_enabled():
            res.route = "react_resume"
            hist = build_history(state, history_msgs, llm=self.llm)
            memory = memory_lines(retrieve(self.customer_id, task["goal"], self.ctx.session_date))
            before = len(task["steps"])
            outcome = ReActAgent(self.llm, self.ctx, state, self.profile["service_area"], self._save).resume(memory, hist["lines"])
            return self._finish_outcome(outcome, res, [], before)

        # 4. understand
        hist = build_history(state, history_msgs, llm=self.llm)
        nlu, meta = understand(message, self.ctx.session_date, self.profile["service_area"], hist["lines"],
                               state.pending_intents, self.llm)
        res.nlu_meta = meta
        parsed = self._merge_pending(post_process(nlu, message, self.ctx.session_date, self.profile["service_area"]))
        res.intents = [p.intent for p in parsed]
        state.last_intents = res.intents
        log_event("understand", method=meta["method"], intents=res.intents,
                  slots=[{k: v for k, v in p.slots.items() if k not in ("memory_value", "description")} for p in parsed],
                  missing=[p.missing for p in parsed], errors=[p.errors for p in parsed],
                  fallback=meta["fallback"], repaired=meta["repaired"])

        # 5. route
        if parsed and all(p.intent in ("confirm", "deny") for p in parsed):
            res.route = "nothing_pending"
            return t("nothing_pending", lang)
        in_scope = [p for p in parsed if p.intent not in ("out_of_scope", "confirm", "deny", "other")]
        out_of_scope = any(p.intent == "out_of_scope" for p in parsed)
        if not in_scope:
            if out_of_scope:
                res.route = "refuse"
                return " ".join(notes_before + [t("out_of_scope", lang)])
            res.route = "clarify"
            return " ".join(notes_before + [t("clarify", lang)])

        parts = list(notes_before)
        for p in [x for x in in_scope if x.intent in MEMORY_INTENTS]:
            parts.append(self._memory(p, lang, detected, res))
            lang = self._reply_language(detected)

        actions = [p for p in in_scope if p.intent in INTENT_TOOL]
        direct = [p for p in in_scope if p.intent in ("greeting", "faq")]
        if direct and not actions:
            kind = "faq" if any(p.intent == "faq" for p in direct) else "greeting"
            res.route = res.route or kind
            parts.append(direct_reply(self.llm, session_date=self.session_date, lang=lang, message=message, kind=kind,
                                      history=hist["lines"]))

        if actions:
            notes: list[str] = [e for p in actions for e in p.errors]
            ready = [p for p in actions if not p.missing and not p.errors]
            waiting = [p for p in actions if p.missing and not p.errors]
            if waiting:
                state.pending_intents = [{"intent": p.intent, "slots": p.slots, "missing": p.missing,
                                          "defaulted": p.defaulted} for p in waiting]
                res.missing_slots = sorted({s for p in waiting for s in p.missing})
                notes.append(t("ask_missing", lang, slots=slot_text(res.missing_slots, lang)))
            if out_of_scope:
                notes.append(t("partial_out_of_scope", lang))
            if ready:
                parts.append(self._act(ready, message, lang, hist, res, notes))
            else:
                res.route = res.route or ("ask_missing" if waiting else "invalid_request")
                parts.append(" ".join(notes))
        elif out_of_scope:
            parts.append(t("partial_out_of_scope", lang))
        return " ".join(p for p in parts if p).strip()

    def _agent_enabled(self) -> bool:
        return self.llm is not None and settings.response_mode == "llm"

    def _merge_pending(self, parsed: list[ParsedIntent]) -> list[ParsedIntent]:
        """Combine a reply like 'October' with the request that was waiting for it."""
        pending = self.state.pending_intents
        if not pending:
            return parsed
        self.state.pending_intents = []
        pending_names = {p["intent"] for p in pending}
        new_requests = [p for p in parsed if p.intent not in ("other", "confirm", "deny") and p.intent not in pending_names]
        fillers = [p for p in parsed if p.intent == "other" or p.intent in pending_names]
        if new_requests and not fillers:
            return parsed  # the customer changed topic: drop the half-filled request
        merged = []
        for item in pending:
            slots = dict(item["slots"])
            for filler in fillers:
                for key, value in filler.slots.items():
                    if value not in (None, "") and slots.get(key) in (None, ""):
                        slots[key] = value
            merged.append(ParsedIntent(item["intent"], slots, missing_slots(item["intent"], slots), [],
                                       item.get("defaulted", [])))
        log_event("merge_pending", merged=[m.intent for m in merged], still_missing=[m.missing for m in merged])
        return merged + new_requests

    # ------------------------------------------------------------------ acting
    def _tool_args(self, parsed: ParsedIntent) -> dict:
        return {k: parsed.slots[k] for k in TOOL_ARGS.get(parsed.intent, ()) if parsed.slots.get(k) not in (None, "")}

    def _act(self, ready: list[ParsedIntent], message: str, lang: str, hist: dict, res: TurnResult,
             notes: list[str]) -> str:
        memory = memory_lines(retrieve(self.customer_id, message, self.ctx.session_date))
        mode = settings.orchestration
        needs_agent = mode == "react_only" or len(ready) > 1 or any(p.intent in AGENT_INTENTS for p in ready)
        hint = "; ".join(f"{p.intent} {json.dumps(self._tool_args(p), default=str)}" for p in ready)
        if self._agent_enabled() and needs_agent:
            if mode == "baseline":
                res.route = "baseline"
                outcome = run_plan_execute(self.llm, self.ctx, self.profile["service_area"], message, hint, lang,
                                           memory, hist["lines"])
            else:
                res.route = "react"
                outcome = ReActAgent(self.llm, self.ctx, self.state, self.profile["service_area"], self._save).start(
                    message, hint, lang, memory, hist["lines"])
            return self._finish_outcome(outcome, res, notes, 0)

        res.route = "workflow"
        observations = []
        for p in ready:
            obs = execute_tool(INTENT_TOOL[p.intent], self._tool_args(p), self.ctx)
            observations.append(obs)
            res.tools.append(obs.get("tool"))
            res.tool_statuses.append(obs.get("status"))
            if obs.get("ok") and obs.get("status") == "confirmation_required":
                self.state.pending_action_id = obs["pending_action_id"]
                self.state.pending_action_description = obs.get("action_description")
                break
        if self.state.pending_action_id:
            # confirmation prompts are deterministic, never LLM-written
            return " ".join([format_observation(o, lang) for o in observations] + notes)
        reply, triggered, report = compose_reply(self.llm, session_date=self.session_date, lang=lang, message=message,
                                                 observations=observations, memory=memory, history=hist["lines"],
                                                 summary=hist["summary"], notes=notes)
        res.guard_triggered = triggered
        res.budget = report
        return reply

    def _finish_outcome(self, outcome: ReActOutcome, res: TurnResult, notes: list[str], steps_before: int) -> str:
        new_steps = outcome.steps[steps_before:]
        res.tools += [s["action"]["tool"] for s in new_steps]
        res.tool_statuses += [s["observation"].get("status") for s in new_steps]
        res.stop_reason = outcome.stop_reason
        res.react_steps += len(new_steps)
        res.guard_triggered = res.guard_triggered or outcome.guard_triggered
        if outcome.pending_action_id:
            self.state.pending_action_id = outcome.pending_action_id
            self.state.pending_action_description = outcome.pending_description
        return " ".join([outcome.reply] + notes).strip()

    def _confirm(self, lang: str, history_msgs: list[dict], res: TurnResult) -> str:
        state = self.state
        action_id = state.pending_action_id
        obs = execute_pending(action_id, self.ctx)
        res.tools.append(obs.get("tool"))
        res.tool_statuses.append(obs.get("status"))
        if not obs.get("ok") and obs.get("retryable"):
            res.route = "confirm_failed"
            return t("retry_failed", lang, message=obs.get("message", ""))  # still pending: "yes" retries
        self._clear_pending()
        if obs.get("ok") and obs.get("status") == "executed":
            self._record_event(obs)
        task = state.active_task
        if task and task.get("status") == "awaiting_confirmation":
            if self._agent_enabled():
                task["steps"].append({"thought": "The customer confirmed the pending change.",
                                      "action": {"tool": obs.get("tool"), "args": {"confirmed_action": action_id}},
                                      "observation": obs})
                self._save()
                hist = build_history(state, history_msgs, llm=self.llm)
                memory = memory_lines(retrieve(self.customer_id, task["goal"], self.ctx.session_date))
                res.route = "confirm_resume"
                before = len(task["steps"])
                outcome = ReActAgent(self.llm, self.ctx, state, self.profile["service_area"], self._save).resume(
                    memory, hist["lines"])
                reply = self._finish_outcome(outcome, res, [], before)
                # the confirmed result is always stated deterministically as well
                if obs.get("status") == "executed" and format_observation(obs, lang) not in reply:
                    ref = (obs.get("data") or {}).get("reading_id") or (obs.get("data") or {}).get("complaint_id")
                    if ref and ref not in reply:
                        reply = format_observation(obs, lang) + " " + reply
                return reply
            task["status"] = "done"
        hist = build_history(state, history_msgs, llm=self.llm)
        reply, triggered, report = compose_reply(self.llm, session_date=self.session_date, lang=lang,
                                                 message="(The customer confirmed the pending change.)",
                                                 observations=[obs], history=hist["lines"], summary=hist["summary"])
        res.guard_triggered = triggered
        res.budget = report
        return reply

    def _record_event(self, obs: dict) -> None:
        data = obs.get("data") or {}
        if obs.get("tool") == "submit_meter_reading":
            add_event(self.customer_id, self.state.session_id, self.session_date, "meter_reading",
                      f"Submitted meter reading {data['reading_value']:g} dated {data['reading_date']} (ref {data['reading_id']})")
        elif obs.get("tool") == "report_outage":
            add_event(self.customer_id, self.state.session_id, self.session_date, "outage_complaint",
                      f"Registered a no-power complaint for {data['service_area']} (ref {data['complaint_id']})")

    # ------------------------------------------------------------------ memory requests
    def _memory(self, parsed: ParsedIntent, lang: str, detected: str, res: TurnResult) -> str:
        key = parsed.slots.get("memory_key")
        if parsed.intent == "memory_recall":
            res.route = res.route or "memory_recall"
            data = recall_all(self.customer_id)
            log_event("memory_recall", facts=len(data["facts"]), events=len(data["events"]))
            if not data["facts"] and not data["events"]:
                return t("memory_none", lang)
            lines = [t("memory_header", lang)]
            lines += [f"- {memory_label(f['memory_key'], lang)}: {f['memory_value']} (saved {f['updated_at'][:10]})"
                      for f in data["facts"]]
            lines += [f"- {e['event_date']}: {e['summary']}" for e in data["events"]]
            return "\n".join(lines)
        if parsed.intent == "memory_forget":
            res.route = res.route or "memory_forget"
            if not key:
                return t("memory_unknown_key", lang)
            self._save()
            report = forget(self.customer_id, key)
            fresh = load_state(self.state.session_id)  # pick up the scrubbed summary
            if fresh:
                self.state.__dict__.update(fresh.__dict__)
            if key == "all":
                return t("memory_forgot_all", lang)
            label = memory_label(key, lang)
            if report["facts_deleted"] == 0:
                return t("memory_forget_none", lang, label=label)
            return t("memory_forgotten", lang, label=label)
        # memory_save: ask for consent first (privacy rule)
        value = parsed.slots.get("memory_value")
        if not key or not value:
            res.route = res.route or "memory_unclear"
            return t("memory_unknown_key", lang)
        self.state.pending_memory = {"key": key, "value": value}
        res.route = res.route or "memory_consent_request"
        return t("memory_consent", lang, label=memory_label(key, lang), value=value)


# Compatibility wrapper for the original scaffold signature.
_bots: dict[str, ServiceMate] = {}


def handle_message(customer_id: str, message: str, session_date: str | None = None) -> str:
    session_date = session_date or date.today().isoformat()
    key = f"{customer_id}|{session_date}"
    if key not in _bots:
        _bots[key] = ServiceMate(customer_id, session_date)
    return _bots[key].handle(message).reply
