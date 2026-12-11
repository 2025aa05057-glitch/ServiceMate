"""Turn the execution log into report numbers (Tasks 1d, 5a-5c, 6).

Every figure is recomputed from logs/execution_log.jsonl, so the report can be traced
back to the unedited log.

Examples
  python -m evaluation.analyze_log --run-id run-1a2b3c4d
  python -m evaluation.analyze_log --run-id run-1a2b3c4d --daily-conversations 2000 --turns-per-conversation 4
  python -m evaluation.analyze_log --run-id run-1a2b3c4d --compare-run run-5e6f7a8b      # before/after optimisation
  python -m evaluation.analyze_log --run-id run-1a2b3c4d --lifecycle TC029               # Task 1d trace
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from config import settings  # noqa: E402


def load(log_path: str, run_id: str) -> list[dict]:
    with open(log_path, encoding="utf-8") as handle:
        return [e for e in (json.loads(line) for line in handle if line.strip()) if e.get("run_id") == run_id]


def p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1))))]


def price(pricing: dict, model: str, tin: int, tout: int) -> float | None:
    p = pricing.get("models", {}).get(model)
    if not p:
        return None
    return tin / 1e6 * p["input_per_million"] + tout / 1e6 * p["output_per_million"]


def analyse(events: list[dict], pricing: dict) -> dict:
    calls = [e for e in events if e["event"] == "llm_call" and e.get("ok")]
    failed_calls = [e for e in events if e["event"] == "llm_call" and not e.get("ok")]
    turns = [e for e in events if e["event"] == "turn_end"]
    tools = [e for e in events if e["event"] in ("tool_call", "tool_execute_confirmed")]
    by_model, by_purpose, by_language = defaultdict(list), defaultdict(list), defaultdict(list)
    for c in calls:
        by_model[c["model"]].append(c)
        by_purpose[c["purpose"]].append(c)
        by_language[c.get("language", "?")].append(c)

    def block(items):
        tin = sum(c["input_tokens"] for c in items)
        tout = sum(c["output_tokens"] + c.get("thinking_tokens", 0) for c in items)
        lat = [c["latency_ms"] for c in items]
        return {"calls": len(items), "input_tokens": tin, "output_tokens_incl_thinking": tout,
                "avg_input": round(tin / max(len(items), 1), 1), "avg_output": round(tout / max(len(items), 1), 1),
                "latency_ms_mean": round(statistics.mean(lat), 1) if lat else 0, "latency_ms_p95": p95(lat)}

    total_cost, unknown = 0.0, set()
    for c in calls:
        cost = price(pricing, c["model"], c["input_tokens"], c["output_tokens"] + c.get("thinking_tokens", 0))
        if cost is None:
            unknown.add(c["model"])
        else:
            total_cost += cost
    turn_latency = [t["latency_ms"] for t in turns]
    turn_lang = defaultdict(list)
    for t in turns:
        turn_lang[t.get("language", "?")].append(t["input_tokens"] + t["output_tokens"] + t.get("thinking_tokens", 0))
    return {
        "llm_calls_ok": len(calls), "llm_calls_failed": len(failed_calls), "turns": len(turns),
        "tool_calls": len(tools), "tool_failures": sum(1 for t in tools if not t.get("ok")),
        "by_model": {k: block(v) for k, v in by_model.items()},
        "by_purpose": {k: block(v) for k, v in sorted(by_purpose.items())},
        "by_language_llm_calls": {k: block(v) for k, v in by_language.items()},
        "tokens_per_turn_by_language": {k: round(statistics.mean(v), 1) for k, v in turn_lang.items() if v},
        "turn_latency_ms_mean": round(statistics.mean(turn_latency), 1) if turn_latency else 0,
        "turn_latency_ms_p95": p95(turn_latency),
        "total_cost_usd": round(total_cost, 6), "cost_per_turn_usd": round(total_cost / max(len(turns), 1), 8),
        "models_without_price": sorted(unknown),
        "guard_triggers": sum(1 for e in events if e["event"] == "guard_triggered"),
        "nlu_repairs": sum(1 for e in events if e["event"] == "nlu_validation" and e.get("ok") and e.get("attempt", 0) > 0),
        "nlu_fallbacks": sum(1 for e in events if e["event"] == "nlu_fallback"),
        "budget_cuts": sum(1 for e in events if e["event"] == "prompt_budget" and e.get("cut")),
    }


def monthly(report: dict, daily: int, turns_per_conversation: float, days: int = 30) -> dict:
    turns = daily * turns_per_conversation * days
    return {"assumed_conversations_per_day": daily, "assumed_turns_per_conversation": turns_per_conversation,
            "turns_per_month": turns, "monthly_cost_usd": round(report["cost_per_turn_usd"] * turns, 2)}


def lifecycle(events: list[dict], case_id: str) -> list[str]:
    """Readable understand -> plan -> act -> observe -> respond trace with tokens."""
    lines = []
    for e in events:
        if e.get("case_id") != case_id:
            continue
        ev = e["event"]
        if ev == "turn_start":
            lines.append(f"\n-- session {e.get('session_date')} turn {e.get('turn')} (language={e.get('language')})")
        elif ev == "llm_call" and e.get("ok"):
            phase = {"react_step": "PLAN/THINK", "respond": "RESPOND", "baseline_plan": "PLAN"}.get(
                e["purpose"], "UNDERSTAND" if e["purpose"].startswith("nlu") else e["purpose"].upper())
            lines.append(f"[{phase}] {e['purpose']} in={e['input_tokens']} out={e['output_tokens']} "
                         f"think={e.get('thinking_tokens', 0)} {e['latency_ms']}ms :: {e.get('output_preview') or ''}")
        elif ev in ("tool_call", "tool_execute_confirmed"):
            lines.append(f"[ACT] {e.get('tool')} {json.dumps(e.get('args', {}))} -> ok={e.get('ok')} status={e.get('status')} error={e.get('error')}")
        elif ev == "react_observe":
            lines.append(f"[OBSERVE] step {e['step']} {e['tool']} ok={e['ok']} status={e['status']}")
        elif ev == "turn_end":
            lines.append(f"[TURN END] route={e['route']} tokens in={e['input_tokens']} out={e['output_tokens']} "
                         f"calls={e['llm_calls']} {e['latency_ms']}ms :: {e.get('reply_preview') or ''}")
    return lines


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--log", default=settings.log_path)
    parser.add_argument("--pricing", default=str(ROOT / "evaluation" / "pricing.json"))
    parser.add_argument("--daily-conversations", type=int, default=2000)
    parser.add_argument("--turns-per-conversation", type=float, default=4)
    parser.add_argument("--compare-run")
    parser.add_argument("--lifecycle", help="case_id to print as an agent-lifecycle trace")
    args = parser.parse_args()
    pricing = json.loads(Path(args.pricing).read_text(encoding="utf-8"))
    events = load(args.log, args.run_id)
    if not events:
        sys.exit(f"No log lines with run_id={args.run_id} in {args.log}")
    if args.lifecycle:
        print("\n".join(lifecycle(events, args.lifecycle)))
        return
    report = analyse(events, pricing)
    report["monthly"] = monthly(report, args.daily_conversations, args.turns_per_conversation)
    output = {"run_id": args.run_id, **report}
    if args.compare_run:
        other = analyse(load(args.log, args.compare_run), pricing)
        other["monthly"] = monthly(other, args.daily_conversations, args.turns_per_conversation)
        output = {"before": {"run_id": args.compare_run, **other}, "after": output}
    print(json.dumps(output, indent=2))
    out = ROOT / "results" / f"log_summary_{args.run_id}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(output, indent=2), encoding="utf-8")
    print(f"\nSaved {out}")
    if report["models_without_price"]:
        print(f"WARNING: no price in pricing.json for {report['models_without_price']}: cost figures are incomplete.")


if __name__ == "__main__":
    main()
