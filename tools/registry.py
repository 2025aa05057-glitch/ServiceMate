"""Tool registry, input validation, confirmation gate and idempotent execution.

Safety design (Task 3a):
* customer_id is injected from the session; if the model passes a different one the
  call is rejected (records must belong to the current customer).
* arguments are validated in code before any database access.
* a data-changing tool never writes directly: ``execute_tool`` runs the business-rule
  pre-check and stores a *pending action*. Only ``execute_pending`` (called after the
  customer says yes) performs the write.
* every pending action has an idempotency key (hash of customer + tool + args). A
  repeated request or a repeated "yes" returns the earlier result instead of writing
  twice, and the target tables also have a UNIQUE idempotency_key column.
"""
from __future__ import annotations

import hashlib
import json
import random
import sqlite3
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from config import settings
from database.db import connect
from logging_utils import log_event
from tools.common import ToolContext, ToolError
from tools.schema import ArgSchema, ValidationFailed


@dataclass
class ToolSpec:
    name: str
    description: str
    schema: ArgSchema
    func: Callable[..., dict]
    mutating: bool = False
    precheck: Callable[[dict, ToolContext], dict] | None = None
    describe_action: Callable[[dict], str] | None = None


TOOLS: dict[str, ToolSpec] = {}
_fault_rng = random.Random(settings.fault_seed)


def register(spec: ToolSpec) -> ToolSpec:
    TOOLS[spec.name] = spec
    return spec


def reset_fault_rng(seed: int | None = None) -> None:
    global _fault_rng
    _fault_rng = random.Random(settings.fault_seed if seed is None else seed)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _ok(tool: str, data: dict, **extra) -> dict:
    return {"ok": True, "tool": tool, "status": "ok", "data": data, **extra}


def _fail(tool: str, code: str, message: str, retryable: bool = False) -> dict:
    return {"ok": False, "tool": tool, "status": "error", "error": code, "message": message, "retryable": retryable}


def tool_catalog_text() -> str:
    """Tool descriptions inserted into the ReAct and planner prompts."""
    lines = []
    for spec in TOOLS.values():
        flag = " [CHANGES DATA: the system asks the customer to confirm]" if spec.mutating else ""
        lines.append(f"- {spec.name}{flag}: {spec.description}\n    args: {spec.schema.describe()}")
    return "\n".join(lines)


def _maybe_inject_fault() -> None:
    """Simulated back-end failure used to test failure handling (TOOL_FAULT_RATE)."""
    if settings.tool_fault_rate > 0 and _fault_rng.random() < settings.tool_fault_rate:
        raise ToolError(
            "backend_unavailable",
            "The service system is temporarily unavailable. Please try again in a little while.",
            retryable=True,
        )


def execute_tool(name: str, raw_args: dict | None, ctx: ToolContext) -> dict:
    started = time.perf_counter()
    result = _execute(name, raw_args, ctx)
    spec = TOOLS.get(name)
    result["mutating"] = bool(spec and spec.mutating)
    log_event(
        "tool_call",
        tool=name,
        args=raw_args or {},
        ok=result["ok"],
        status=result.get("status"),
        error=result.get("error"),
        latency_ms=round((time.perf_counter() - started) * 1000, 2),
    )
    return result


def _execute(name: str, raw_args: dict | None, ctx: ToolContext) -> dict:
    spec = TOOLS.get(name)
    if spec is None:
        return _fail(name, "unknown_tool", f"There is no tool called '{name}'. Available tools: {', '.join(TOOLS)}.")
    args = dict(raw_args or {})
    claimed = args.pop("customer_id", None)
    if claimed and str(claimed).strip().upper() != ctx.customer_id.upper():
        return _fail(name, "not_owner", "You can only access records that belong to your own account.")
    try:
        parsed = spec.schema.validate(args)
    except ValidationFailed as exc:
        return _fail(name, "invalid_args", f"Invalid input: {exc}")
    try:
        _maybe_inject_fault()
        if spec.mutating:
            if spec.precheck:
                parsed = spec.precheck(parsed, ctx)
            return create_pending(spec, parsed, ctx)
        return _ok(name, spec.func(parsed, ctx))
    except ToolError as exc:
        return _fail(name, exc.code, exc.message, exc.retryable)
    except sqlite3.Error:
        return _fail(name, "database_error", "The database could not be reached. Please try again.", True)


# --------------------------------------------------------------------------- pending actions

