# Production considerations

What this prototype already does well, and what it would take to run it in
production. Organized by the topics the assignment calls out: **reliability,
scalability, monitoring & tracing, security, deployment.**

The architecture is intentionally production-shaped: clean layer boundaries
(`db` / `llm` / `agent` / `tracing`), dependency injection, a typed `Database`
Protocol, a guardrail, retries, and structured traces. The items below are the
gaps you'd close to ship it.

---

## Reliability

**Today:** bounded self-correction retries; a read-only DB connection plus a SQL
guardrail; graceful failure messages; the whole run wrapped so nothing crashes
the caller. Unit tests cover the happy path, the retry loop, the guardrail, and
empty/NULL results.

**For production:**
- **Robust LLM calls.** The `anthropic` SDK already retries 429/5xx with
  backoff; set explicit `max_retries`/`timeout`, and add a circuit breaker so a
  provider outage fails fast instead of hanging requests.
- **Replace the keyword validator with a real SQL parser** (e.g. `sqlglot`).
  Parse the statement, assert it is a single read-only `SELECT`, and optionally
  enforce table/column allow-lists and an automatic `LIMIT`. This removes the
  string-literal false-positive noted in [`DESIGN.md`](DESIGN.md#trade-offs--known-limitations).
- **Query timeouts & row caps.** Cap execution time (SQLite
  `set_progress_handler`; `statement_timeout` on Postgres) and the number of
  rows materialized, so a pathological query can't exhaust resources.
- **Determinism & evaluation.** Maintain a regression set of
  (question → expected SQL/answer) pairs and run it in CI on model upgrades.
  Track a correctness metric, not just "it returned something".
- **Idempotency & graceful degradation.** Reads are naturally idempotent; on
  total LLM failure, fall back to a cached answer or a clear "try again" message.

---

## Scalability

**Today:** single in-process SQLite connection; one question at a time.

**For production:**
- **Real database + connection pooling.** Move to Postgres behind a pool
  (SQLAlchemy / pgbouncer). The agent doesn't change — implement the `Database`
  Protocol for Postgres (see [`DESIGN.md`](DESIGN.md#adapting-to-a-different-database)).
- **Stateless, horizontally scalable service.** The agent holds no per-request
  state beyond the call, so run it behind a load balancer with N replicas.
- **Prompt caching.** The schema description is large and identical across
  requests — cache it as a stable prompt prefix (Anthropic prompt caching) to
  cut latency and cost. Pre-compute `schema_description()` once per process
  rather than per graph build.
- **Model tiering & cost control.** Default `claude-opus-4-8` for quality; route
  simple/cheap questions to a smaller model (`claude-sonnet-4-6`/`haiku`). Track
  tokens per request (already surfaced in the trace `meta`) and set budgets.
- **Async & batching.** Use the async Anthropic client for concurrency; batch
  offline/bulk question sets via the Batches API at 50% cost.

---

## Monitoring & tracing

**Today:** a custom `Tracer` records a span per node (inputs, SQL, DB results,
timing, errors) and exports JSON. This is the debugging backbone.

**For production:**
- **Export to a tracing backend.** Emit spans as **OpenTelemetry** (or wire in
  **LangSmith**, which LangGraph integrates with natively) so traces land in
  Jaeger/Datadog/Honeycomb alongside the rest of the stack. The current
  `Tracer.to_dict()` maps cleanly onto OTel spans.
- **Metrics & dashboards.** Track answer-success rate, clarification rate,
  retry/attempt distribution, p50/p95 latency per node, token spend, and DB
  query time. Alert on success-rate drops and latency spikes.
- **Structured logging with correlation IDs.** One request id threaded through
  LLM calls, SQL, and the trace, so a user report maps to an exact run.
- **Sampling & retention.** Sample full traces in high volume; always keep
  traces for failed/clarified runs.

---

## Security

**Today:** a SQLite **authorizer** that denies all writes/DDL (enforced by the
engine, independent of and on top of `PRAGMA query_only`), a SQL guardrail that
blocks writes/multi-statements (stripping literals/comments first to avoid false
positives), SQL string-literal escaping in the offline backend, and API keys
read from the environment (never hard-coded).

**For production:**
- **SQL injection / blast radius.** Keep the read-only authorizer and upgrade
  the validator to a parser-based one; connect as a DB role that has only
  `SELECT` on the intended tables/views. Defense in depth, not a single check.
- **Least-privilege data access.** Expose curated views, not raw tables;
  enforce row-level security / multi-tenant scoping in the database so the agent
  physically cannot read another tenant's rows.
- **Prompt-injection awareness.** Data returned from the DB flows into the
  answer step — treat it as untrusted and never let it change tool/SQL behavior
  (here it only feeds answer phrasing). Keep operator instructions in the system
  prompt, not in user-controlled content.
- **Secrets management.** Inject `ANTHROPIC_API_KEY` from a secrets manager
  (Vault/SSM/Secrets Manager), rotate regularly, scope the key to the workspace.
- **PII & compliance.** Classify which columns are sensitive; redact them from
  traces/logs; honor retention and access-audit requirements (GDPR/FERPA for a
  real university). The trace currently logs result rows — gate that in prod.
- **AuthN/Z & rate limiting.** Put the service behind authentication, per-user
  authorization, and per-user rate limits to bound cost and abuse.

---

## Deployment

**Today:** a Python package with a CLI, an in-memory seeded DB, and pinned
dependencies (`requirements.txt`). Installs and tests run in seconds.

**For production:**
- **Package as a service.** Wrap the agent in a small API (FastAPI):
  `POST /ask {question}` → `{answer, sql, trace_id}`. The `AgentResult` already
  carries everything needed for the response.
- **Containerize.** A slim Python image; config via environment
  (`ANTHROPIC_API_KEY`, `UNIVERSITY_QA_MODEL`, DB connection string). Don't bake
  secrets into the image.
- **Externalize the database.** Connect to managed Postgres; run schema
  migrations (Alembic) as a deploy step rather than seeding at runtime.
- **CI/CD.** Run `pytest` + linters on every PR; run the eval regression set on
  model/prompt changes; gate deploys on both.
- **Health & readiness.** A `/health` endpoint that checks DB connectivity and
  (cheaply) LLM reachability; surface the active model and backend.
- **Rollout safety.** Pin the model id; canary new models/prompts behind a flag;
  keep the previous prompt version for quick rollback.
```
[client] → [FastAPI service (N replicas)] → Anthropic API (Claude)
                     │
                     └→ managed Postgres (read-only role, curated views)
                     └→ OpenTelemetry → tracing/metrics backend
```

---

## Summary

| Area        | Prototype today                          | Production next step                              |
| ----------- | ---------------------------------------- | ------------------------------------------------- |
| Reliability | retries, guardrail, read-only DB         | SQL parser, query timeouts, eval suite in CI      |
| Scalability | single SQLite, in-process                | Postgres + pool, stateless replicas, prompt cache |
| Monitoring  | custom tracer (JSON)                      | OpenTelemetry/LangSmith, metrics, alerts          |
| Security    | read-only, env keys, escaping            | least-privilege role, views/RLS, secrets manager  |
| Deployment  | CLI + pinned deps                         | FastAPI service, containers, CI/CD, migrations    |
