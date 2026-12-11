# Report working folder

Keep report drafts and evidence notes here. The final report must use actual
implementation details, measured results (from logs/execution_log.jsonl via
evaluation/analyze_log.py and results/*.json), and screenshots from your own runs.

Suggested evidence to capture (Task 7c):
- confirmation before a change: TC027 / TC029 (debug panel open)
- recovery from a failure: TC033 (TOOL_FAULT_RATE=1.0) and the ReAct blocked-repeat test
- memory after a restart: TC035 sessions 2-3 run with `python cli.py ... --new` on new dates
- interrupted task resumed after restart: tests/test_react.py::test_interrupted_task_resumes_after_restart
