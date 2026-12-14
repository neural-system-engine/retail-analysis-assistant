# Architecture and technical design

## Scope and service choices

The **working prototype** is a Python CLI plus LangGraph workflow. It supports mock/Gemini planning and synthetic/BigQuery data independently, with a static SQL compiler, local SQLite identity/report store, and JSONL events. The **production design** below adds managed identity, persistent workflow state, a curated data boundary, Golden Knowledge retrieval, user preferences, editable personas, and evaluation infrastructure. These added components are proposed, not implemented in the CLI.

LangGraph is used because its explicit nodes make routing, bounded repair, and the deletion `interrupt`/resume step inspectable. The team's hands-on experience with LangGraph is limited to this prototype; adopting it for production requires load, persistence, and recovery testing. Gemini is the preferred planner/synthesis model because the assignment requests a Google Gemini integration and the SDK supports structured JSON output. Its output is treated as untrusted planning input. The model's API access is currently blocked by the user's project-level 403, so only the adapter's mocked tests are verified. The documented model ID is configurable, as availability changes. Cloud Run fits stateless Python API/worker components; Cloud SQL PostgreSQL supplies transactional reports, accounts, preferences, persona versions, and workflow state; BigQuery supplies scalable read-only aggregates; GCS holds versioned Golden Knowledge objects; and Cloud Logging/Trace/Monitoring handle operations.

## High-level design

```mermaid
flowchart LR
    E[Executive browser or CLI] --> I[Company OIDC / IAP]
    I --> API[Cloud Run API + LangGraph orchestrator]
    API --> P[Policy and entitlement service]
    API --> CP[(Cloud SQL: reports, preferences, checkpoints, personas)]
    API --> GR[Golden retriever]
    GR --> VX[(BigQuery vector index: approved exemplars)]
    GR --> GB[(GCS Golden Knowledge bucket: versioned trios)]
    API --> LLM[Gemini planner and grounded synthesis]
    API --> QC[Static query compiler + validator]
    QC --> BQ[BigQuery dry-run, bounded read-only job]
    BQ --> CV[(Curated BigQuery views: orders, items, products, users)]
    API --> AUD[Cloud Logging / Trace / Monitoring]
    LLM --> AUD
    BQ --> AUD
    HX[Human analyst review UI] --> ING[Cloud Run ingestion job]
    ING --> GB
    ING --> VX
    HX --> CP
```

**Production trust boundaries.** The browser holds an OIDC session, never a BigQuery credential. Cloud Run's service account receives only read access to curated aggregate views plus BigQuery Job User on the execution project; its report-writing identity is separate from data reads. Curated views omit direct identifiers and expose only the columns needed for aggregation. The application also enforces the signed-in user's product entitlements inside every compiled query. An executive's department list comes from an entitlement service, not a prompt. GCS Golden objects and the vector index are accessible only to the retriever/ingestion identities. Secret Manager stores Gemini credentials; no keys appear in source or logs.

The public `thelook_ecommerce` tables are a stand-in for raw logs. In this assessment prototype, `order_items` supplies complete sale prices and dates, `products` supplies department and product attributes, `users` supplies state for aggregates, and `orders` joins into order/AOV metrics. In production, the same relationships would be exposed through authorized views or a curated mart, with data-owner approval and row/column policies. The current CLI does not grant direct BigQuery access to end users.

## Analysis path and message correspondence

