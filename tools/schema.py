"""Small, explicit input-validation layer for tool arguments.

Each tool declares its arguments as ``Arg`` objects. ``ArgSchema.validate`` coerces
types, applies range/pattern checks and an optional cross-field check, and raises
``ValidationFailed`` with readable messages that are fed back to the agent.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any, Callable


class ValidationFailed(Exception):
    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("; ".join(errors))


@dataclass
class Arg:
    name: str
    type: str = "string"  # string | number | integer
    required: bool = False
    default: Any = None
    description: str = ""
    pattern: str | None = None
    minimum: float | None = None
    maximum: float | None = None
    max_length: int | None = None


class ArgSchema:
    def __init__(self, *args: Arg, check: Callable[[dict], str | None] | None = None):
        self.args = args
        self.check = check

    @property
    def names(self) -> set[str]:
        return {a.name for a in self.args}

    def validate(self, raw: dict | None) -> dict:
        if raw is None:
            raw = {}
        if not isinstance(raw, dict):
            raise ValidationFailed(["arguments must be a JSON object"])
        out: dict = {}
        errors: list[str] = []
        for arg in self.args:
            value = raw.get(arg.name)
            if value is None or (isinstance(value, str) and not value.strip()):
                if arg.required:
                    errors.append(f"{arg.name}: is required")
                out[arg.name] = arg.default
                continue
            try:
                value = self._coerce(arg, value)
            except ValueError as exc:
                errors.append(f"{arg.name}: {exc}")
                continue
            if arg.pattern and not re.fullmatch(arg.pattern, str(value)):
                errors.append(f"{arg.name}: has the wrong format ({arg.description or arg.pattern})")
            if arg.minimum is not None and value <= arg.minimum:
                errors.append(f"{arg.name}: must be greater than {arg.minimum:g}")
            if arg.maximum is not None and value >= arg.maximum:
                errors.append(f"{arg.name}: must be less than {arg.maximum:g}")
            if arg.max_length is not None and len(str(value)) > arg.max_length:
                errors.append(f"{arg.name}: must be at most {arg.max_length} characters")
            out[arg.name] = value
        if not errors and self.check:
            message = self.check(out)
            if message:
                errors.append(message)
        if errors:
            raise ValidationFailed(errors)
        return out

    @staticmethod
    def _coerce(arg: Arg, value):
        if arg.type == "number":
            number = float(str(value).replace(",", "").strip())
            if math.isnan(number) or math.isinf(number):
                raise ValueError("must be a finite number")
            return number
        if arg.type == "integer":
            return int(float(str(value).strip()))
        return str(value).strip()

    def describe(self) -> str:
        if not self.args:
            return "none"
        parts = []
        for arg in self.args:
            need = "required" if arg.required else "optional"
            parts.append(f"{arg.name} ({arg.type}, {need}): {arg.description}")
        return "; ".join(parts)
