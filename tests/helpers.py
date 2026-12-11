"""Shared test helpers: an isolated database per test and a scripted mock LLM."""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config import settings  # noqa: E402

DEFAULTS = dict(nlu_method="rules", response_mode="template", tool_fault_rate=0.0, orchestration="router",
                stm_strategy="summary_window", stm_window=6, budget_strategy="priority", ltm_strategy="ranked",
                max_react_steps=6, max_consecutive_tool_errors=3, outage_cache=True, context_budget=6000,
                reply_reserve=500, prompt_version="v2", requests_per_minute=600, max_retries=0)


def fresh_env(**overrides) -> str:
    folder = tempfile.mkdtemp(prefix="servicemate_test_")
    settings.override(database_path=f"{folder}/test.db", log_path=f"{folder}/test.jsonl", **DEFAULTS)
    settings.override(**overrides)
    from database.seed import reset_database
    from tools.outage_tools import clear_cache
    from tools.registry import reset_fault_rng
    reset_database()
    clear_cache()
    reset_fault_rng()
    return folder


def scripted_llm(by_purpose: dict[str, list]):
    """Mock LLM that answers each purpose (nlu_few_shot, react_step, respond ...) from a queue."""
    from llm.client import LLMClient
    queues = {k: list(v) for k, v in by_purpose.items()}

    def respond(system, messages, purpose):
        queue = queues.get(purpose)
        if not queue:
            raise AssertionError(f"mock LLM has no scripted output for purpose '{purpose}'")
        item = queue.pop(0)
        if isinstance(item, BaseException):
            raise item
        if callable(item):
            item = item(system, messages)
        return item if isinstance(item, str) else json.dumps(item)

    return LLMClient(provider="mock", scripted=respond)


def nlu(*intents, language="en"):
    return {"intents": [{"intent": i, "slots": s} for i, s in intents], "language": language, "missing_slots": []}


def read_log(folder: str) -> list[dict]:
    path = Path(folder) / "test.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
