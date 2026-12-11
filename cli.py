"""Command-line chat. Each run is a fresh program start on the given session date.

  python cli.py --customer CUST003 --date 2026-11-10            # resume today's open session, if any
  python cli.py --customer CUST003 --date 2026-11-17 --new      # always start a new session
  python cli.py --customer CUST001 --date 2026-11-15 --offline  # rules + templates, no API key

Commands inside the chat: /state  /memory  /debug  /quit
"""
from __future__ import annotations

import argparse
import json

from config import settings


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--customer", default="CUST001")
    parser.add_argument("--date", default="2026-11-15", help="session date YYYY-MM-DD")
    parser.add_argument("--new", action="store_true", help="start a new session instead of resuming")
    parser.add_argument("--offline", action="store_true", help="rule-based NLU and template replies (no LLM)")
    args = parser.parse_args()
    if args.offline:
        settings.override(nlu_method="rules", response_mode="template")

    from agent.conversation import ServiceMate
    from agent.memory import recall_all
    from database.seed import ensure_seeded

    ensure_seeded()
    bot = ServiceMate(args.customer, args.date, resume=not args.new)
    print(f"[session {bot.state.session_id} | {args.customer} | {args.date} | run_id {settings.run_id}]")
    print("ServiceMate:", bot.opening_message())
    last = None
    while True:
        try:
            message = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not message:
            continue
        if message == "/quit":
            break
        if message == "/state":
            print(bot.state.to_json())
            continue
        if message == "/memory":
            print(json.dumps(recall_all(args.customer), indent=2))
            continue
        if message == "/debug":
            print(json.dumps(last.to_dict() if last else {}, indent=2, ensure_ascii=False))
            continue
        last = bot.handle(message)
        print("ServiceMate:", last.reply)
        print(f"   [route={last.route} intents={last.intents} tools={last.tools} "
              f"llm_calls={last.llm_calls} tokens={last.input_tokens}+{last.output_tokens}]")


if __name__ == "__main__":
    main()
