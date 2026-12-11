"""Short-term (within-session) memory strategies (Task 4b).

  window          - keep only the last STM_WINDOW messages; older ones are forgotten.
  summary_window  - keep the last STM_WINDOW messages verbatim and fold older ones
                    into a running summary (LLM summary, or an extractive summary
                    that keeps lines with numbers/references when no LLM is used).
"""
from __future__ import annotations

import re

from agent.prompt_loader import load_prompt
from agent.token_budget import estimate_tokens
from config import settings
from logging_utils import log_event

KEEP_RE = re.compile(r"\d|MR-|CMP-|B-CUST|prefer|remember|area|reading|bill|outage|complaint", re.I)


def _label(message: dict) -> str:
    return ("Customer: " if message["role"] == "user" else "ServiceMate: ") + message["content"]


def extractive_summary(previous: str, messages: list[dict], max_chars: int = 600) -> str:
    lines = [previous] if previous else []
    for message in messages:
        if KEEP_RE.search(message["content"]):
            lines.append(_label(message)[:140])
    text = " | ".join(lines)
    return text[-max_chars:]


def summarise(previous: str, messages: list[dict], llm=None) -> str:
    if llm is not None and settings.response_mode == "llm":
        body = (f"Current summary: {previous or '(none)'}\n\nNew messages:\n" + "\n".join(_label(m) for m in messages))
        response = llm.generate(load_prompt("summarise"), [{"role": "user", "content": body}],
                                temperature=0.0, purpose="stm_summary", max_tokens=200)
        if response.ok and response.text.strip():
            return response.text.strip()
    return extractive_summary(previous, messages)


def build_history(state, messages: list[dict], llm=None, strategy: str | None = None,
                  window: int | None = None) -> dict:
    """Return the history lines to put in the prompt plus what was forgotten."""
    strategy = strategy or settings.stm_strategy
    window = window or settings.stm_window
    kept = messages[-window:] if len(messages) > window else list(messages)
    dropped = messages[: len(messages) - len(kept)]
    summary = ""
    if strategy == "summary_window":
        fold_until = len(messages) - len(kept)
        if fold_until > state.summary_upto:
            state.summary = summarise(state.summary, messages[state.summary_upto:fold_until], llm)
            state.summary_upto = fold_until
        summary = state.summary
    lines = [_label(m) for m in kept]
    log_event("short_term_memory", strategy=strategy, window=window, kept=len(kept), dropped=len(dropped),
              history_tokens=sum(estimate_tokens(line) for line in lines), summary_tokens=estimate_tokens(summary))
    return {"lines": lines, "summary": summary, "dropped": dropped}
