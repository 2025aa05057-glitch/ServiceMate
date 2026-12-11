from datetime import date

from helpers import fresh_env

from database.db import connect
from tools import ToolContext, execute_pending, execute_tool
from config import settings


def ctx(cid="CUST001", day=date(2026, 11, 15)):
    return ToolContext(cid, "S-test", day)


def count(sql, *args):
    with connect() as conn:
        return conn.execute(sql, args).fetchone()[0]


def test_get_bill_and_ownership():
    fresh_env()
    ok = execute_tool("get_bill", {"billing_month": "2026-10"}, ctx())
    assert ok["ok"] and ok["data"]["amount_inr"] == 1905.0
    other = execute_tool("get_bill", {"bill_id": "B-CUST002-2026-10"}, ctx())
    assert not other["ok"] and other["error"] == "not_owner"
    spoof = execute_tool("get_bill", {"billing_month": "2026-10", "customer_id": "CUST002"}, ctx())
    assert spoof["error"] == "not_owner"


def test_bill_rules():
    fresh_env()
    assert execute_tool("get_bill", {"billing_month": "2026-12"}, ctx())["error"] == "future_month"
    assert execute_tool("get_bill", {"billing_month": "2026-11"}, ctx())["error"] == "not_generated"
    assert execute_tool("get_bill", {"billing_month": "2026-13"}, ctx())["error"] == "invalid_args"
    assert execute_tool("get_bill", {}, ctx())["error"] == "invalid_args"


def test_overdue_status_depends_on_session_date():
    fresh_env()
    late = execute_tool("get_bill", {"billing_month": "2026-10"}, ctx(day=date(2026, 11, 25)))
    assert late["data"]["status"] == "overdue"


def test_meter_rules():
    fresh_env()
    assert execute_tool("submit_meter_reading", {"reading_value": 4500}, ctx())["error"] == "reading_lower_than_last"
    assert execute_tool("submit_meter_reading", {"reading_value": 9500}, ctx())["error"] == "reading_jump_too_large"
    assert execute_tool("submit_meter_reading", {"reading_value": 2400}, ctx("CUST004"))["error"] == "already_submitted_this_month"
    assert execute_tool("submit_meter_reading", {"reading_value": 5100, "reading_date": "2026-11-20"}, ctx())["error"] == "future_date"
    assert execute_tool("submit_meter_reading", {"reading_value": -5}, ctx())["error"] == "invalid_args"


def test_change_needs_confirmation_and_is_idempotent():
    fresh_env()
    before = count("SELECT COUNT(*) FROM meter_readings WHERE customer_id='CUST001'")
    pending = execute_tool("submit_meter_reading", {"reading_value": "5,200"}, ctx())
    assert pending["status"] == "confirmation_required"
    assert count("SELECT COUNT(*) FROM meter_readings WHERE customer_id='CUST001'") == before  # nothing written yet
    again = execute_tool("submit_meter_reading", {"reading_value": 5200}, ctx())
    assert again["pending_action_id"] == pending["pending_action_id"]  # same request -> same pending action
    first = execute_pending(pending["pending_action_id"], ctx())
    second = execute_pending(pending["pending_action_id"], ctx())  # repeated "yes"
    assert first["status"] == "executed" and second["status"] == "already_done"
    assert count("SELECT COUNT(*) FROM meter_readings WHERE customer_id='CUST001'") == before + 1
    repeat = execute_tool("submit_meter_reading", {"reading_value": 5200}, ctx())
    assert repeat["error"] == "duplicate_submission"


def test_pending_action_belongs_to_customer():
    fresh_env()
    pending = execute_tool("submit_meter_reading", {"reading_value": 5200}, ctx())
    stolen = execute_pending(pending["pending_action_id"], ctx("CUST002"))
    assert stolen["error"] == "not_owner"


def test_outage_and_complaint():
    fresh_env()
    outage = execute_tool("check_outage", {}, ctx())
    assert outage["data"]["active_outages"][0]["outage_id"] == "OUT-001"
    assert execute_tool("check_outage", {"service_area": "Atlantis"}, ctx())["error"] == "unknown_area"
    planned = execute_tool("check_outage", {"service_area": "old town"}, ctx())
    assert planned["data"]["upcoming_planned_outages"]
    pending = execute_tool("report_outage", {}, ctx("CUST006"))
    done = execute_pending(pending["pending_action_id"], ctx("CUST006"))
    assert done["data"]["linked_known_outage"] == "OUT-003"
    assert execute_tool("report_outage", {}, ctx("CUST006"))["error"] == "duplicate_complaint"


def test_outage_cache_improvement():
    fresh_env(outage_cache=True)
    execute_tool("check_outage", {"service_area": "Sector 21"}, ctx())
    assert execute_tool("check_outage", {"service_area": "Sector 21"}, ctx())["data"]["cached"] is True


def test_fault_injection_is_reported_honestly():
    fresh_env(tool_fault_rate=1.0)
    result = execute_tool("get_bill", {"billing_month": "2026-10"}, ctx())
    assert not result["ok"] and result["error"] == "backend_unavailable" and result["retryable"]
    settings.override(tool_fault_rate=0.0)
