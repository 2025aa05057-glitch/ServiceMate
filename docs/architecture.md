# Architecture (Task 1b)


```mermaid
flowchart TB
    UI["UI: app.py (Streamlit) / cli.py"] --> CM

    subgraph CM["Conversation manager: agent/conversation.py  ServiceMate.handle()"]
        LANG["language.detect_language()<br/>reply language"] --> PEND{"pending confirmation /<br/>consent / interrupted task?"}
        PEND -- "yes / no" --> CONF["_confirm() -> registry.execute_pending()"]
        PEND -- "no" --> NLU["nlu.understand()<br/>LLM JSON -> schemas.validate_nlu()<br/>repair -> rule_based_nlu() fallback"]
        NLU --> POST["nlu.post_process()<br/>months, areas, readings, missing slots"]
        POST --> ROUTE{"_route()"}
        ROUTE -- "out of scope" --> REF["fixed refusal (templates)"]
        ROUTE -- "greeting / FAQ" --> DIRECT["responder.direct_reply() (no tools)"]
        ROUTE -- "memory request" --> MEMH["_memory(): consent / recall / forget"]
        ROUTE -- "one simple request" --> WF["_act(): workflow, one tool call"]
        ROUTE -- "several requests / check-then-change" --> REACT["react_loop.ReActAgent<br/>think -> act -> observe"]
        ROUTE -. "ORCHESTRATION=baseline" .-> BASE["baseline.run_plan_execute()"]
        WF --> RESP["responder.compose_reply()<br/>guards.guard_reply()"]
        REACT --> RESP
    end

    NLU --> LLM
    REACT --> LLM
    RESP --> LLM
    LLM["llm/client.py LLMClient<br/>Gemini / OpenAI / mock"]

    REACT --> REG
    WF --> REG
    CONF --> REG
    REG["tools/registry.py execute_tool()<br/>validate (tools/schema.py), ownership,<br/>precheck rules, pending action + idempotency key"] --> TOOLS["bill_tools / outage_tools /<br/>meter_tools / account_tools"]
    TOOLS --> DB[("SQLite: database/schema.sql<br/>customers, bills, outages,<br/>meter_readings, complaints")]

    subgraph STATE["State and memory (SQLite)"]
        CS["agent/state.py<br/>conversation_state, sessions, messages"]
        STM["agent/short_term.py<br/>window | summary_window"]
        LTM["agent/memory.py<br/>customer_memory (semantic)<br/>episodic_events (episodic)"]
        BUD["agent/token_budget.py PromptBudget"]
    end
    CM <--> CS
    CM --> STM
    CM <--> LTM
    RESP --> BUD
    REACT --> BUD

    LOG["logging_utils.log_event()<br/>logs/execution_log.jsonl (redacted)"]
    LLM -.-> LOG
    REG -.-> LOG
    CM -.-> LOG
```

Main design choices and rejected alternatives (expand these in the report):

* **Router + workflow + ReAct** instead of "everything through the agent": simple lookups cost about 2 LLM calls
  instead of 3-5 and are more predictable; ReAct is used only where one result decides the next call.
* **Confirmation and idempotency enforced in code** (pending_actions table), not by the prompt: the model cannot
  write data even if it ignores instructions.
* **Deterministic templates for safety-critical text** (confirmations, refusals, failures) and a guard on
  every LLM reply, rejected alternative: trusting the LLM wording.
* **Canonical memory keys** instead of free-form facts: makes "update replaces" and "forget everywhere" reliable.
* **Own ReAct loop** instead of a framework agent: full control of stop rules, repeated-call blocking and state
  persistence for restart.
