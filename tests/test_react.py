"""ReAct loop tests driven by a scripted mock LLM (no network)."""
from helpers import fresh_env, nlu, read_log, scripted_llm

from agent.conversation import ServiceMate
from database.db import connect


def q(sql):
    with connect() as conn:
        return conn.execute(sql).fetchone()[0]


def act(tool, **args):
    return {"thought": f"call {tool}", "action": {"tool": tool, "args": args}}


def final(text):
    return {"thought": "done", "final_answer": text}


def test_multi_step_confirm_resume_and_guard():
    fresh_env(nlu_method="few_shot", response_mode="llm")
    llm = scripted_llm({
        "nlu_few_shot": [nlu(("report_outage", {"description": "No power at home"}))],
        "react_step": [act("check_outage"), act("report_outage", description="No power at home"),
                       final("Your complaint is registered (ref CMP-FAKE1234).")],
    })
    bot = ServiceMate("CUST006", "2026-11-15", llm=llm, resume=False)
    first = bot.handle("There's no power at my house, please register a complaint.")
    assert first.route == "react" and first.stop_reason == "confirmation_required"
    assert "Riverside" in first.reply and "yes" in first.reply.lower()
    assert q("SELECT COUNT(*) FROM complaints") == 0          # nothing written before confirmation
    second = bot.handle("yes")
    real_id = q("SELECT complaint_id FROM complaints WHERE customer_id='CUST006'")
    assert real_id in second.reply and "CMP-FAKE1234" not in second.reply   # invented reference removed
    assert second.guard_triggered


def test_failed_call_is_not_repeated():
    folder = fresh_env(nlu_method="few_shot", response_mode="llm", orchestration="react_only")
    llm = scripted_llm({
        "nlu_few_shot": [nlu(("check_bill", {"billing_month": "2026-10"}))],
        "react_step": [act("get_bill", billing_month="2026-13"), act("get_bill", billing_month="2026-13"),
                       act("get_bill", billing_month="2026-10"), final("Your October bill is Rs 1,905.00.")],
    })
    result = ServiceMate("CUST001", "2026-11-15", llm=llm, resume=False).handle("What is my October bill?")
    log = read_log(folder)
    assert sum(1 for e in log if e["event"] == "tool_call" and e["tool"] == "get_bill") == 2
    assert any(e["event"] == "react_blocked_repeat" for e in log)
    assert result.stop_reason == "final_answer" and "1,905" in result.reply


def test_stops_at_max_steps():
    fresh_env(nlu_method="few_shot", response_mode="llm", orchestration="react_only", max_react_steps=3)
    llm = scripted_llm({"nlu_few_shot": [nlu(("account_info", {}))],
                        "react_step": [act("get_customer_profile")] * 3})
    result = ServiceMate("CUST001", "2026-11-15", llm=llm, resume=False).handle("What is my meter id?")
    assert result.stop_reason == "max_steps" and "couldn't finish" in result.reply


def test_stops_after_consecutive_errors():
    fresh_env(nlu_method="few_shot", response_mode="llm", orchestration="react_only")
    llm = scripted_llm({"nlu_few_shot": [nlu(("account_info", {}))],
                        "react_step": [act("tool_a"), act("tool_b"), act("tool_c")]})
    result = ServiceMate("CUST001", "2026-11-15", llm=llm, resume=False).handle("What is my meter id?")
    assert result.stop_reason == "too_many_errors"


def test_interrupted_task_resumes_after_restart():
    fresh_env(nlu_method="few_shot", response_mode="llm")
    crashing = scripted_llm({
        "nlu_few_shot": [nlu(("last_meter_reading", {}), ("submit_meter_reading", {"reading_value": 1400}))],
        "react_step": [act("get_last_meter_reading"), KeyboardInterrupt()],   # program "dies" mid-task
    })
    bot = ServiceMate("CUST005", "2026-11-15", llm=crashing, resume=False)
    try:
        bot.handle("Check my last reading and submit 1400 as my new reading")
        raise AssertionError("expected the simulated crash")
    except KeyboardInterrupt:
        pass
    llm = scripted_llm({"react_step": [act("submit_meter_reading", reading_value=1400), final("Recorded.")],
                        "respond": []})
    restarted = ServiceMate("CUST005", "2026-11-15", llm=llm, resume=True)   # fresh program start
    assert "interrupted" in restarted.opening_message()
    paused = restarted.handle("continue")
    assert paused.route == "react_resume" and paused.stop_reason == "confirmation_required"
    done = restarted.handle("yes")
    assert q("SELECT COUNT(*) FROM meter_readings WHERE customer_id='CUST005' AND reading_value=1400") == 1
    assert "MR-" in done.reply


def test_guard_blocks_false_success_after_tool_failure():
    fresh_env(nlu_method="few_shot", response_mode="llm", tool_fault_rate=1.0)
    llm = scripted_llm({"nlu_few_shot": [nlu(("submit_meter_reading", {"reading_value": 5100}))],
                        "respond": ["Your reading has been submitted successfully!"]})
    result = ServiceMate("CUST001", "2026-11-15", llm=llm, resume=False).handle("Submit meter reading 5100")
    assert result.guard_triggered and "unavailable" in result.reply and "successfully" not in result.reply
