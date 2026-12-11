# ServiceMate: Group 140, Variant V32

Electricity customer-service agent (domain 7) with the **mixed-language (English/Hinglish)** special challenge.
ServiceMate checks bills, checks outages by area, registers no-power complaints and takes meter readings.
It uses real tools against a SQLite database, asks for confirmation before any change, runs its own ReAct loop,
and remembers customers across sessions. All customer data is synthetic.

## Setup

```bash
python -m venv venv
# Windows PowerShell:  venv\Scripts\Activate.ps1
# macOS / Linux:       source venv/bin/activate
pip install -r requirements.txt           # or: uv venv venv && uv pip install -r requirements.txt
# requirements.lock.txt is already committed with pinned versions used for the report
cp .env.example .env                      # We are using Gemini so edit GEMINI_API_KEY in .env
python -m database.seed --reset           # creates the synthetic database
python check_setup.py                     # checks packages, .env, model names and makes one test call
```

## Run

```bash
streamlit run app.py                                         # chat UI (pick customer + session date)
python cli.py --customer CUST003 --date 2026-11-10 --new     # CLI: each run = fresh program start on its own date
python cli.py --customer CUST001 --offline                   # no API key: rule-based NLU + template replies
```

## Test

```bash
pytest -q                      # 38 unit tests, no API key needed (mock LLM for the ReAct tests)
python tests/run_all.py        # same tests without pytest
```

## Evaluate (all report numbers come from these runs and the log)

```bash
# Fixed test plan: tests/test_cases.json (38 cases, 13 Hinglish = 34%)
# One-shot matrix (needs GEMINI_API_KEY in .env):
bash evaluation/run_all_evals.sh

# Or run labels individually:
python -m evaluation.run_eval --label fewshot_main                           # main configuration
python -m evaluation.run_eval --label zeroshot      --nlu-method zero_shot   # Task 2b: prompting method 1
python -m evaluation.run_eval --label stepbystep    --nlu-method step_by_step
python -m evaluation.run_eval --label prompt_v1     --set prompt_version=v1  # Task 2a: prompt v1 vs v2
python -m evaluation.run_eval --label temp07        --set temperature_response=0.7   # Task 2d
python -m evaluation.run_eval --label baseline      --orchestration baseline --only TC010,TC011,TC012,TC013,TC014,TC027,TC028,TC029,TC030,TC031   # Task 3c
python -m evaluation.run_eval --label react_only    --orchestration react_only        # Task 1c / 5b comparison
python -m evaluation.run_eval --label lite          --model gemini-3.5-flash-lite      # Task 5a: second model
python -m evaluation.run_eval --label stm_window    --set stm_strategy=window          # Task 4b
python -m evaluation.run_eval --label ltm_all       --set ltm_strategy=all             # Task 4c alternative
python -m evaluation.run_eval --label budget_naive  --set budget_strategy=drop_oldest --set context_budget=2500   # Task 4e
python -m evaluation.run_eval --label no_cache      --set outage_cache=false           # Task 6 own improvement
python -m evaluation.run_eval --label offline       --nlu-method rules --response-mode template   # plumbing check, no LLM

# Numbers from the log (tokens, latency, cost, lifecycle traces)
python -m evaluation.analyze_log --run-id <run_id printed by run_eval>
python -m evaluation.analyze_log --run-id <after> --compare-run <before> --daily-conversations 2000 --turns-per-conversation 4
python -m evaluation.analyze_log --run-id <run_id> --lifecycle TC029        # Task 1d trace with tokens per step
python -m evaluation.compare_memory                                         # Task 4b/4e strategy comparison
```

# AI Assistance in arriving at this required quota
Free tier: a full run is about 66 turns x 2-6 LLM calls. Keep `REQUESTS_PER_MINUTE` below the quota, and use
`--only` while developing. Fill in `evaluation/pricing.json` from the provider's pricing page before quoting costs.

## Where each task lives

| Task | What | Code |
|---|---|---|
| 1b | Architecture | `docs/architecture.md, docs/architecture.jpg` (diagram with file/function names) |
| 1c | Router: refuse / FAQ / memory / workflow / ReAct | `agent/conversation.py` `ServiceMate._route`, `_act` |
| 1d | Lifecycle with tokens | `evaluation/analyze_log.py --lifecycle` |
| 2a | System prompts v1, v2 (separate files) | `prompts/system_v1.md`, `prompts/system_v2.md` |
| 2b | Structured output, 3 prompting methods | `agent/schemas.py`, `prompts/nlu_*.md`, `agent/nlu.py` `understand` |
| 2c | Format + business checks, repair then rules fallback | `agent/schemas.py` `validate_nlu`, `agent/nlu.py` `post_process`, `agent/guards.py` |
| 2d | Temperatures per turn type | `config.py` `temperature_nlu/react/response` |
| 3a | Tools, input checks, ownership, confirmation, idempotency | `tools/registry.py`, `tools/*_tools.py`, `tools/schema.py` |
| 3b | Own ReAct loop, stop rules, no repeated failed call | `agent/react_loop.py` |
| 3c | Plan-then-execute baseline | `agent/baseline.py` |
| 3d | Failure injection, restart from saved state | `TOOL_FAULT_RATE`, `agent/state.py`, `ReActAgent.resume` |
| 4a | State outside the LLM | `agent/state.py` (`conversation_state` table) |
| 4b | Window vs summary+window | `agent/short_term.py`, `evaluation/compare_memory.py` |
| 4c | Semantic + episodic memory, ranked vs all | `agent/memory.py` |
| 4d | Consent, truthful recall, separation, log redaction | `agent/memory.py`, `logging_utils.py` |
| 4e | Token budget, priority vs drop_oldest | `agent/token_budget.py` |
| 5 | Models, optimisation, monthly cost | `llm/client.py`, `evaluation/analyze_log.py` |
| 6 | Hinglish (code-level) + own improvement (outage cache) | `agent/language.py`, `tools/outage_tools.py` |

## Project layout

```
app.py, cli.py            UI and command line
config.py                 all settings (.env)
logging_utils.py          JSONL log with PII redaction
llm/client.py             Gemini / OpenAI / mock client, retries, rate limit, token logging
agent/                    conversation manager, NLU, ReAct, baseline, memory, state, budget, language, guards
tools/                    tool registry and the domain tools
database/                 schema.sql, seed.py (synthetic data), db.py
prompts/                  all prompt templates
evaluation/               run_eval.py, analyze_log.py, compare_memory.py, pricing.json
tests/                    unit tests and test_cases.json (the fixed test plan)
logs/execution_log.jsonl  the unedited log of the final runs (commit it)
```

## Synthetic data (session date 2026-11-15 unless a test says otherwise)

| Customer | Area | Notes |
|---|---|---|
| CUST001 | Sector 21 | active outage on 15 Nov (transformer, back 18:00); last reading 4985; Oct bill Rs 1,905 |
| CUST002 | Lakeview Colony | no outages; Oct bill already paid |
| CUST003 | Old Town | planned maintenance 20 Nov; last reading 5510 |
| CUST004 | Sector 21 | already submitted a November reading (one-per-month rule) |
| CUST005 | Green Park | last reading 1225 |
| CUST006 | Riverside | active cable-damage outage 14-16 Nov |

## AI assistance

Parts of this documentation were drafted with an AI assistant (Claude). Every team member is able to explain and
reproduce the parts we claim.
