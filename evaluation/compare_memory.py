"""Compare short-term memory strategies (Task 4b) and token-budget strategies (Task 4e).

Replays the customer turns of one long first session (a built-in 14-turn script, or the
first session of a test case) and, after every turn, measures how many tokens of history
each strategy puts in the prompt and which KEY FACTS from earlier turns are still visible.
No API key is needed (extractive summary); add --llm to use the LLM summariser.

  python -m evaluation.compare_memory
  python -m evaluation.compare_memory --windows 4 6 8 --budget 1200 --llm
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from config import settings  # noqa: E402

SCRIPT = [
    ("user", "Hi, my area is Sector 21 and I want to check a few things."),
    ("assistant", "Hello! How can I help?"),
    ("user", "What was my bill for October?"),
    ("assistant", "Your bill for October 2026 (ref B-CUST001-2026-10) is Rs 1,905.00, due on 2026-11-20."),
    ("user", "Is there an outage right now?"),
    ("assistant", "There is an unplanned outage in Sector 21 (Transformer fault). Expected restoration: 2026-11-15 18:00."),
    ("user", "My meter shows 5200, please submit it."),
    ("assistant", "Please confirm: I will submit meter reading 5200 dated 2026-11-15."),
    ("user", "yes"),
    ("assistant", "Done. Your meter reading 5200 has been recorded (ref MR-ABC12345)."),
    ("user", "How do I pay?"),
    ("assistant", "You can pay by UPI, online banking or at a service centre."),
    ("user", "Thanks. Also when are bills issued?"),
    ("assistant", "Bills are issued on the 1st of each month and due on the 20th."),
    ("user", "Ok great"),
    ("assistant", "Anything else?"),
    ("user", "What was the reading I submitted and its reference again?"),
]
KEY_FACTS = ["Sector 21", "1,905", "18:00", "5200", "MR-ABC12345"]


class _State:
    summary = ""
    summary_upto = 0


def run(strategy: str, window: int, llm=None) -> dict:
    from agent.short_term import build_history
    from agent.token_budget import estimate_tokens
    state, messages, per_turn = _State(), [], []
    for role, content in SCRIPT:
        if role == "user":
            ctx = build_history(state, messages, llm=llm, strategy=strategy, window=window)
            visible = " ".join(ctx["lines"]) + " " + ctx["summary"]
            per_turn.append(estimate_tokens(visible))
        messages.append({"role": role, "content": content})
    ctx = build_history(state, messages[:-1], llm=llm, strategy=strategy, window=window)
    visible = " ".join(ctx["lines"]) + " " + ctx["summary"]
    return {"strategy": strategy, "window": window, "avg_history_tokens": round(sum(per_turn) / len(per_turn), 1),
            "max_history_tokens": max(per_turn), "facts_kept_at_last_turn": [f for f in KEY_FACTS if f in visible],
            "facts_forgotten": [f for f in KEY_FACTS if f not in visible]}


def budget_comparison(limit: int) -> list[dict]:
    from agent.token_budget import PromptBudget, Section
    out = []
    for strategy in ("priority", "drop_oldest"):
        sections = [
            Section("system", ["S" * 1200], priority=10, required=True),
            Section("memory", ["Customer preference - contact channel: SMS", "Past event 2026-11-10: Submitted meter reading 5620"], priority=3),
            Section("history", [f"{r}: {c}" for r, c in SCRIPT[:-1]], priority=1),
            Section("tool_results", ['{"tool":"list_bills","data":{"month":"2026-10","amount_inr":1905}}' * 8], priority=8, required=True),
            Section("message", [SCRIPT[-1][1]], priority=10, required=True),
        ]
        texts, report = PromptBudget(total=limit, reserve=settings.reply_reserve, strategy=strategy).fit(sections, "compare")
        out.append({"strategy": strategy, "limit": report["limit"], "used": report["used"],
                     "by_section": report["by_section"], "items_cut": len(report["cut"]),
                     "memory_items_kept": len([x for x in sections[1].items if x]), "history_lines_kept": len(sections[2].items),
                     "tool_results_truncated": "[truncated]" in texts["tool_results"],
                     "over_budget": report["over_budget"]})
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--windows", type=int, nargs="+", default=[4, 6, 8])
    parser.add_argument("--budget", type=int, default=950, help="total context budget for the budget comparison")
    parser.add_argument("--llm", action="store_true", help="use the LLM summariser (needs an API key)")
    args = parser.parse_args()
    llm = None
    if args.llm:
        from llm.client import LLMClient
        settings.override(response_mode="llm")
        llm = LLMClient()
    rows = [run(s, w, llm) for w in args.windows for s in ("window", "summary_window")]
    result = {"short_term": rows, "token_budget": budget_comparison(args.budget)}
    print(json.dumps(result, indent=2))
    (ROOT / "results").mkdir(exist_ok=True)
    (ROOT / "results" / "memory_comparison.json").write_text(json.dumps(result, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
