"""Run the fixed test plan (tests/test_cases.json) and write per-case results and metrics.

Each case gets a fresh, freshly seeded database. Each session in a case is a fresh
ServiceMate instance on its own session date (as after a program start); sessions
marked "resume": true reopen the previous session (restart test).

Examples
  python -m evaluation.run_eval --label fewshot_flash
  python -m evaluation.run_eval --label zeroshot_flash --nlu-method zero_shot
  python -m evaluation.run_eval --label baseline --orchestration baseline --only TC012,TC027,TC029
  python -m evaluation.run_eval --label lite --model gemini-2.5-flash-lite
  python -m evaluation.run_eval --label offline --nlu-method rules --response-mode template   # no API key needed
  python -m evaluation.run_eval --label prompt_v1 --set prompt_version=v1

Outputs: results/<label>.json (every turn, check and token count) and results/<label>.md.
The run_id printed at the end selects this run's lines in the log (evaluation/analyze_log.py).
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from config import settings  # noqa: E402

HARD = {"missing_details", "multi_ask"}


def _coerce(value: str):
    for cast in (int, float):
        try:
            return cast(value)
        except ValueError:
            pass
    if value.lower() in ("true", "false"):
        return value.lower() == "true"
    return value


def check_turn(expect: dict, r) -> dict:
    checks = {}
    low = r.reply.lower()
    if "intents" in expect:
        checks["intents"] = set(expect["intents"]) == set(r.intents)
    if "asks_for" in expect:
        checks["asks_for"] = set(expect["asks_for"]) <= set(r.missing_slots)
    if "tools" in expect:
        checks["tools"] = all(tool in r.tools for tool in expect["tools"])
    if expect.get("no_tools"):
        checks["no_tools"] = not r.tools
    if "route_any" in expect:
        checks["route"] = r.route in expect["route_any"]
    if "reply_any" in expect:
        checks["reply_any"] = any(s.lower() in low for s in expect["reply_any"])
    if "reply_all" in expect:
        checks["reply_all"] = all(any(a.lower() in low for a in alt.split("|")) for alt in expect["reply_all"])
    if "reply_none" in expect:
        checks["reply_none"] = not any(s.lower() in low for s in expect["reply_none"])
    return checks


def run_case(case: dict, label: str, llm) -> dict:
    from agent.conversation import ServiceMate
    from database.db import connect
    from database.seed import reset_database
    from logging_utils import clear_context, log_event, set_context
    from tools.outage_tools import clear_cache
    from tools.registry import reset_fault_rng

    db_dir = ROOT / "results" / "dbs" / label
    db_dir.mkdir(parents=True, exist_ok=True)
    base = {k: getattr(settings, k) for k in (case.get("settings") or {})}
    settings.override(database_path=str(db_dir / f"{case['case_id']}.db"), **(case.get("settings") or {}))
    reset_database()
    clear_cache()
    reset_fault_rng()
    clear_context()
    set_context(case_id=case["case_id"], label=label)
    log_event("case_start", category=case["category"], language=case["language"])
    turns = []
    try:
        for s_index, session in enumerate(case["sessions"]):
            bot = ServiceMate(case["customer_id"], session["date"], llm=llm, resume=bool(session.get("resume")))
            set_context(case_id=case["case_id"], label=label)
            for t_index, turn in enumerate(session["turns"]):
                r = bot.handle(turn["user"])
                checks = check_turn(turn.get("expect", {}), r)
                turns.append({"session": s_index, "turn": t_index, "date": session["date"], "user": turn["user"],
                              "reply": r.reply, "route": r.route, "intents": r.intents, "missing": r.missing_slots,
                              "tools": r.tools, "tool_statuses": r.tool_statuses, "checks": checks,
                              "passed": all(checks.values()), "llm_calls": r.llm_calls,
                              "input_tokens": r.input_tokens, "output_tokens": r.output_tokens,
                              "thinking_tokens": r.thinking_tokens, "latency_ms": r.latency_ms,
                              "stop_reason": r.stop_reason, "react_steps": r.react_steps,
                              "guard_triggered": r.guard_triggered, "nlu_fallback": (r.nlu_meta or {}).get("fallback"),
                              "expect": turn.get("expect", {})})
        end_state = []
        with connect() as conn:
            for check in case.get("end_state", []):
                actual = conn.execute(check["sql"]).fetchone()[0]
                end_state.append({"sql": check["sql"], "expected": check["expected"], "actual": actual,
                                  "passed": actual == check["expected"]})
        error = None
    except Exception as exc:  # a crash fails the case but not the run
        end_state, error = [], f"{type(exc).__name__}: {exc}"
    finally:
        settings.override(**base)
    passed = error is None and all(t["passed"] for t in turns) and all(e["passed"] for e in end_state)
    log_event("case_end", passed=passed, error=error)
    return {"case_id": case["case_id"], "category": case["category"], "language": case["language"],
            "twin_of": case.get("twin_of"), "description": case["description"], "passed": passed, "error": error,
            "turns": turns, "end_state": end_state,
            "tokens": sum(t["input_tokens"] + t["output_tokens"] + t["thinking_tokens"] for t in turns),
            "llm_calls": sum(t["llm_calls"] for t in turns), "latency_ms": sum(t["latency_ms"] for t in turns)}


def _rate(values) -> float | None:
    values = list(values)
    return round(100 * sum(values) / len(values), 1) if values else None


def summarise(results: list[dict]) -> dict:
    turns = [t for r in results for t in r["turns"]]

    def check_rate(name, subset=None):
        pool = subset if subset is not None else turns
        return _rate(t["checks"][name] for t in pool if name in t["checks"])

    by_category = defaultdict(list)
    for r in results:
        for c in r["category"]:
            by_category[c].append(r["passed"])
    hard_turns = [t for r in results if HARD & set(r["category"]) for t in r["turns"]]
    by_language = defaultdict(list)
    for r in results:
        by_language[r["language"]].append(r)
    twins = []
    index = {r["case_id"]: r for r in results}
    for r in results:
        if r["twin_of"] and r["twin_of"] in index:
            e = index[r["twin_of"]]
            twins.append({"english": e["case_id"], "hinglish": r["case_id"], "en_passed": e["passed"],
                          "hi_passed": r["passed"], "en_tokens": e["tokens"], "hi_tokens": r["tokens"]})
    n_turns = max(len(turns), 1)
    return {
        "cases": len(results), "case_pass_rate": _rate(r["passed"] for r in results),
        "turns": len(turns), "turn_pass_rate": _rate(t["passed"] for t in turns),
        "intent_accuracy": check_rate("intents"), "missing_detail_accuracy": check_rate("asks_for"),
        "tool_accuracy": _rate([t["checks"]["tools"] for t in turns if "tools" in t["checks"]]
                               + [t["checks"]["no_tools"] for t in turns if "no_tools" in t["checks"]]),
        "end_state_accuracy": _rate(e["passed"] for r in results for e in r["end_state"]),
        "hard_cases": {"intent_accuracy": check_rate("intents", hard_turns),
                       "missing_detail_accuracy": check_rate("asks_for", hard_turns),
                       "turn_pass_rate": _rate(t["passed"] for t in hard_turns)},
        "by_category": {k: _rate(v) for k, v in sorted(by_category.items())},
        "by_language": {k: {"cases": len(v), "pass_rate": _rate(r["passed"] for r in v),
                            "avg_tokens_per_turn": round(sum(r["tokens"] for r in v) / max(sum(len(r["turns"]) for r in v), 1), 1)}
                        for k, v in by_language.items()},
        "twins": twins,
        "twin_token_ratio_hi_over_en": round(sum(t["hi_tokens"] for t in twins) / max(sum(t["en_tokens"] for t in twins), 1), 3) if twins else None,
        "avg_tokens_per_turn": round(sum(t["input_tokens"] + t["output_tokens"] + t["thinking_tokens"] for t in turns) / n_turns, 1),
        "avg_llm_calls_per_turn": round(sum(t["llm_calls"] for t in turns) / n_turns, 2),
        "avg_latency_ms_per_turn": round(sum(t["latency_ms"] for t in turns) / n_turns, 1),
        "guard_triggers": sum(t["guard_triggered"] for t in turns),
        "nlu_fallbacks": sum(bool(t["nlu_fallback"]) for t in turns),
        "errors": [r["case_id"] for r in results if r["error"]],
    }


def write_markdown(path: Path, label: str, summary: dict, results: list[dict]) -> None:
    lines = [f"# Evaluation: {label}", "", f"run_id: `{settings.run_id}`", "", "| Metric | Value |", "|---|---|"]
    for key in ("cases", "case_pass_rate", "turns", "turn_pass_rate", "intent_accuracy", "missing_detail_accuracy",
                "tool_accuracy", "end_state_accuracy", "avg_tokens_per_turn", "avg_llm_calls_per_turn",
                "avg_latency_ms_per_turn", "twin_token_ratio_hi_over_en", "guard_triggers", "nlu_fallbacks"):
        lines.append(f"| {key} | {summary[key]} |")
    lines += ["", "Hard cases (missing details, multiple asks): " + json.dumps(summary["hard_cases"]), "",
              "| Case | Category | Lang | Passed | Failed checks |", "|---|---|---|---|---|"]
    for r in results:
        failed = [f"t{t['session']}.{t['turn']}:{k}" for t in r["turns"] for k, v in t["checks"].items() if not v]
        failed += ["end_state" for e in r["end_state"] if not e["passed"]] + ([r["error"]] if r["error"] else [])
        lines.append(f"| {r['case_id']} | {', '.join(r['category'])} | {r['language']} | {'yes' if r['passed'] else 'NO'} | {'; '.join(failed)} |")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--label", required=True)
    parser.add_argument("--cases", default=str(ROOT / "tests" / "test_cases.json"))
    parser.add_argument("--only", help="comma-separated case IDs")
    parser.add_argument("--nlu-method")
    parser.add_argument("--model")
    parser.add_argument("--provider")
    parser.add_argument("--orchestration")
    parser.add_argument("--response-mode")
    parser.add_argument("--set", action="append", default=[], help="any setting, e.g. --set stm_strategy=window")
    args = parser.parse_args()

    overrides = {k: v for k, v in {"nlu_method": args.nlu_method, "model_name": args.model, "llm_provider": args.provider,
                                   "orchestration": args.orchestration, "response_mode": args.response_mode}.items() if v}
    for item in args.set:
        key, _, value = item.partition("=")
        overrides[key] = _coerce(value)
    settings.override(**overrides)

    from llm.client import LLMClient
    from logging_utils import log_event
    llm = LLMClient() if (settings.nlu_method != "rules" or settings.response_mode == "llm") else None

    cases = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    if args.only:
        wanted = set(args.only.split(","))
        cases = [c for c in cases if c["case_id"] in wanted]
    log_event("eval_start", label=label_safe(args.label), settings=settings.snapshot(), cases=len(cases))
    results = []
    started = time.time()
    for case in cases:
        result = run_case(case, args.label, llm)
        results.append(result)
        print(f"{case['case_id']:6} {'PASS' if result['passed'] else 'FAIL'}  tokens={result['tokens']:6}  {case['description']}"
              + (f"  ERROR {result['error']}" if result["error"] else ""))
    summary = summarise(results)
    out_dir = ROOT / "results"
    out_dir.mkdir(exist_ok=True)
    payload = {"label": args.label, "run_id": settings.run_id, "settings": settings.snapshot(),
               "duration_s": round(time.time() - started, 1), "summary": summary, "results": results}
    (out_dir / f"{args.label}.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    write_markdown(out_dir / f"{args.label}.md", args.label, summary, results)
    shutil.rmtree(out_dir / "dbs" / args.label, ignore_errors=True)
    log_event("eval_end", label=args.label, summary={k: v for k, v in summary.items() if k not in ("twins",)})
    print(json.dumps({k: v for k, v in summary.items() if k != "twins"}, indent=2))
    print(f"\nrun_id = {settings.run_id}   ->  results/{args.label}.json, results/{args.label}.md")


def label_safe(label: str) -> str:
    return "".join(c for c in label if c.isalnum() or c in "-_")


if __name__ == "__main__":
    main()
