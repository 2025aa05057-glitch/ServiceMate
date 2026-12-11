from datetime import date

from helpers import fresh_env

from agent.memory import add_event, find_everywhere, forget, get_fact, retrieve, save_fact
from agent.state import add_message, open_session


def test_consent_required():
    fresh_env()
    try:
        save_fact("CUST001", "contact_channel", "SMS", session_id="S", session_date="2026-11-10", consent=False)
        raise AssertionError("saved without consent")
    except PermissionError:
        pass
    assert get_fact("CUST001", "contact_channel") is None


def test_update_replaces_and_forget_removes_everywhere():
    fresh_env()
    state = open_session("CUST003", "2026-11-10")
    add_message(state, "user", "Please remember I prefer SMS")
    save_fact("CUST003", "contact_channel", "SMS", session_id=state.session_id, session_date="2026-11-10", consent=True)
    result = save_fact("CUST003", "contact_channel", "Email", session_id=state.session_id, session_date="2026-11-17", consent=True)
    assert result["action"] == "updated" and get_fact("CUST003", "contact_channel") == "Email"
    add_event("CUST003", state.session_id, "2026-11-17", "note", "Customer switched alerts to Email")
    report = forget("CUST003", "contact_channel")
    assert report["facts_deleted"] == 1 and report["events_deleted"] == 1
    for value in ("email", "sms"):
        assert all(v == 0 for v in find_everywhere("CUST003", value).values()), value


def test_customers_are_separated():
    fresh_env()
    save_fact("CUST001", "preferred_language", "Hinglish", session_id="S", session_date="2026-11-10", consent=True)
    assert get_fact("CUST002", "preferred_language") is None
    assert retrieve("CUST002", "language", date(2026, 11, 15))["facts"] == []


def test_ranked_retrieval_prefers_relevant_facts():
    fresh_env()
    for key, value in [("contact_channel", "SMS"), ("bill_reminder", "Yes"), ("preferred_name", "Ro")]:
        save_fact("CUST003", key, value, session_id="S", session_date="2026-11-10", consent=True)
    top = retrieve("CUST003", "please set a reminder for my bill", date(2026, 11, 15), strategy="ranked", k=1)
    assert top["facts"][0]["memory_key"] == "bill_reminder"
    assert len(retrieve("CUST003", "x", date(2026, 11, 15), strategy="all")["facts"]) == 3