1. The API validates OIDC identity, loads authorized product IDs/departments, user preferences, and the active persona version. It assigns a session ID and trace ID.
2. A policy gate rejects non-analysis or PII requests and routes deletion requests to a separate confirmation workflow. The production gate also classifies prompt injection and disallowed data requests.
3. The retriever embeds the question, filters approved Golden exemplars by tenant, product scope, data version, and task type, and returns a few relevant analyst trios. The trios provide interpretation hints and metric definitions, not executable authority. A provenance ID accompanies each retrieved item.
4. Gemini receives the sanitized question, allowed schema/metric vocabulary, approved exemplar excerpts, permitted entitlements, and prior **query specifications** relevant to the conversation. It emits a typed plan (`metric`, `dimension`, period, filters, intent), never SQL to execute. The application validates the shape and rejects unsupported operations.
5. The compiler assembles SQL from fixed joins, fields, metrics, and parameterized filters. It injects the product restriction and `Complete`/as-of date predicates. An AST/policy validator in production would reject any SQL outside a single read-only `SELECT` against approved views, including DDL, DML, external connections, or unscoped joins.
6. A BigQuery dry-run estimates scanned bytes. The executor rejects work above the configured cap, sets `maximum_bytes_billed`, a 30-second timeout, a 100-row result cap, and an execution identity with read-only permissions. A successful job returns only aggregates, with job ID, bytes, and a report as-of time.
7. The answer generator uses the returned values and Golden interpretation guidance. It labels observations as observations, provides metric definitions and period, and says when causes remain hypotheses. A final privacy/output validator checks for identifiers and unexpected fields. Reports include findings and action items, then are stored under the owner's ID.
8. Each stage emits a structured event carrying the same trace ID and a stage ID. The UX can display a trace reference on failure, allowing an operator to reconstruct which stage, model version, exemplar IDs, query hash/job ID, and persona version were involved without logging raw PII by default.

The prototype implements steps 2, 4–6 and part of 7–8. It renders answers deterministically from query results, without Golden retrieval or personalized prose. This makes the offline and BigQuery modes testable while Gemini access is blocked.

## Golden Knowledge: retrieval and update loop (production design)

The theoretical bucket contains versioned **question → analyst SQL → analyst report** records. Ingestion runs only after a human analyst approves a record. The job strips direct identifiers, verifies that the SQL is read-only and within the approved schema, records metric definitions and data time, stores the immutable original plus a sanitized retrieval form in GCS, then computes an embedding for the question/interpretation. The index holds the embedding, object version, task label, department/tenant ACL, approval status, and a small safe summary. A withdrawal or corrected record updates the index and marks old versions inactive; object versioning retains an audit trail.

At query time, the retriever applies ACL and approval filters **before** ranking similar questions. It returns 3–5 examples with provenance and recency; a reranker can favor matching metric definitions and period. If retrieval is unavailable or no example passes policy, the agent uses the maintained metric catalog and says that prior analyst guidance was unavailable. It never copies a historical SQL statement into the executor. This prevents an old or malicious trio from overriding current entitlements or filters. A periodic review measures retrieval relevance and detects stale interpretations as products or schemas change.

## Requirement mapping

| Requirement | Prototype behavior | Production design |
| --- | --- | --- |
| 1. Hybrid intelligence | No Golden Bucket; clearly marked as theoretical | GCS approved trios, BigQuery vector index, ACL-filtered retrieval, provenance, human-reviewed updates |
| 2. Safety and PII | Two password-hashed demo accounts with Men/Women department access; parameterized allowlisted SQL; no PII columns selected; anonymous top-customer ranks | OIDC, least-privilege identities, curated views and row policies, output validator, adversarial testing, scoped exemplars |
| 3. Destructive ops | Owner-scoped report lookup, preview count/titles, random exact token, 5-minute expiry, LangGraph interrupt, recheck before delete | Durable checkpoint in Cloud SQL, transactional candidate-set compare/delete, audit event, optional undo window |
| 4. Learning loop | No automatic learning; session remembers last query specs | User preferences in Cloud SQL with explicit controls; feedback labels → review queue → Golden updates and offline evaluations; no uncontrolled prompt self-editing |
| 5. Resilience | One transient BigQuery retry, one syntax replan, scoped catalog suggestion on empty product results, cost/row/time limits, friendly errors | Circuit breakers, queued retries with jitter, model fallback policy, schema drift alerts, cached non-sensitive metadata, recovery SLOs |
| 6. Quality assurance | Unit and workflow tests, fixture and public-data smoke tests | Golden evaluation set, human report rubric, adversarial privacy suite, cost and latency budgets, executive UX study, staged rollout |
| 7. Observability | JSONL stage events with trace ID, hashed user, job ID, bytes, duration, error class; no prompt or result bodies | Cloud Trace spans and metrics, access-controlled redacted transcript sampling, retention policy, alerting and investigation console |
| 8. Persona agility | Fixed report presentation in code | Non-developer admin UI writes approved tone templates into versioned Cloud SQL rows; runtime refresh; safety/data policies remain immutable |

