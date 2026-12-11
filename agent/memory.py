"""Long-term memory (Task 4c) and privacy rules (Task 4d).

Design
  * Semantic memory: table customer_memory, one row per canonical key
    (preferred_language, contact_channel, ...). Saving the same key again REPLACES
    the value, so a changed fact never coexists with the old one.
  * Episodic memory: table episodic_events, one row per important past event
    (an executed meter reading, a registered complaint).
  * Retrieval (LTM_STRATEGY):
      ranked - score = 0.5 * keyword overlap with the current message (incl. key
               synonyms) + 0.3 * importance + 0.2 * recency (30-day decay) + a small
               boost for keys that personalise every reply; top-k facts, top-3 events.
      all    - alternative: load every fact and the 5 latest events.
Privacy
  * save_fact refuses to store anything without consent (consent_given must be 1).
  * recall_all reads straight from the database, so "what do you remember about me"
    is always truthful.
  * every query is filtered by customer_id: customers never see each other's data.
  * forget deletes the fact AND scrubs its current and earlier values from episodic
    events, stored messages and conversation-state summaries.
  * memory values are never written to the log, only keys and counts.
"""
from __future__ import annotations

import json
import math
import re
from datetime import date, datetime

from agent.language import normalise
from agent.memory_keys import MEMORY_KEYS
from config import settings
from database.db import connect
from logging_utils import log_event

ALWAYS_BOOST = {"preferred_language": 0.3, "preferred_name": 0.3, "contact_channel": 0.1}
TOKEN_RE = re.compile(r"[a-z0-9]+")


def _tokens(text: str) -> set[str]:
    return {t for t in TOKEN_RE.findall(text.lower()) if len(t) > 2}


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


# ---------------------------------------------------------------- writes

def save_fact(customer_id: str, key: str, value: str, *, session_id: str, session_date: str,
              consent: bool, memory_type: str = "preference", importance: float = 0.6) -> dict:
    if not consent:
        raise PermissionError("Consent is required before saving a personal preference.")
    with connect() as conn:
        row = conn.execute("SELECT memory_value, superseded_values FROM customer_memory WHERE customer_id = ? AND memory_key = ?",
                           (customer_id, key)).fetchone()
        if row and row["memory_value"].lower() == value.lower():
            action, old = "unchanged", row["memory_value"]
        elif row:
            superseded = json.loads(row["superseded_values"] or "[]") + [row["memory_value"]]
            conn.execute(
                "UPDATE customer_memory SET memory_value = ?, superseded_values = ?, updated_at = ?, source_session = ?,"
                " consent_given = 1 WHERE customer_id = ? AND memory_key = ?",
                (value, json.dumps(superseded), session_date, session_id, customer_id, key),
            )
            action, old = "updated", row["memory_value"]
        else:
            conn.execute(
                "INSERT INTO customer_memory (customer_id, memory_key, memory_value, memory_type, importance, consent_given,"
                " source_session, created_at, updated_at) VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?)",
                (customer_id, key, value, memory_type, importance, session_id, _now(), session_date),
            )
            action, old = "created", None
    log_event("memory_write", key=key, action=action)
    return {"action": action, "old_value": old, "new_value": value}


def add_event(customer_id: str, session_id: str, event_date: str, event_type: str, summary: str,
              importance: float = 0.7) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO episodic_events (customer_id, session_id, event_date, event_type, summary, importance, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (customer_id, session_id, event_date, event_type, summary, importance, _now()),
        )
    log_event("memory_event", event_type=event_type)


# ---------------------------------------------------------------- reads

