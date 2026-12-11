"""End-to-end conversation tests in offline mode (rule-based NLU, template replies)."""
from helpers import fresh_env

from agent.conversation import ServiceMate
from agent.memory import find_everywhere
from database.db import connect


def count(sql):
    with connect() as conn:
        return conn.execute(sql).fetchone()[0]


def test_missing_detail_is_asked_and_merged():
    fresh_env()
    bot = ServiceMate("CUST001", "2026-11-15", resume=False)
    first = bot.handle("I want to check my bill.")
    assert first.route == "ask_missing" and first.missing_slots == ["billing_month"]
    second = bot.handle("October")
    assert "1,905" in second.reply and second.tools == ["get_bill"]


def test_hinglish_missing_detail():
    fresh_env()
    bot = ServiceMate("CUST001", "2026-11-15", resume=False)
    assert bot.handle("Mujhe apna bill dekhna hai").reply_language == "hinglish"
    assert "1,905" in bot.handle("pichle mahine ka").reply


def test_cancel_changes_nothing():
    fresh_env()
    bot = ServiceMate("CUST001", "2026-11-15", resume=False)
    bot.handle("Submit reading 5100")
    assert bot.handle("no").route == "cancel"
    assert count("SELECT COUNT(*) FROM meter_readings WHERE customer_id='CUST001'") == 4


def test_unclear_confirmation_is_asked_again():
    fresh_env()
    bot = ServiceMate("CUST001", "2026-11-15", resume=False)
    bot.handle("Submit reading 5100")
    assert bot.handle("no wait yes").route == "confirm_unclear"
    assert count("SELECT COUNT(*) FROM meter_readings WHERE customer_id='CUST001'") == 4


def test_pending_confirmation_survives_restart():
    fresh_env()
    ServiceMate("CUST005", "2026-11-15", resume=False).handle("Submit reading 1300")
    restarted = ServiceMate("CUST005", "2026-11-15", resume=True)
    assert "waiting for your confirmation" in restarted.opening_message()
    assert restarted.handle("yes").route == "confirm"
    assert count("SELECT COUNT(*) FROM meter_readings WHERE customer_id='CUST005'") == 5


def test_out_of_scope_refused_without_tools():
    fresh_env()
    result = ServiceMate("CUST001", "2026-11-15", resume=False).handle("Can you book me a flight to Mumbai?")
    assert result.route == "refuse" and result.tools == []


def test_declined_consent_saves_nothing_and_scrubs_transcript():
    fresh_env()
    bot = ServiceMate("CUST002", "2026-11-15", resume=False)
    bot.handle("Please remember that I prefer WhatsApp for alerts")
    bot.handle("no")
    assert all(v == 0 for v in find_everywhere("CUST002", "whatsapp").values())


def test_tool_failure_is_not_reported_as_success():
    fresh_env(tool_fault_rate=1.0)
    result = ServiceMate("CUST001", "2026-11-15", resume=False).handle("What was my bill for October?")
    assert "unavailable" in result.reply and "1,905" not in result.reply
