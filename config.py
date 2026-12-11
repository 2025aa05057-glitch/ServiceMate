"""Central configuration for ServiceMate.

Values come from environment variables (see .env.example). The evaluation runner and
the tests change settings at runtime with ``settings.override(...)``, so every module
reads ``settings.<name>`` at call time instead of copying values at import time.
"""
from __future__ import annotations

import os
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path

try:  # python-dotenv is optional: plain environment variables also work
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    load_dotenv = None

BASE_DIR = Path(__file__).resolve().parent
if load_dotenv:
    load_dotenv(BASE_DIR / ".env")


def _s(name: str, default: str) -> str:
    return os.getenv(name, default)


def _i(name: str, default: int) -> int:
    value = re.sub(r"\s+#.*$", "", os.getenv(name, str(default))).strip()
    return int(value)


def _f(name: str, default: float) -> float:
    value = re.sub(r"\s+#.*$", "", os.getenv(name, str(default))).strip()
    return float(value)


def _b(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


def _p(name: str, default: str) -> str:
    path = Path(os.getenv(name, default))
    return str(path if path.is_absolute() else BASE_DIR / path)


@dataclass
class Settings:
    # --- storage and logging -------------------------------------------------
    database_path: str = field(default_factory=lambda: _p("DATABASE_PATH", "database/servicemate.db"))
    log_path: str = field(default_factory=lambda: _p("LOG_PATH", "logs/execution_log.jsonl"))
    log_salt: str = field(default_factory=lambda: _s("LOG_SALT", "change-me"))
    log_previews: bool = field(default_factory=lambda: _b("LOG_PREVIEWS", True))
    run_id: str = field(default_factory=lambda: _s("RUN_ID", "") or "run-" + uuid.uuid4().hex[:8])

    # --- LLM -------------------------------------------------------------------
    llm_provider: str = field(default_factory=lambda: _s("LLM_PROVIDER", "gemini"))  # gemini | openai
    gemini_api_key: str = field(default_factory=lambda: _s("GEMINI_API_KEY", ""))
    openai_api_key: str = field(default_factory=lambda: _s("OPENAI_API_KEY", ""))
    model_name: str = field(default_factory=lambda: _s("MODEL_NAME", "gemini-3.5-flash"))
    alt_model_name: str = field(default_factory=lambda: _s("ALT_MODEL_NAME", "gemini-3.5-flash-lite"))
    thinking_budget: str = field(default_factory=lambda: _s("THINKING_BUDGET", "0"))  # "" = provider default
    max_output_tokens: int = field(default_factory=lambda: _i("MAX_OUTPUT_TOKENS", 1024))
    temperature_nlu: float = field(default_factory=lambda: _f("TEMPERATURE_NLU", 0.0))
    temperature_react: float = field(default_factory=lambda: _f("TEMPERATURE_REACT", 0.0))
    temperature_response: float = field(default_factory=lambda: _f("TEMPERATURE_RESPONSE", 0.4))
    requests_per_minute: int = field(default_factory=lambda: _i("REQUESTS_PER_MINUTE", 8))
    max_retries: int = field(default_factory=lambda: _i("MAX_RETRIES", 3))

    # --- behaviour switches (used for the experiments in Tasks 2-5) ------------
    prompt_version: str = field(default_factory=lambda: _s("PROMPT_VERSION", "v2"))  # v1 | v2
    nlu_method: str = field(default_factory=lambda: _s("NLU_METHOD", "few_shot"))  # zero_shot | few_shot | step_by_step | rules
    orchestration: str = field(default_factory=lambda: _s("ORCHESTRATION", "router"))  # router | react_only | baseline
    response_mode: str = field(default_factory=lambda: _s("RESPONSE_MODE", "llm"))  # llm | template

    # --- memory ---------------------------------------------------------------
    stm_strategy: str = field(default_factory=lambda: _s("STM_STRATEGY", "summary_window"))  # window | summary_window
    stm_window: int = field(default_factory=lambda: _i("STM_WINDOW", 6))
    ltm_strategy: str = field(default_factory=lambda: _s("LTM_STRATEGY", "ranked"))  # ranked | all
    ltm_top_k: int = field(default_factory=lambda: _i("LTM_TOP_K", 5))

    # --- token budget ------------------------------------------------------------
    context_budget: int = field(default_factory=lambda: _i("CONTEXT_BUDGET", 6000))
    reply_reserve: int = field(default_factory=lambda: _i("REPLY_RESERVE", 500))
    budget_strategy: str = field(default_factory=lambda: _s("BUDGET_STRATEGY", "priority"))  # priority | drop_oldest

    # --- agent -------------------------------------------------------------------
    max_react_steps: int = field(default_factory=lambda: _i("MAX_REACT_STEPS", 6))
    max_consecutive_tool_errors: int = field(default_factory=lambda: _i("MAX_CONSECUTIVE_TOOL_ERRORS", 3))

    # --- failure injection and own improvement -----------------------------------
    tool_fault_rate: float = field(default_factory=lambda: _f("TOOL_FAULT_RATE", 0.0))
    fault_seed: int = field(default_factory=lambda: _i("FAULT_SEED", 42))
    outage_cache: bool = field(default_factory=lambda: _b("OUTAGE_CACHE", True))
    cache_ttl_seconds: int = field(default_factory=lambda: _i("CACHE_TTL_SECONDS", 300))

    def override(self, **kwargs) -> "Settings":
        for key, value in kwargs.items():
            if not hasattr(self, key):
                raise AttributeError(f"Unknown setting: {key}")
            setattr(self, key, value)
        return self

    def snapshot(self) -> dict:
        """Settings without secrets, written into result files for reproducibility."""
        return {k: v for k, v in self.__dict__.items() if "api_key" not in k and k != "log_salt"}


settings = Settings()

# Names kept for compatibility with the original starter scaffold.
APP_NAME = "ServiceMate"
DATABASE_PATH = settings.database_path
LOG_PATH = settings.log_path
