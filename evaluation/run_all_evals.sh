#!/usr/bin/env bash
# Run the Task 2–6 evaluation matrix. Requires a valid .env with GEMINI_API_KEY.
# Usage:  bash evaluation/run_all_evals.sh
set -euo pipefail
cd "$(dirname "$0")/.."
# shellcheck disable=SC1091
source venv/bin/activate

if [[ ! -f .env ]]; then
  echo "Missing .env — copy .env.example to .env and set GEMINI_API_KEY"
  exit 1
fi

mkdir -p results
# Keep one continuous unedited log for the final submission.
export LOG_PATH="${LOG_PATH:-logs/execution_log.jsonl}"

echo "== offline plumbing (no LLM) =="
python -m evaluation.run_eval --label offline --nlu-method rules --response-mode template

echo "== Task 2a/2b main few-shot =="
python -m evaluation.run_eval --label fewshot_main

echo "== Task 2b prompting methods =="
python -m evaluation.run_eval --label zeroshot   --nlu-method zero_shot
python -m evaluation.run_eval --label stepbystep --nlu-method step_by_step

echo "== Task 2a prompt v1 =="
python -m evaluation.run_eval --label prompt_v1 --set prompt_version=v1

echo "== Task 2d temperature =="
python -m evaluation.run_eval --label temp07 --set temperature_response=0.7

echo "== Task 3c baseline vs react_only =="
python -m evaluation.run_eval --label baseline   --orchestration baseline \
  --only TC010,TC011,TC012,TC013,TC014,TC027,TC028,TC029,TC030,TC031
python -m evaluation.run_eval --label react_only --orchestration react_only

echo "== Task 4b/4c/4e memory & budget =="
python -m evaluation.run_eval --label stm_window   --set stm_strategy=window
python -m evaluation.run_eval --label ltm_all      --set ltm_strategy=all
python -m evaluation.run_eval --label budget_naive --set budget_strategy=drop_oldest --set context_budget=2500
python -m evaluation.compare_memory

echo "== Task 5a second model =="
python -m evaluation.run_eval --label lite --model gemini-3.5-flash-lite

echo "== Task 6 own improvement (no outage cache) =="
python -m evaluation.run_eval --label no_cache --set outage_cache=false

echo
echo "Done. Analyse a run with:"
echo "  python -m evaluation.analyze_log --run-id <run_id from results/*.json>"
echo "  python -m evaluation.analyze_log --run-id <after> --compare-run <before> --daily-conversations 2000 --turns-per-conversation 4"
