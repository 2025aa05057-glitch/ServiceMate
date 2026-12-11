from datetime import date

from helpers import fresh_env, nlu, read_log, scripted_llm

from agent.nlu import understand
from agent.schemas import validate_nlu
from tools.schema import ValidationFailed

D = date(2026, 11, 15)


def test_validate_nlu_rejects_bad_output():
    for bad in ({}, {"intents": []}, {"intents": [{"intent": "book_flight"}]}, {"intents": [{"intent": "check_bill"}], "language": "fr"}):
        try:
            validate_nlu(bad)
            raise AssertionError(f"accepted {bad}")
        except ValidationFailed:
            pass
    ok = validate_nlu(nlu(("check_bill", {"billing_month": "null"})))
    assert ok.intents[0].slots["billing_month"] is None


def test_recovery_repairs_invalid_json():
    folder = fresh_env(nlu_method="few_shot")
    llm = scripted_llm({"nlu_few_shot": ["this is not json"], "nlu_repair": [nlu(("check_bill", {"billing_month": "2026-10"}))]})
    result, meta = understand("bill for October?", D, "Sector 21", [], [], llm)
    assert meta["repaired"] and not meta["fallback"] and result.intents[0].intent == "check_bill"
    assert any(e["event"] == "nlu_validation" and e["ok"] is False for e in read_log(folder))


def test_recovery_falls_back_to_rules():
    fresh_env(nlu_method="few_shot")
    llm = scripted_llm({"nlu_few_shot": [{"intents": [{"intent": "nonsense"}]}], "nlu_repair": ["still bad"]})
    result, meta = understand("Mera October ka bill kitna hai?", D, "Sector 21", [], [], llm)
    assert meta["fallback"] and result.intents[0].intent == "check_bill"
