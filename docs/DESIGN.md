# Design decisions

This document explains *why* the system is built the way it is. It is meant to
be read alongside the code and walked through in an interview.

## Contents
- [Guiding principles](#guiding-principles)
- [1. Database schema](#1-database-schema)
- [2. The LLM boundary](#2-the-llm-boundary)
- [3. The LangGraph agent](#3-the-langgraph-agent)
- [4. Tracing](#4-tracing)
- [5. Error handling & the safety guardrail](#5-error-handling--the-safety-guardrail)
- [6. Database-agnostic design](#6-database-agnostic-design)
- [Adapting to a different database](#adapting-to-a-different-database)
- [Testing strategy](#testing-strategy)
- [Trade-offs & known limitations](#trade-offs--known-limitations)

---

## Guiding principles

1. **One responsibility per component.** `db`, `llm`, `agent`, and `tracing` are
   separate packages with narrow interfaces. You can explain, test, or replace
   any one without touching the others.
2. **The core logic is schema-agnostic.** The agent learns the schema by
   introspection at runtime; nothing about *this* university schema is baked
   into the graph or the production LLM.
3. **It must be debuggable and testable.** Every run produces a step-by-step
   trace, and the agent's control flow is covered by a suite that runs offline:
   a lightweight scripted stand-in drives the graph, and the real Claude path is
   tested against a mock SDK client — no API key or network needed.

---

## 1. Database schema

Files: [`schema.sql`](../src/university_qa/db/schema.sql),
[`seed.sql`](../src/university_qa/db/seed.sql).

```
teachers ──< course_offerings >── courses
                  │
                  ^
            enrollments >── grade_scale
                  v
              students
```

| Table              | Purpose                                                              |
| ------------------ | -------------------------------------------------------------------- |
| `teachers`         | Core entity. Has a `name` (required by the assignment).              |
| `students`         | Core entity. Has a `name`, plus `major` and `enrollment_year`.       |
| `courses`          | Core entity (`code`, `title`, `credits`, `department`).              |
| `course_offerings` | **Join entity**: a course taught by a teacher in a `semester`+`year`.|
| `enrollments`      | A student in an offering, with an optional `grade`.                  |
| `grade_scale`      | Lookup table: letter grade → GPA `grade_points`.                     |

### Why these choices

- **`course_offerings` as a first-class entity.** The relationship "a course is
  taught by a teacher in a specific semester" is many-to-many *over time*: the
  same course can be taught by different teachers in different terms. Modelling
  it as a join table with `(course_id, teacher_id, semester, year)` keeps the
  schema normalized and makes semester filtering natural.

- **`grade_scale` lookup instead of a numeric column on every enrollment.**
  Grades are letters (`A`, `B+`, …) and the numeric value comes from a single
  lookup row. This avoids duplicating the mapping on every enrollment (one place
  to change the scale) and means "average grade" is a clean **four-table join**
  (`enrollments → course_offerings → courses → grade_scale`), which exercises
  exactly the kind of query the assignment asks for.

- **`grade IS NULL` means "in progress".** Several Fall-2024 offerings are
  ungraded. This is realistic *and* gives the agent something to handle: an
  inner join to `grade_scale` naturally excludes ungraded rows, so an average
  over an entirely-in-progress course returns `NULL` (no graded rows) — which
  the agent reports honestly rather than as `0`.

- **Constraints that document intent.** `CHECK (semester IN (...))`, `UNIQUE`
  keys, and foreign keys make the schema self-describing — and they show up in
  the introspected schema the LLM reads.

The seed data is deliberately small but produces **distinct, checkable**
answers (e.g. exactly one teacher has the most offerings), so the docs and tests
can assert exact values.

---

## 2. The LLM boundary

Files: [`llm/base.py`](../src/university_qa/llm/base.py),
[`anthropic_llm.py`](../src/university_qa/llm/anthropic_llm.py),
[`prompts.py`](../src/university_qa/llm/prompts.py).

The agent depends on a tiny interface, not on a vendor SDK:

```python
class LLMClient(Protocol):
    name: str
    def generate_sql(self, question, schema, feedback=None) -> SQLGeneration: ...
    def synthesize_answer(self, question, sql, result, note=None) -> str: ...
```

Two methods, because the agent has exactly two LLM-backed steps: **NL→SQL** and
**results→prose**. The production implementation behind it is **`AnthropicLLM`**,
using the official `anthropic` SDK and `claude-opus-4-8` by default, with two
deliberate choices:

- **Structured outputs** (`output_config.format` + a JSON Schema) so the model
  returns a validated `{sql, reasoning, needs_clarification, clarification}`
  object. No brittle "find the SQL in the prose" parsing.
- **Adaptive thinking** (`thinking={"type": "adaptive"}`) so Claude can reason
  about joins/aggregations before committing to a query.

**Testing the boundary.** Because the interface is just two methods, tests drive
the agent with a tiny scripted stand-in (`ScriptedLLM` in `tests/conftest.py`)
that returns pre-baked `SQLGeneration` objects in order — enough to exercise the
whole graph (retry loop, guardrail, tracing) offline without per-test SDK
mocking. The production path is covered directly in `tests/test_anthropic_llm.py`
via a mock SDK client.

**Prompts are isolated** in `prompts.py`. Prompt wording is what you tune most;
keeping it out of the orchestration and SDK code makes it easy to iterate. The
prompts inject the schema as a parameter, so they contain no hard-coded table
names.

---

## 3. The LangGraph agent

Files: [`agent/state.py`](../src/university_qa/agent/state.py),
[`nodes.py`](../src/university_qa/agent/nodes.py),
[`graph.py`](../src/university_qa/agent/graph.py),
[`agent.py`](../src/university_qa/agent/agent.py).

**Why a graph and not a single LLM call?** Because "answer a database question"
is genuinely multi-step and some steps can fail in recoverable ways. A graph
lets us make each step explicit, route on its outcome, and *loop back to fix
mistakes* — and it gives us a natural place to hang the trace.

- **State** (`AgentState`) is a small `TypedDict`. Each node returns a partial
  dict that LangGraph merges in. Keeping it small is what makes the trace
  readable.
- **Nodes** are pure-ish functions on `AgentNodes`. Dependencies (`llm`, `db`,
  `schema`) are injected once at construction; the per-run `Tracer` arrives via
  `config["configurable"]`. This keeps nodes free of globals and easy to test.
- **Routing** is driven by a `status` string set by each node. The two edges
  back into `generate_sql` are the **self-correction loop**: when validation or
  execution fails, the error is written into `feedback` and handed to the model
  on the next attempt, bounded by `max_attempts`.

```
generate_sql → validate_sql → execute_sql → inspect_results → synthesize_answer
       ▲              │              │
       └── feedback ──┴──────────────┘   (retry on unsafe SQL or DB error)
```

`UniversityQAAgent` is the facade: `agent.ask(question)` builds a fresh tracer,
invokes the graph, and returns an `AgentResult` (answer, sql, results, status,
attempts, and the tracer).

---

## 4. Tracing

Files: [`tracing/tracer.py`](../src/university_qa/tracing/tracer.py).

The assignment requires showing the full path *User Input → LangGraph Nodes →
SQL → DB Results → Final Answer*. We implement a **custom tracer** rather than
depend on LangSmith, for two reasons: no external account/service is needed to
run or grade the project, and a hand-rolled tracer is itself easy to explain.

- A `Tracer` is created per `agent.ask()` call and passed to the graph via
  config — nodes never hold a reference to it directly.
- Each node opens a `span(name, inputs)` context manager and `log(...)`s its
  outputs (SQL, row counts, the result table, errors, token usage). The context
  manager records timing and captures exceptions.
- `render()` produces the human-readable trace; `to_dict()`/`to_json()` give a
  machine-readable form for logging or assertions.

See [`TRACES.md`](TRACES.md) for annotated output.

---

## 5. Error handling & the safety guardrail

The system is built to detect and recover from the failure modes the assignment
lists:

| Failure mode                 | Handled by                                              |
| ---------------------------- | ------------------------------------------------------- |
| Unsafe / wrong-shape SQL     | `validate_sql` — see the guardrail below                |
| SQL that errors at runtime   | `execute_sql` catches it → `feedback` → retry           |
| Empty results                | `inspect_results` flags zero rows → honest answer       |
| NULL aggregate (no graded rows)| `inspect_results` flags it → "No matching records"    |
| Ambiguous question           | LLM sets `needs_clarification` → agent asks the user    |
| LLM refusal / network error  | caught in `generate_sql`/`synthesize_answer` → clean failure |
| Anything unexpected          | `UniversityQAAgent.ask` wraps `invoke` in try/except    |

**The validation guardrail** (`AgentNodes._validate`) is defense-in-depth on top
of the read-only database. It strips string literals and comments first (so a
keyword or `;` *inside a literal* never causes a false rejection), then enforces:

- exactly **one** statement (no `;`-separated injection),
- it must be a `SELECT` or `WITH` query,
- no `INSERT/UPDATE/DELETE/DROP/ALTER/...` keywords.

If generated SQL is unsafe, it is **never executed**; the reason is fed back and
the model retries. **Independently of this guardrail**, the database connection
installs a SQLite *authorizer* that denies every write/DDL action. Unlike
`PRAGMA query_only` (a session toggle a statement could flip off), the authorizer
is enforced by SQLite on every statement and cannot be disabled via SQL — so even
a fully bypassed guardrail, or a `PRAGMA query_only = OFF` followed by an
`INSERT`, still cannot write. These are two genuinely independent layers.

**Retry semantics.** `attempts` increments on each `generate_sql`. Validation
and execution failures route back to `generate_sql` with feedback until
`attempts >= max_attempts`, at which point the run ends in `handle_failure` with
an honest message. This bounds the loop and is visible in the trace.

---

## 6. Database-agnostic design

The agent's core logic does not depend on the university schema:

- **`Database` is a Protocol** with three methods (`run_query`,
  `schema_description`, `table_names`). The agent is typed against the Protocol,
  not `SQLiteDatabase`.
- **Schema is introspected at runtime.** `schema_description()` emits the live
  `CREATE TABLE` statements plus discovered foreign keys. The agent injects this
  string into the prompt — it never enumerates tables itself.
- **No hard-coded schema.** `AnthropicLLM` only ever sees the introspected
  schema string injected into the prompt; no table or column names are baked
  into the agent or the LLM layer.

### Adapting to a different database

To point the agent at a **different SQLite database** (any schema): just pass a
different file — introspection and the real LLM handle the rest.

```python
from university_qa import SQLiteDatabase, UniversityQAAgent, AnthropicLLM
agent = UniversityQAAgent(SQLiteDatabase("hospital.db"), AnthropicLLM())
agent.ask("How many patients were admitted in 2024?")
```

To target a **different engine** (e.g. Postgres), implement the Protocol:

```python
class PostgresDatabase:
    def run_query(self, sql: str) -> QueryResult: ...        # use psycopg, read-only
    def schema_description(self) -> str: ...                 # introspect information_schema
    def table_names(self) -> list[str]: ...
```

Nothing in `agent/` changes — `AnthropicLLM` is schema-agnostic, so pointing the
agent at a new schema needs no changes to the LLM layer.

---

## Testing strategy

The suite (`tests/`, 63 tests, ~0.4s, fully offline) is layered like the code:

- **`test_database.py`** — queries, multi-table joins, aggregations, NULL/
  in-progress handling, schema introspection, and the read-only guard.
- **`test_agent_e2e.py`** — full graph behavior, driven by the scripted
  stand-in: correct answers, the
  self-correction loop, the guardrail blocking destructive SQL, empty/NULL
  results, clarification, retry exhaustion, and trace completeness.
- **`test_tracing.py`** — the tracer and the SQL validator in isolation.
- **`test_anthropic_llm.py`** — the production Claude path via a mock SDK client
  (request shape, parsing, refusal handling, and a full mocked-Claude run).

---

## Trade-offs & known limitations

These are deliberate scoping choices for a "small but working" deliverable:

- **The validator is keyword/structure-based, not a full SQL parser.** It strips
  string literals and comments before its checks (so `WHERE name = 'delete'` is
  fine) and reliably blocks writes and multi-statements, but it does not
  understand full SQL grammar — e.g. a column *aliased* `AS update` would be
  rejected. With the SQLite read-only authorizer underneath, this is a safe,
  conservative bias. A production version would use a real SQL parser such as
  `sqlglot` (see [`PRODUCTION.md`](PRODUCTION.md)).
- **SQLite, single process, no auth.** Appropriate for a demo; the production
  doc covers connection pooling, per-user limits, and deployment.
- **Empty results are not retried.** An empty result is often the *correct*
  answer ("no students got an F"), so we report it honestly rather than loop.
