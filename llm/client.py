"""Provider-neutral LLM client with throttling, retries and token/latency logging.

Supported providers:
  gemini  - Google Gemini via the ``google-genai`` SDK (GEMINI_API_KEY)
  openai  - OpenAI via the ``openai`` SDK (OPENAI_API_KEY)
  mock    - scripted responses, used by the unit tests (no network)

Every call is logged as an ``llm_call`` event with input/output/thinking tokens
(as reported by the provider), latency, purpose (nlu, react_step, respond ...), model
and attempt number. Report figures for tokens, cost and latency come from these lines.
"""
from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass
from typing import Callable

from config import settings
from logging_utils import log_event, preview


@dataclass
class LLMResponse:
    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0
    latency_ms: float = 0.0
    model: str = ""
    ok: bool = True
    error: str | None = None


class LLMConfigError(Exception):
    pass


class _RateLimiter:
    """Keeps requests under the free-tier requests-per-minute limit."""

    def __init__(self):
        self._lock = threading.Lock()
        self._last = 0.0

    def wait(self) -> None:
        rpm = max(1, settings.requests_per_minute)
        interval = 60.0 / rpm
        with self._lock:
            delay = self._last + interval - time.time()
            if delay > 0:
                time.sleep(delay)
            self._last = time.time()


_limiter = _RateLimiter()


def parse_json(text: str) -> tuple[dict | None, str | None]:
    """Parse a JSON object from model output, tolerating ``` fences and extra prose."""
    if not text:
        return None, "empty output"
    cleaned = re.sub(r"```(?:json)?", "", text).strip()
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start == -1 or end <= start:
            return None, "no JSON object found"
        try:
            data = json.loads(cleaned[start:end + 1])
        except json.JSONDecodeError as exc:
            return None, f"invalid JSON: {exc.msg}"
    if not isinstance(data, dict):
        return None, "top-level JSON value must be an object"
    return data, None