def get_facts(customer_id: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute("SELECT memory_key, memory_value, importance, updated_at FROM customer_memory"
                            " WHERE customer_id = ? ORDER BY memory_key", (customer_id,)).fetchall()
    return [dict(r) for r in rows]


def get_fact(customer_id: str, key: str) -> str | None:
    with connect() as conn:
        row = conn.execute("SELECT memory_value FROM customer_memory WHERE customer_id = ? AND memory_key = ?",
                           (customer_id, key)).fetchone()
    return row["memory_value"] if row else None


def get_events(customer_id: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute("SELECT event_date, event_type, summary, importance FROM episodic_events"
                            " WHERE customer_id = ? ORDER BY event_date, event_id", (customer_id,)).fetchall()
    return [dict(r) for r in rows]


def recall_all(customer_id: str) -> dict:
    return {"facts": get_facts(customer_id), "events": get_events(customer_id)}


def _recency(day_text: str, session_day: date) -> float:
    try:
        days = (session_day - date.fromisoformat(day_text[:10])).days
    except ValueError:
        return 0.5
    return math.exp(-max(days, 0) / 30)


def retrieve(customer_id: str, query: str, session_date: date, strategy: str | None = None,
             k: int | None = None) -> dict:
    strategy = strategy or settings.ltm_strategy
    k = k or settings.ltm_top_k
    facts, events = get_facts(customer_id), get_events(customer_id)
    if strategy == "all":
        selected_facts = [dict(f, score=None) for f in facts]
        selected_events = [dict(e, score=None) for e in events[-5:]]
    else:
        q = _tokens(normalise(query))
        scored_facts = []
        for fact in facts:
            words = _tokens(fact["memory_key"].replace("_", " ") + " " + fact["memory_value"] + " "
                            + " ".join(MEMORY_KEYS.get(fact["memory_key"], [])))
            overlap = min(1.0, 3 * len(q & words) / max(len(words), 1))
            score = (0.5 * overlap + 0.3 * fact["importance"] + 0.2 * _recency(fact["updated_at"], session_date)
                     + ALWAYS_BOOST.get(fact["memory_key"], 0))
            scored_facts.append(dict(fact, score=round(score, 3)))
        scored_events = []
        for event in events:
            overlap = min(1.0, 3 * len(q & _tokens(event["summary"])) / max(len(_tokens(event["summary"])), 1))
            score = 0.5 * overlap + 0.3 * event["importance"] + 0.2 * _recency(event["event_date"], session_date)
            scored_events.append(dict(event, score=round(score, 3)))
        selected_facts = sorted(scored_facts, key=lambda f: f["score"], reverse=True)[:k]
        selected_events = sorted(scored_events, key=lambda e: e["score"], reverse=True)[:3]
    log_event("memory_retrieve", strategy=strategy, facts_total=len(facts), facts_selected=len(selected_facts),
              events_total=len(events), events_selected=len(selected_events),
              keys=[f["memory_key"] for f in selected_facts])
    return {"facts": selected_facts, "events": selected_events}


def memory_lines(retrieved: dict) -> list[str]:
    """Prompt lines, least relevant first, so the token budget cuts those first."""
    facts = list(reversed(retrieved["facts"]))
    events = list(reversed(retrieved["events"]))
    lines = [f"Past event {e['event_date']}: {e['summary']}" for e in events]
    lines += [f"Customer preference - {f['memory_key'].replace('_', ' ')}: {f['memory_value']}" for f in facts]
    return lines


# ---------------------------------------------------------------- forget

def _scrub_text(text: str, values: list[str]) -> str:
    for value in values:
        text = re.sub(re.escape(value), "[forgotten]", text, flags=re.I)
    return text


def forget(customer_id: str, key: str) -> dict:
    """Delete a fact (or 'all') everywhere it is stored. Returns counts, never values."""
    report = {"key": key, "facts_deleted": 0, "events_deleted": 0, "messages_scrubbed": 0, "states_scrubbed": 0}
    with connect() as conn:
        if key == "all":
            rows = conn.execute("SELECT * FROM customer_memory WHERE customer_id = ?", (customer_id,)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM customer_memory WHERE customer_id = ? AND memory_key = ?",
                                (customer_id, key)).fetchall()
        values: list[str] = []
        for row in rows:
            values.append(row["memory_value"])
            values += json.loads(row["superseded_values"] or "[]")
        values = sorted({v for v in values if v and len(v) >= 2}, key=len, reverse=True)
        if key == "all":
            report["facts_deleted"] = conn.execute("DELETE FROM customer_memory WHERE customer_id = ?", (customer_id,)).rowcount
            report["events_deleted"] = conn.execute("DELETE FROM episodic_events WHERE customer_id = ?", (customer_id,)).rowcount
        else:
            report["facts_deleted"] = conn.execute("DELETE FROM customer_memory WHERE customer_id = ? AND memory_key = ?",
                                                   (customer_id, key)).rowcount
            for value in values:
                report["events_deleted"] += conn.execute(
                    "DELETE FROM episodic_events WHERE customer_id = ? AND lower(summary) LIKE ?",
                    (customer_id, f"%{value.lower()}%")).rowcount
        if values:
            for row in conn.execute("SELECT message_id, content FROM messages WHERE customer_id = ?", (customer_id,)).fetchall():
                new = _scrub_text(row["content"], values)
                if new != row["content"]:
                    conn.execute("UPDATE messages SET content = ? WHERE message_id = ?", (new, row["message_id"]))
                    report["messages_scrubbed"] += 1
            for row in conn.execute("SELECT session_id, state_json FROM conversation_state WHERE customer_id = ?",
                                    (customer_id,)).fetchall():
                new = _scrub_text(row["state_json"], values)
                if new != row["state_json"]:
                    conn.execute("UPDATE conversation_state SET state_json = ? WHERE session_id = ?", (new, row["session_id"]))
                    report["states_scrubbed"] += 1
    log_event("memory_forget", **report)
    return report


def find_everywhere(customer_id: str, text: str) -> dict:
    """Where does a value still appear? Used by tests and the evidence appendix."""
    like = f"%{text.lower()}%"
    with connect() as conn:
        return {
            "customer_memory": conn.execute("SELECT COUNT(*) FROM customer_memory WHERE customer_id = ? AND"
                                            " (lower(memory_value) LIKE ? OR lower(superseded_values) LIKE ?)",
                                            (customer_id, like, like)).fetchone()[0],
            "episodic_events": conn.execute("SELECT COUNT(*) FROM episodic_events WHERE customer_id = ? AND lower(summary) LIKE ?",
                                            (customer_id, like)).fetchone()[0],
            "messages": conn.execute("SELECT COUNT(*) FROM messages WHERE customer_id = ? AND lower(content) LIKE ?",
                                     (customer_id, like)).fetchone()[0],
            "conversation_state": conn.execute("SELECT COUNT(*) FROM conversation_state WHERE customer_id = ? AND"
                                               " lower(state_json) LIKE ?", (customer_id, like)).fetchone()[0],
        }


def scrub_session_messages(customer_id: str, session_id: str, values: list[str]) -> int:
    """Remove a declined preference from this session's transcript (consent was refused)."""
    count = 0
    values = [v for v in values if v and len(v) >= 2]
    with connect() as conn:
        for row in conn.execute("SELECT message_id, content FROM messages WHERE customer_id = ? AND session_id = ?",
                                (customer_id, session_id)).fetchall():
            new = _scrub_text(row["content"], values)
            if new != row["content"]:
                conn.execute("UPDATE messages SET content = ? WHERE message_id = ?", (new, row["message_id"]))
                count += 1
    log_event("memory_consent_declined_scrub", messages_scrubbed=count)
    return count