### Product and privacy enforcement

For the assessment, a user is assigned one of two product departments. Every analysis query joins `products` and applies `p.department IN UNNEST(@allowed_departments)`. Requested departments outside the entitlement are rejected. The result schema contains only aggregate values or product/state labels; the top-customer query groups by `user_id` **inside BigQuery** but returns only rank and spend. The CLI does not show names, emails, postal addresses, or customer IDs. In production, entitlements should be product IDs or a maintained product hierarchy so company roles can be more precise than Men/Women. Sensitive fields remain outside the curated view and model context. Small-cell suppression should be added if real customer data can be reidentified through tiny groups; the public demo does not implement it.

### Deletion sequence

```mermaid
sequenceDiagram
    participant U as Executive
    participant A as LangGraph workflow
    participant R as Reports store
    U->>A: Delete my reports matching phrase/session
    A->>R: List matching reports WHERE owner = user
    R-->>A: IDs and titles
    A-->>U: Preview count, titles, exact DELETE token
    Note over A: Graph pauses at interrupt
    U->>A: DELETE token
    A->>A: Verify exact token and expiry
    A->>R: Recheck owned candidate IDs
    R-->>A: Current IDs
    A->>R: Delete only if candidate set still matches
    R-->>A: Deleted count
    A-->>U: Final count
```

The current SQLite implementation uses `BEGIN IMMEDIATE` to compare the previewed owner-scoped set and delete it in one transaction; every `DELETE` also includes the owner. A production PostgreSQL transaction should lock the relevant report rows and compare the candidate set before deleting. A retry/new preview is required if the set changes.

### Preferences, feedback, and persona edits

Each user can set presentation preferences (table/bullets, detail level, chart/text) through the UI. Store them as typed fields with update timestamp and give the user a way to view/reset them. Do not infer a permanent preference from one request. The system-level loop stores explicit thumbs-up/down and analyst corrections, redacts them, samples failures by trace ID, and sends candidates for human review. Approved corrections enter a versioned Golden record and a regression set; a new model/prompt/persona is deployed only after it passes privacy, correctness, latency, and cost gates.

The CEO's report tone is a separate, versioned template with an admin UI and preview. A non-developer editor can update it and submit it for approval; the active version is read at runtime (short cache TTL), so no redeployment is required. Mandatory safety instructions, metric definitions, and data access controls are stored in a higher-priority immutable policy, so a tone edit cannot widen access or alter SQL. Every report records persona version for audit/reproduction.

### Failure handling and observability

The model can be unavailable, malformed, or return an unsupported plan. The prototype surfaces a clear error or a bounded clarification; it does not run model-generated SQL. Transient BigQuery failures receive one retry. A BigQuery syntax error triggers one new plan and recompile. Empty results for a named product trigger a scoped catalog candidate lookup; the agent asks the user to confirm a name instead of silently broadening the query. Budget, row, and timeout limits prevent runaway work. No report is saved after query failure. Production adds provider-specific circuit breakers, retry backoff, and a tested fallback policy; a fallback must never weaken authorization or privacy.

Track intent routing, plan validation rejection rate, query repair rate, empty-result rate, report rubric score, PII policy violations, authorization rejects, deletion previews/cancellations/completions, model/provider errors, BigQuery job errors, bytes per turn, latency p50/p95/p99, and user task success. Correlate all stages with `trace_id`, session ID, hashed user, model/prompt/persona version, Golden exemplar IDs, SQL template hash, and BigQuery job ID. Protect a separately encrypted, access-controlled **redacted** transcript sample for deep debugging, with a short retention period and documented access audit. Raw prompts, full SQL parameters, report bodies, and direct identifiers are absent from normal operational logs.