def idempotency_key(customer_id: str, tool: str, args: dict) -> str:
    payload = json.dumps({"c": customer_id, "t": tool, "a": args}, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode()).hexdigest()[:32]


def create_pending(spec: ToolSpec, args: dict, ctx: ToolContext) -> dict:
    key = idempotency_key(ctx.customer_id, spec.name, args)
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM pending_actions WHERE customer_id = ? AND idempotency_key = ? ORDER BY created_at DESC LIMIT 1",
            (ctx.customer_id, key),
        ).fetchone()
        if row and row["status"] == "executed":
            return {
                "ok": True, "tool": spec.name, "status": "already_done",
                "data": json.loads(row["result_json"] or "{}"),
                "message": "This exact request was already completed earlier, so nothing new was changed.",
            }
        if row and row["status"] == "awaiting_confirmation":
            action_id = row["action_id"]
        else:
            action_id = "PA-" + uuid.uuid4().hex[:10].upper()
            conn.execute(
                "INSERT INTO pending_actions (action_id, customer_id, session_id, tool_name, args_json,"
                " idempotency_key, status, created_at) VALUES (?, ?, ?, ?, ?, ?, 'awaiting_confirmation', ?)",
                (action_id, ctx.customer_id, ctx.session_id, spec.name, json.dumps(args, default=str), key, _now()),
            )
    description = spec.describe_action(args) if spec.describe_action else f"run {spec.name} with {args}"
    return {
        "ok": True, "tool": spec.name, "status": "confirmation_required",
        "pending_action_id": action_id, "args": args, "action_description": description,
    }


def get_pending(action_id: str) -> dict | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM pending_actions WHERE action_id = ?", (action_id,)).fetchone()
    return dict(row) if row else None


def execute_pending(action_id: str, ctx: ToolContext) -> dict:
    """Run a confirmed action exactly once."""
    started = time.perf_counter()
    row = get_pending(action_id)
    if row is None:
        result = _fail("pending_action", "not_found", "There is no pending action to confirm.")
    elif row["customer_id"] != ctx.customer_id:
        result = _fail(row["tool_name"], "not_owner", "That action does not belong to your account.")
    elif row["status"] == "executed":
        result = {
            "ok": True, "tool": row["tool_name"], "status": "already_done",
            "data": json.loads(row["result_json"] or "{}"),
            "message": "This was already completed earlier; nothing was changed again.",
        }
    elif row["status"] in ("cancelled", "failed"):
        result = _fail(row["tool_name"], row["status"], f"That request was {row['status']} and was not carried out.")
    else:
        spec = TOOLS[row["tool_name"]]
        try:
            args = spec.schema.validate(json.loads(row["args_json"]))
            _maybe_inject_fault()
            if spec.precheck:  # business rules are checked again at execution time
                args = spec.precheck(args, ctx)
            data = spec.func(args, ctx, idempotency_key=row["idempotency_key"])
            with connect() as conn:
                conn.execute(
                    "UPDATE pending_actions SET status = 'executed', resolved_at = ?, result_json = ? WHERE action_id = ?",
                    (_now(), json.dumps(data, default=str), action_id),
                )
            result = {"ok": True, "tool": spec.name, "status": "executed", "data": data}
        except ToolError as exc:
            if not exc.retryable:
                with connect() as conn:
                    conn.execute(
                        "UPDATE pending_actions SET status = 'failed', resolved_at = ? WHERE action_id = ?",
                        (_now(), action_id),
                    )
            result = _fail(spec.name, exc.code, exc.message, exc.retryable)
        except sqlite3.Error:
            result = _fail(spec.name, "database_error", "The database could not be reached. Please try again.", True)
    result["mutating"] = True
    result["pending_action_id"] = action_id
    log_event(
        "tool_execute_confirmed", tool=result.get("tool"), ok=result["ok"], status=result.get("status"),
        error=result.get("error"), latency_ms=round((time.perf_counter() - started) * 1000, 2),
    )
    return result


def cancel_pending(action_id: str, ctx: ToolContext) -> bool:
    with connect() as conn:
        cursor = conn.execute(
            "UPDATE pending_actions SET status = 'cancelled', resolved_at = ?"
            " WHERE action_id = ? AND customer_id = ? AND status = 'awaiting_confirmation'",
            (_now(), action_id, ctx.customer_id),
        )
    log_event("pending_cancelled", action_id=action_id, cancelled=cursor.rowcount > 0)
    return cursor.rowcount > 0
