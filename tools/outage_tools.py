"""Outage tools: check outages by area (date-aware) and register an outage complaint.

Own improvement: check_outage results are cached per (area, session date) for
CACHE_TTL_SECONDS, because many customers in one area ask the same question during
an outage. Toggle with OUTAGE_CACHE=false to measure the effect.
"""
from __future__ import annotations

import time
import uuid
from datetime import date, timedelta

from config import settings
from database.db import connect
from tools.common import ToolContext, ToolError, get_profile, known_areas, resolve_area
from tools.registry import ToolSpec, register
from tools.schema import Arg, ArgSchema

_cache: dict[tuple[str, str], tuple[float, dict]] = {}


def clear_cache() -> None:
    _cache.clear()


def _area_or_error(conn, text: str | None, customer_id: str) -> str:
    wanted = text or get_profile(conn, customer_id)["service_area"]
    area = resolve_area(conn, wanted)
    if area is None:
        raise ToolError("unknown_area", f"'{wanted}' is not in our service region. Areas we serve: {', '.join(known_areas(conn))}.")
    return area


def _outage_dict(row) -> dict:
    return {"outage_id": row["outage_id"], "type": row["outage_type"], "start": row["start_time"],
            "estimated_restore": row["estimated_restore"], "reason": row["reason"]}


def _active_outages(conn, area: str, day: date) -> tuple[list[dict], list[dict]]:
    rows = conn.execute("SELECT * FROM outages WHERE service_area = ? ORDER BY start_time", (area,)).fetchall()
    today = day.isoformat()
    week = (day + timedelta(days=7)).isoformat()
    active = [_outage_dict(r) for r in rows if r["start_time"][:10] <= today <= (r["estimated_restore"] or r["start_time"])[:10]]
    upcoming = [_outage_dict(r) for r in rows if r["outage_type"] == "planned" and today < r["start_time"][:10] <= week]
    return active, upcoming


def check_outage(args: dict, ctx: ToolContext) -> dict:
    with connect() as conn:
        area = _area_or_error(conn, args.get("service_area"), ctx.customer_id)
        key = (area, ctx.session_date.isoformat())
        if settings.outage_cache and key in _cache and time.time() - _cache[key][0] < settings.cache_ttl_seconds:
            return {**_cache[key][1], "cached": True}
        active, upcoming = _active_outages(conn, area, ctx.session_date)
    data = {"service_area": area, "date": ctx.session_date.isoformat(), "active_outages": active,
            "upcoming_planned_outages": upcoming, "cached": False}
    _cache[key] = (time.time(), data)
    return data


def precheck_report(args: dict, ctx: ToolContext) -> dict:
    with connect() as conn:
        area = _area_or_error(conn, args.get("service_area"), ctx.customer_id)
        existing = conn.execute(
            "SELECT complaint_id FROM complaints WHERE customer_id = ? AND service_area = ? AND created_on = ?",
            (ctx.customer_id, area, ctx.session_date.isoformat()),
        ).fetchone()
    if existing:
        raise ToolError("duplicate_complaint",
                        f"You already registered an outage complaint for {area} today (ref {existing['complaint_id']}). "
                        "No duplicate was created.")
    return {"service_area": area, "description": args.get("description") or "No power supply at the premises"}


def report_outage(args: dict, ctx: ToolContext, idempotency_key: str | None = None) -> dict:
    with connect() as conn:
        if idempotency_key:
            row = conn.execute("SELECT * FROM complaints WHERE idempotency_key = ?", (idempotency_key,)).fetchone()
            if row:
                return {"complaint_id": row["complaint_id"], "service_area": row["service_area"],
                        "created_on": row["created_on"], "status": row["status"], "duplicate": True}
        active, _ = _active_outages(conn, args["service_area"], ctx.session_date)
        linked = active[0]["outage_id"] if active else None
        complaint_id = "CMP-" + uuid.uuid4().hex[:8].upper()
        conn.execute(
            "INSERT INTO complaints (complaint_id, customer_id, service_area, description, created_on, status,"
            " linked_outage, idempotency_key) VALUES (?, ?, ?, ?, ?, 'open', ?, ?)",
            (complaint_id, ctx.customer_id, args["service_area"], args["description"],
             ctx.session_date.isoformat(), linked, idempotency_key),
        )
    clear_cache()
    return {"complaint_id": complaint_id, "service_area": args["service_area"], "created_on": ctx.session_date.isoformat(),
            "status": "open", "linked_known_outage": linked}


register(ToolSpec(
    name="check_outage",
    description="Check active and upcoming planned power outages in an area on the session date.",
    schema=ArgSchema(Arg("service_area", description="area name; defaults to the customer's registered area", max_length=60)),
    func=check_outage,
))

register(ToolSpec(
    name="report_outage",
    description="Register a no-power complaint for the customer's premises.",
    schema=ArgSchema(
        Arg("service_area", description="area name; defaults to the customer's registered area", max_length=60),
        Arg("description", description="short description of the problem", max_length=300),
    ),
    func=report_outage,
    mutating=True,
    precheck=precheck_report,
    describe_action=lambda a: f"register a no-power complaint for {a['service_area']}",
))
