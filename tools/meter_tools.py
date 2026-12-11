"""Meter-reading tools.

Business rules for an online submission (checked in code, before confirmation and
again at execution time):
  1. reading date cannot be in the future or more than 31 days old;
  2. only one reading per calendar month (same value again = duplicate, refused);
  3. reading cannot be lower than the last reading;
  4. reading cannot jump more than MAX_JUMP units above the last reading.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime

from database.db import connect
from tools.common import ToolContext, ToolError, get_profile, month_label
from tools.registry import ToolSpec, register
from tools.schema import Arg, ArgSchema

MAX_JUMP = 2000  # units


def _last_reading(conn, customer_id: str):
    return conn.execute(
        "SELECT * FROM meter_readings WHERE customer_id = ? ORDER BY reading_date DESC, submitted_at DESC LIMIT 1",
        (customer_id,),
    ).fetchone()


def get_last_meter_reading(args: dict, ctx: ToolContext) -> dict:
    with connect() as conn:
        row = _last_reading(conn, ctx.customer_id)
    if row is None:
        raise ToolError("not_found", "No meter readings are on record for your account.")
    return {
        "reading_id": row["reading_id"], "meter_id": row["meter_id"],
        "reading_value": row["reading_value"], "reading_date": row["reading_date"],
    }


def precheck_submit(args: dict, ctx: ToolContext) -> dict:
    value = args["reading_value"]
    reading_date = args.get("reading_date") or ctx.session_date.isoformat()
    try:
        when = date.fromisoformat(reading_date)
    except ValueError:
        raise ToolError("invalid_date", f"'{reading_date}' is not a valid date (use YYYY-MM-DD).")
    if when > ctx.session_date:
        raise ToolError("future_date", f"The reading date {reading_date} is in the future.")
    if (ctx.session_date - when).days > 31:
        raise ToolError("stale_date", "Readings older than 31 days cannot be submitted online.")
    with connect() as conn:
        if get_profile(conn, ctx.customer_id) is None:
            raise ToolError("not_found", "Customer account not found.")
        same_month = conn.execute(
            "SELECT * FROM meter_readings WHERE customer_id = ? AND substr(reading_date, 1, 7) = ?"
            " ORDER BY reading_date DESC LIMIT 1",
            (ctx.customer_id, reading_date[:7]),
        ).fetchone()
        if same_month:
            if abs(same_month["reading_value"] - value) < 1e-9:
                raise ToolError(
                    "duplicate_submission",
                    f"This reading ({value:g}) was already submitted on {same_month['reading_date']} "
                    f"(ref {same_month['reading_id']}). Nothing new was recorded.",
                )
            raise ToolError(
                "already_submitted_this_month",
                f"A reading for {month_label(reading_date[:7])} was already submitted on {same_month['reading_date']} "
                f"({same_month['reading_value']:g}). Only one reading per month can be submitted online.",
            )
        last = _last_reading(conn, ctx.customer_id)
    if last is not None:
        if value < last["reading_value"]:
            raise ToolError(
                "reading_lower_than_last",
                f"The reading {value:g} is lower than your last reading of {last['reading_value']:g} "
                f"(on {last['reading_date']}). Please check the meter and try again.",
            )
        if value - last["reading_value"] > MAX_JUMP:
            raise ToolError(
                "reading_jump_too_large",
                f"The reading {value:g} is unusually high: {value - last['reading_value']:g} units more than your "
                f"last reading of {last['reading_value']:g}. Please verify it, or ask for a manual meter check.",
            )
    return {"reading_value": value, "reading_date": reading_date}


def submit_meter_reading(args: dict, ctx: ToolContext, idempotency_key: str | None = None) -> dict:
    with connect() as conn:
        if idempotency_key:
            existing = conn.execute(
                "SELECT * FROM meter_readings WHERE idempotency_key = ?", (idempotency_key,)
            ).fetchone()
            if existing:
                return {"reading_id": existing["reading_id"], "meter_id": existing["meter_id"],
                        "reading_value": existing["reading_value"], "reading_date": existing["reading_date"],
                        "duplicate": True}
        profile = get_profile(conn, ctx.customer_id)
        reading_id = "MR-" + uuid.uuid4().hex[:8].upper()
        conn.execute(
            "INSERT INTO meter_readings (reading_id, customer_id, meter_id, reading_value, reading_date,"
            " submitted_at, source, idempotency_key) VALUES (?, ?, ?, ?, ?, ?, 'customer', ?)",
            (reading_id, ctx.customer_id, profile["meter_id"], args["reading_value"], args["reading_date"],
             datetime.now().isoformat(timespec="seconds"), idempotency_key),
        )
    return {"reading_id": reading_id, "meter_id": profile["meter_id"],
            "reading_value": args["reading_value"], "reading_date": args["reading_date"]}


register(ToolSpec(
    name="get_last_meter_reading",
    description="Get the customer's most recent meter reading.",
    schema=ArgSchema(),
    func=get_last_meter_reading,
))

register(ToolSpec(
    name="submit_meter_reading",
    description="Submit a new meter reading for the customer's meter.",
    schema=ArgSchema(
        Arg("reading_value", type="number", required=True, minimum=0, maximum=1_000_000,
            description="the number shown on the meter, in kWh"),
        Arg("reading_date", description="YYYY-MM-DD; defaults to today's session date", pattern=r"\d{4}-\d{2}-\d{2}"),
    ),
    func=submit_meter_reading,
    mutating=True,
    precheck=precheck_submit,
    describe_action=lambda a: f"submit meter reading {a['reading_value']:g} dated {a['reading_date']}",
))
