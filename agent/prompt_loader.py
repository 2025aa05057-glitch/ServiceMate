# Conv AI Assignment
# Group: 140
# Project: Electricity Customer Service


"""Loads prompt templates from the /prompts folder and fills {{placeholders}}."""
from __future__ import annotations

from pathlib import Path

from config import BASE_DIR, settings

PROMPT_DIR = Path(BASE_DIR) / "prompts"


def load_prompt(name: str) -> str:
    return (PROMPT_DIR / f"{name}.md").read_text(encoding="utf-8")


def render(name: str, **values) -> str:
    text = load_prompt(name)
    for key, value in values.items():
        text = text.replace("{{" + key + "}}", str(value))
    return text


def system_prompt(session_date: str, version: str | None = None) -> str:
    return render(f"system_{version or settings.prompt_version}", session_date=session_date)
