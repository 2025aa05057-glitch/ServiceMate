from helpers import fresh_env

from agent.token_budget import PromptBudget, Section, estimate_tokens


def sections():
    return [
        Section("system", ["S" * 400], priority=10, required=True),
        Section("memory", ["fact one " * 10, "fact two " * 10], priority=3),
        Section("history", [f"Customer: message number {i} " * 6 for i in range(10)], priority=1),
        Section("message", ["What is my bill?"], priority=10, required=True),
    ]


def test_priority_strategy_cuts_history_first_and_keeps_required():
    fresh_env()
    texts, report = PromptBudget(total=500, reserve=100, strategy="priority").fit(sections())
    assert report["used"] <= 400
    assert texts["system"] and texts["message"] == "What is my bill?"
    assert report["cut"][0]["section"] == "history"
    assert texts["memory"]  # memory survives while history can be cut


def test_drop_oldest_baseline_also_fits():
    fresh_env()
    _, report = PromptBudget(total=500, reserve=100, strategy="drop_oldest").fit(sections())
    assert report["used"] <= 400


def test_estimate_tokens():
    assert estimate_tokens("abcd" * 10) == 10
    assert estimate_tokens("") == 0