def _estimate(text: str) -> int:
    return max(1, len(text) // 4) if text else 0


def _is_retryable(exc: Exception) -> bool:
    text = f"{type(exc).__name__} {exc}".lower()
    return any(s in text for s in ("429", "resource_exhausted", "rate", "quota", "503", "500", "unavailable",
                                   "timeout", "timed out", "overloaded", "deadline"))


def _retry_delay(exc: Exception, attempt: int) -> float:
    match = re.search(r"retry(?:[_ ]?delay)?[^0-9]{0,20}(\d+(?:\.\d+)?)\s*s", str(exc), re.I)
    if match:
        return min(float(match.group(1)) + 1, 90)
    return min(2 ** (attempt + 1), 60)


class LLMClient:
    def __init__(self, provider: str | None = None, model: str | None = None,
                 scripted: list | Callable | None = None):
        self.provider = provider or ("mock" if scripted is not None else settings.llm_provider)
        self.model = model or settings.model_name
        self._scripted = scripted
        self._client = None
        self.usage = {"calls": 0, "input": 0, "output": 0, "thinking": 0, "latency_ms": 0.0}

    # ------------------------------------------------------------------ public API
    def generate(self, system: str, messages: list[dict], temperature: float = 0.0, json_mode: bool = False,
                 purpose: str = "", max_tokens: int | None = None) -> LLMResponse:
        max_tokens = max_tokens or settings.max_output_tokens
        prompt_chars = len(system) + sum(len(m["content"]) for m in messages)
        for attempt in range(settings.max_retries + 1):
            if self.provider != "mock":
                _limiter.wait()
            started = time.perf_counter()
            try:
                text, tin, tout, tthink = self._call(system, messages, temperature, json_mode, max_tokens, purpose)
            except LLMConfigError:
                raise
            except Exception as exc:  # provider errors
                latency = round((time.perf_counter() - started) * 1000, 1)
                retryable = _is_retryable(exc)
                log_event("llm_call", purpose=purpose, provider=self.provider, model=self.model, ok=False,
                          attempt=attempt, error=type(exc).__name__, detail=str(exc)[:200], retryable=retryable,
                          latency_ms=latency)
                if retryable and attempt < settings.max_retries:
                    time.sleep(_retry_delay(exc, attempt))
                    continue
                return LLMResponse(text="", ok=False, error=str(exc)[:300], model=self.model, latency_ms=latency)
            latency = round((time.perf_counter() - started) * 1000, 1)
            self.usage["calls"] += 1
            self.usage["input"] += tin
            self.usage["output"] += tout
            self.usage["thinking"] += tthink
            self.usage["latency_ms"] += latency
            log_event("llm_call", purpose=purpose, provider=self.provider, model=self.model, ok=True,
                      attempt=attempt, temperature=temperature, json_mode=json_mode, prompt_chars=prompt_chars,
                      input_tokens=tin, output_tokens=tout, thinking_tokens=tthink, latency_ms=latency,
                      output_preview=preview(text))
            return LLMResponse(text=text, input_tokens=tin, output_tokens=tout, thinking_tokens=tthink,
                               latency_ms=latency, model=self.model)
        return LLMResponse(text="", ok=False, error="retries exhausted", model=self.model)

    def generate_json(self, system: str, messages: list[dict], **kwargs) -> tuple[dict | None, LLMResponse, str | None]:
        response = self.generate(system, messages, json_mode=True, **kwargs)
        if not response.ok:
            return None, response, f"llm_error: {response.error}"
        data, error = parse_json(response.text)
        return data, response, error

    # ------------------------------------------------------------------ providers
    def _call(self, system, messages, temperature, json_mode, max_tokens, purpose):
        if self.provider == "gemini":
            return self._call_gemini(system, messages, temperature, json_mode, max_tokens)
        if self.provider == "openai":
            return self._call_openai(system, messages, temperature, json_mode, max_tokens)
        if self.provider == "mock":
            return self._call_mock(system, messages, purpose)
        raise LLMConfigError(f"Unknown LLM_PROVIDER '{self.provider}'")

    def _call_gemini(self, system, messages, temperature, json_mode, max_tokens):
        try:
            from google import genai
            from google.genai import types
        except ImportError as exc:
            raise LLMConfigError("Install the Gemini SDK: pip install google-genai") from exc
        if not settings.gemini_api_key:
            raise LLMConfigError("GEMINI_API_KEY is not set (copy .env.example to .env)")
        if self._client is None:
            self._client = genai.Client(api_key=settings.gemini_api_key)
        contents = [
            types.Content(role="user" if m["role"] == "user" else "model", parts=[types.Part(text=m["content"])])
            for m in messages
        ]
        config = {"system_instruction": system, "temperature": temperature, "max_output_tokens": max_tokens}
        if json_mode:
            config["response_mime_type"] = "application/json"
        if str(settings.thinking_budget).strip() != "":
            config["thinking_config"] = types.ThinkingConfig(thinking_budget=int(settings.thinking_budget))
        response = self._client.models.generate_content(
            model=self.model, contents=contents, config=types.GenerateContentConfig(**config)
        )
        usage = response.usage_metadata
        text = response.text or ""
        return (text,
                getattr(usage, "prompt_token_count", 0) or 0,
                getattr(usage, "candidates_token_count", 0) or 0,
                getattr(usage, "thoughts_token_count", 0) or 0)

    def _call_openai(self, system, messages, temperature, json_mode, max_tokens):
        try:
            from openai import OpenAI
        except ImportError as exc:
            raise LLMConfigError("Install the OpenAI SDK: pip install openai") from exc
        if not settings.openai_api_key:
            raise LLMConfigError("OPENAI_API_KEY is not set (copy .env.example to .env)")
        if self._client is None:
            self._client = OpenAI(api_key=settings.openai_api_key)
        kwargs = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}] + messages,
            "temperature": temperature,
            "max_completion_tokens": max_tokens,
        }
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        response = self._client.chat.completions.create(**kwargs)
        usage = response.usage
        details = getattr(usage, "completion_tokens_details", None)
        reasoning = getattr(details, "reasoning_tokens", 0) or 0 if details else 0
        return (response.choices[0].message.content or "", usage.prompt_tokens, usage.completion_tokens, reasoning)

    def _call_mock(self, system, messages, purpose):
        if callable(self._scripted):
            text = self._scripted(system, messages, purpose)
        elif self._scripted:
            text = self._scripted.pop(0)
        else:
            raise RuntimeError("mock LLM has no scripted responses left")
        if isinstance(text, Exception):
            raise text
        if not isinstance(text, str):
            text = json.dumps(text)
        return text, _estimate(system) + sum(_estimate(m["content"]) for m in messages), _estimate(text), 0
