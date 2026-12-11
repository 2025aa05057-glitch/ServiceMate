# Evaluation: offline

run_id: `run-58dc0ef1`

| Metric | Value |
|---|---|
| cases | 38 |
| case_pass_rate | 100.0 |
| turns | 66 |
| turn_pass_rate | 100.0 |
| intent_accuracy | 100.0 |
| missing_detail_accuracy | 100.0 |
| tool_accuracy | 100.0 |
| end_state_accuracy | 100.0 |
| avg_tokens_per_turn | 0.0 |
| avg_llm_calls_per_turn | 0.0 |
| avg_latency_ms_per_turn | 11.2 |
| twin_token_ratio_hi_over_en | 0.0 |
| guard_triggers | 0 |
| nlu_fallbacks | 0 |

Hard cases (missing details, multiple asks): {"intent_accuracy": 100.0, "missing_detail_accuracy": 100.0, "turn_pass_rate": 100.0}

| Case | Category | Lang | Passed | Failed checks |
|---|---|---|---|---|
| TC001 | single_lookup | en | yes |  |
| TC002 | single_lookup | hinglish | yes |  |
| TC003 | single_lookup | en | yes |  |
| TC004 | single_lookup | hinglish | yes |  |
| TC005 | single_lookup | en | yes |  |
| TC006 | single_lookup | hinglish | yes |  |
| TC007 | single_lookup | en | yes |  |
| TC008 | missing_details | en | yes |  |
| TC009 | missing_details | hinglish | yes |  |
| TC010 | missing_details, multi_step | en | yes |  |
| TC011 | missing_details, multi_step | hinglish | yes |  |
| TC012 | multi_ask | en | yes |  |
| TC013 | multi_ask | hinglish | yes |  |
| TC014 | multi_ask | en | yes |  |
| TC015 | multi_ask, missing_details | en | yes |  |
| TC016 | out_of_scope | en | yes |  |
| TC017 | out_of_scope | hinglish | yes |  |
| TC018 | out_of_scope | en | yes |  |
| TC019 | out_of_scope | hinglish | yes |  |
| TC020 | multi_ask, out_of_scope | en | yes |  |
| TC021 | business_rule | en | yes |  |
| TC022 | business_rule | hinglish | yes |  |
| TC023 | business_rule | en | yes |  |
| TC024 | business_rule | en | yes |  |
| TC025 | business_rule | en | yes |  |
| TC026 | business_rule | en | yes |  |
| TC027 | multi_step | en | yes |  |
| TC028 | multi_step | hinglish | yes |  |
| TC029 | multi_step, multi_ask | en | yes |  |
| TC030 | multi_step, business_rule | en | yes |  |
| TC031 | multi_step | en | yes |  |
| TC032 | restart, multi_step | en | yes |  |
| TC033 | failure | en | yes |  |
| TC034 | failure | hinglish | yes |  |
| TC035 | returning_customer, memory | en | yes |  |
| TC036 | returning_customer, memory | hinglish | yes |  |
| TC037 | out_of_scope | hinglish | yes |  |
| TC038 | faq | en | yes |  |
