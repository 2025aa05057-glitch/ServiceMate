"""Shared types and helpers for tools."""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import date


@dataclass
class ToolContext:
    """Who is calling and when. customer_id comes from the session, never from the LLM."""
    customer_id: str
    session_id: str
    session_date: date
    language: str = "en"


class ToolError(Exception):
    """A business-rule or system error that is returned to the agent as an observation."""

    def __init__(self, code: str, message: str, retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


def _clean(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", text.lower()).split())


def resolve_area(conn: sqlite3.Connection, text: str | None) -> str | None:
    """Map free text (any spelling or alias) to a canonical service-area name."""
    if not text:
        return None
    cleaned = f" {_clean(text)} "
    for row in conn.execute("SELECT area_name, aliases FROM service_areas"):
        names = [row["area_name"]] + [a for a in (row["aliases"] or "").split(",") if a.strip()]
        for name in names:
            if f" {_clean(name)} " in cleaned:
                return row["area_name"]
    return None


def known_areas(conn: sqlite3.Connection) -> list[str]:
    return [row[0] for row in conn.execute("SELECT area_name FROM service_areas ORDER BY area_name")]


def get_profile(conn: sqlite3.Connection, customer_id: str) -> dict | None:
    row = conn.execute(
        "SELECT customer_id, service_area, meter_id, account_type FROM customers WHERE customer_id = ?",
        (customer_id,),
    ).fetchone()
    return dict(row) if row else None


def month_label(ym: str) -> str:
    year, month = map(int, ym.split("-"))
    return date(year, month, 1).strftime("%B %Y")
