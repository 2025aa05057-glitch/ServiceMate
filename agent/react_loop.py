# Conv AI Assignment
# Group: 140
# Project: Electricity Customer Service


"""Own ReAct loop: think -> act (one tool) -> observe -> repeat (Task 3b, 3d).

Stopping rules
  * final_answer                 - the model is done (reply passes guard_reply first)
  * confirmation_required        - a data-changing tool was requested; the loop pauses,
                                   the system asks the customer, and resumes after "yes"
  * MAX_REACT_STEPS              - step limit reached
  * MAX_CONSECUTIVE_TOOL_ERRORS  - too many failures in a row
  * 2 invalid model outputs      - the model cannot follow the format
Adapting to errors: a call that failed is remembered by its signature (tool + args).
If the model asks for the identical call again it is NOT executed; the observation tells
the model to change its plan instead.
Restart: the task (goal, steps, observations, status) lives in state.active_task and is
saved after every step, so ``resume()`` can continue it after a program restart.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from agent.formatting import format_observation
from agent.guards import guard_reply
from agent.language import reply_language, t
from agent.prompt_loader import render
from agent.schemas import validate_react_step
from agent.token_budget import PromptBudget, Section
from config import settings
from logging_utils import log_event, preview
from tools.registry import execute_tool, tool_catalog_text
from tools.schema import ValidationFailed


@dataclass
class ReActOutcome:
    reply: str
    stop_reason: str
    steps: list = field(default_factory=list)
    observations: list = field(default_factory=list)
    pending_action_id: str | None = None
    pending_description: str | None = None
    guard_triggered: bool = False


def _signature(action: dict) -> str:
    return json.dumps({"tool": action.get("tool"), "args": action.get("args") or {}}, sort_keys=True, default=str)


def _compact(obs: dict) -> str:
    keep = {k: obs.get(k) for k in ("ok", "status", "data", "error", "message", "action_description") if obs.get(k) is not None}
    return json.dumps(keep, ensure_ascii=False, default=str)


class ReActAgent:
    def __init__(self, llm, ctx, state, home_area: str | None, persist):
        self.llm = llm
        self.ctx = ctx
        self.state = state
        self.home_area = home_area
        self.persist = persist

    # ------------------------------------------------------------------ entry points
    def start(self, goal: str, intents_hint: str, lang: str, memory: list[str], history: list[str]) -> ReActOutcome:
        self.state.active_task = {"goal": goal, "intents": intents_hint, "lang": lang, "steps": [],
                                  "status": "running", "invalid_outputs": 0}
        self.persist()
        log_event("react_start", goal=preview(goal), intents=intents_hint)
        return self._loop(memory, history)

    def resume(self, memory: list[str], history: list[str]) -> ReActOutcome:
        task = self.state.active_task
        task["status"] = "running"
        self.persist()
        log_event("react_resume", steps_done=len(task["steps"]))
        return self._loop(memory, history)

    # ------------------------------------------------------------------ the loop
    def _loop(self, memory: list[str], history: list[str]) -> ReActOutcome:
        task = self.state.active_task
        lang = task.get("lang", "en")
        steps = task["steps"]
        failed = {_signature(s["action"]) for s in steps if s.get("action") and not s["observation"].get("ok")}
        consecutive_errors = 0
        for s in reversed(steps):
            if s["observation"].get("ok"):
                break
            consecutive_errors += 1

        while len(steps) < settings.max_react_steps:
            step_no = len(steps) + 1
            system, user = self._prompt(task, memory, history, lang)
            data, response, error = self.llm.generate_json(system, [{"role": "user", "content": user}],
                                                           temperature=settings.temperature_react, purpose="react_step")
            parsed = None
            if error is None:
                try:
                    parsed = validate_react_step(data)
                except ValidationFailed as exc:
                    error = str(exc)
            if parsed is None:
                task["invalid_outputs"] = task.get("invalid_outputs", 0) + 1
                log_event("react_invalid_output", step=step_no, error=(error or "")[:200])
                self.persist()
                if task["invalid_outputs"] >= 2 or not response.ok:
                    return self._stop("invalid_output", lang)
                continue

            log_event("react_think", step=step_no, thought=preview(parsed["thought"]),
                      action=parsed.get("action", {}).get("tool"), final=("final_answer" in parsed),
                      input_tokens=response.input_tokens, output_tokens=response.output_tokens)

            if "final_answer" in parsed:
                observations = [s["observation"] for s in steps]
                answer, triggered = guard_reply(parsed["final_answer"], observations, lang)
                task["status"] = "done"
                self.persist()
                log_event("react_stop", reason="final_answer", steps=len(steps), guard_triggered=triggered)
                return ReActOutcome(answer, "final_answer", steps, observations, guard_triggered=triggered)

            action = parsed["action"]
            signature = _signature(action)
            if signature in failed:
                observation = {"ok": False, "tool": action["tool"], "status": "error", "error": "repeated_failed_call",
                               "message": "This exact call already failed. Do not repeat it: use different arguments, "
                                          "another tool, or give the final answer explaining the problem."}
                log_event("react_blocked_repeat", step=step_no, tool=action["tool"])
            else:
                observation = execute_tool(action["tool"], action["args"], self.ctx)
            steps.append({"thought": parsed["thought"], "action": action, "observation": observation})
            log_event("react_observe", step=step_no, tool=action["tool"], ok=observation.get("ok"),
                      status=observation.get("status"), error=observation.get("error"))
            self.persist()

            if observation.get("ok") and observation.get("status") == "confirmation_required":
                task["status"] = "awaiting_confirmation"
                self.persist()
                earlier = [format_observation(s["observation"], lang) for s in steps[:-1]
                           if s["observation"].get("ok") and not s["observation"].get("mutating")]
                reply = " ".join(earlier + [format_observation(observation, lang)])
                log_event("react_stop", reason="confirmation_required", steps=len(steps))
                return ReActOutcome(reply, "confirmation_required", steps, [s["observation"] for s in steps],
                                    pending_action_id=observation["pending_action_id"],
                                    pending_description=observation.get("action_description"))
            if observation.get("ok"):
                consecutive_errors = 0
            else:
                failed.add(signature)
                consecutive_errors += 1
                if consecutive_errors >= settings.max_consecutive_tool_errors:
                    return self._stop("too_many_errors", lang)
        return self._stop("max_steps", lang)

    # ------------------------------------------------------------------ helpers
    def _stop(self, reason: str, lang: str) -> ReActOutcome:
        task = self.state.active_task
        task["status"] = "stopped"
        self.persist()
        steps = task["steps"]
        observations = [s["observation"] for s in steps]
        done = [format_observation(o, lang) for o in observations if o.get("ok") and o.get("status") != "confirmation_required"]
        failed = [format_observation(o, lang) for o in observations if not o.get("ok")]
        details = " ".join(done + failed[-1:]) or ("Kuch bhi badla nahi gaya." if reply_language(lang) == "hinglish"
                                                   else "Nothing was changed.")
        log_event("react_stop", reason=reason, steps=len(steps))
        return ReActOutcome(t("stopped", lang, details=details), reason, steps, observations)

    def _prompt(self, task: dict, memory: list[str], history: list[str], lang: str) -> tuple[str, str]:
        system = render("react", session_date=self.ctx.session_date.isoformat(), home_area=self.home_area or "unknown",
                        tools=tool_catalog_text(), reply_language=reply_language(lang))
        scratch = []
        for i, s in enumerate(task["steps"], 1):
            scratch.append(f"Step {i}\nThought: {s['thought']}\nAction: {s['action']['tool']} "
                           f"{json.dumps(s['action']['args'], default=str)}\nObservation: {_compact(s['observation'])}")
        sections = [
            Section("system", [system], priority=10, required=True),
            Section("memory", list(memory), priority=3),
            Section("history", list(history), priority=1),
            Section("goal", [f"CUSTOMER REQUEST: {task['goal']}\nUNDERSTOOD AS: {task.get('intents', '')}"],
                    priority=10, required=True),
            Section("scratchpad", scratch, priority=6, required=True),
        ]
        texts, _ = PromptBudget().fit(sections, purpose="react_step")
        user = "\n\n".join(p for p in [
            f"CUSTOMER MEMORY:\n{texts['memory']}" if texts["memory"] else "",
            f"CONVERSATION SO FAR:\n{texts['history']}" if texts["history"] else "",
            texts["goal"],
            f"STEPS SO FAR:\n{texts['scratchpad']}" if texts["scratchpad"] else "STEPS SO FAR: none",
            "Return the next step as JSON.",
        ] if p)
        return texts["system"], user
