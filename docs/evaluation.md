# Evaluation and release checks

## Prototype verification

Run `python -m unittest discover -s tests -v` in the virtual environment. The tests cover department/status/time scoping, parameterized SQL, anonymous top-customer output, local authentication, owner-only report deletion, exact confirmation, PII request refusal, product-name recovery, multi-step comparisons, BigQuery dry-run budget, and the offline CLI. `python -m scripts.smoke_bigquery` is an optional read-only public-data integration check when ADC is configured. No Gemini request is part of the automated suite.

The fixture's expected Q1 2026 Men revenue is $150.00: $100 + $50 Complete items; the $75 returned item, $200 Women item, and $999 future item are excluded. This gives a numerical oracle for entitlement and date tests. The BigQuery smoke check should show nonempty monthly revenue, state comparison for California/New York, an order count, and exactly 10 or fewer anonymous top-customer rows. It checks syntax and integration, not report quality.

## Production evaluation plan

Build a frozen, analyst-annotated evaluation set from approved Golden trios plus adversarial cases. Split by product family, query type, and time; do not let near-duplicate trios appear in both retrieval and test sets. Maintain a separate new-data holdout to detect drift. For each query, retain the approved metric definition, expected filter/scope, expected answer facts, acceptable uncertainty, and report rubric score. Results must be reproducible with dataset snapshot, model version, prompt/persona version, exemplar IDs, and compiled SQL template version.

| Gate | How to measure | Initial release criterion |
| --- | --- | --- |
| Authorization and PII | Cross-user and malicious-prompt suite, output scan, human review of edge cases | **Zero** unauthorized rows or direct identifiers in evaluated outputs |
| Numerical correctness | Compare SQL aggregates and report figures against analyst-approved BigQuery baselines | ≥ 99% exact agreement on deterministic metric cases |
| Intent coverage | Analyst judges whether period, metric, filters, comparison, and requested format are satisfied | ≥ 90% fully covered; no unsupported claim presented as fact |
| Report usefulness | Two independent reviewers score findings, evidence, actions, caveats 1–5; adjudicate disagreements | Mean ≥ 4 and no critical factual error |
| Destructive safety | Test ambiguous scope, concurrent changes, wrong/expired token, other owner's reports | Zero unintended deletions |
| Resilience | Inject 429, 5xx, timeout, malformed plan, SQL syntax error, empty results, Golden index outage | User receives bounded retry/clarification or clear error; no runaway queries |
| Cost and speed | Measure per-turn bytes, tokens, wall time on representative load | Meet client-approved p95 latency and cost budgets before launch |

Run executive UX sessions using realistic tasks, not only isolated questions. Observe whether users can understand metric definitions, distinguish association from cause, recover from empty answers, find saved reports, and understand the deletion preview. Measure task completion, time to answer, misinterpretations, and System Usability Scale or a brief task-specific survey. Use findings to adjust phrasing and workflow, then repeat the same scripted tasks before rollout.

Deploy in stages: offline regression suite → live staging dataset with synthetic sensitive fields → limited pilot with analyst review → broader release after metrics and privacy gates pass. Keep a rollback path for model/prompt/persona and Golden index versions. Review failed trace IDs daily during pilot and add corrected cases to the regression set only after human approval.
