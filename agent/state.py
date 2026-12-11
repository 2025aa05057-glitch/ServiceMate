"""Conversation state kept OUTSIDE the LLM (Task 4a).

The state is a small JSON document stored in SQLite after every turn and after
every ReAct step, so a restarted program can continue exactly where it stopped:
a pending confirmation, an interrupted multi-step task, or a half-filled request.
"""
from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime

from database.db import connect


@dataclass
class ConversationState:
    session_id: str
    customer_id: str
    session_date: str
    language: str = "en"
    turn: int = 0
    pending_action_id: str | None = None          # waiting for yes/no
    pending_action_description: str | None = None
    pending_intents: list = field(default_factory=list)   # requests waiting for missing details
    pending_memory: dict | None = None            # preference waiting for consent
    active_task: dict | None = None               # ReAct task: goal, steps, status
    summary: str = ""                             # short-term memory summary
    summary_upto: int = 0                         # messages already folded into the summary
    last_intents: list = field(default_factory=list)

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, default=str)

    @classmethod
    def from_json(cls, text: str) -> "ConversationState":
        data = json.loads(text)
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in data.items() if k in known})


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def save_state(state: ConversationState) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO conversation_state (session_id, customer_id, state_json, updated_at) VALUES (?, ?, ?, ?)"
            " ON CONFLICT(session_id) DO UPDATE SET state_json = excluded.state_json, updated_at = excluded.updated_at",
            (state.session_id, state.customer_id, state.to_json(), _now()),
        )


def load_state(session_id: str) -> ConversationState | None:
    with connect() as conn:
        row = conn.execute("SELECT state_json FROM conversation_state WHERE session_id = ?", (session_id,)).fetchone()
    return ConversationState.from_json(row["state_json"]) if row else None


def open_session(customer_id: str, session_date: str, resume: bool = True) -> ConversationState:
    """Resume the latest unfinished session of this customer on this date, or start a new one."""
    if resume:
        with connect() as conn:
            row = conn.execute(
                "SELECT session_id FROM sessions WHERE customer_id = ? AND session_date = ? AND ended_at IS NULL"
                " ORDER BY started_at DESC, rowid DESC LIMIT 1",
                (customer_id, session_date),
            ).fetchone()
        if row:
            state = load_state(row["session_id"])
            if state:
                return state
    session_id = f"S-{session_date}-{uuid.uuid4().hex[:6]}"
    with connect() as conn:
        conn.execute("INSERT INTO sessions (session_id, customer_id, session_date, started_at) VALUES (?, ?, ?, ?)",
                     (session_id, customer_id, session_date, _now()))
    state = ConversationState(session_id=session_id, customer_id=customer_id, session_date=session_date)
    save_state(state)
    return state


def end_session(state: ConversationState) -> None:
    with connect() as conn:
        conn.execute("UPDATE sessions SET ended_at = ? WHERE session_id = ?", (_now(), state.session_id))


def add_message(state: ConversationState, role: str, content: str) -> None:
    with connect() as conn:
        conn.execute("INSERT INTO messages (session_id, customer_id, role, content, created_at) VALUES (?, ?, ?, ?, ?)",
                     (state.session_id, state.customer_id, role, content, _now()))


def get_messages(session_id: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute("SELECT role, content FROM messages WHERE session_id = ? ORDER BY message_id",
                            (session_id,)).fetchall()
    return [{"role": r["role"], "content": r["content"]} for r in rows]
