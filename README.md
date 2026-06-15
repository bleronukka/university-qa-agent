# University Database + LangGraph QA Agent

A question-answering system over a relational **university database**. You ask a
question in plain English; a **LangGraph** agent translates it to SQL, runs it,
and returns a human-readable answer — with a full, inspectable execution trace.

```
"What is the average grade in CS101?"  ──►  Average grade: 3.45.
"Which teacher teaches the most courses?"  ──►  Grace Hopper (4 offerings)
```

It is built to be **explainable, debuggable, database-agnostic, and tested**.

---

## Table of contents

- [Quick start](#quick-start)
- [What it does](#what-it-does)
- [Architecture](#architecture)
- [The LangGraph agent](#the-langgraph-agent)
- [Tracing & observability](#tracing--observability)
- [Debugging & error handling](#debugging--error-handling)
- [Database-agnostic design](#database-agnostic-design)
- [Project layout](#project-layout)
- [Tests](#tests)
- [Where each requirement lives](#where-each-requirement-lives)
- [Further docs](#further-docs)

---

## Quick start

Python 3.10+.

```bash
# 1. Install
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
pip install -e .

# 2. Set your Anthropic API key (the agent uses Claude)
cp .env.example .env        # then edit .env: ANTHROPIC_API_KEY=sk-...
#   or simply: export ANTHROPIC_API_KEY=sk-...

# 3. Run the demo
python scripts/demo.py

# 4. Ask your own question
python -m university_qa.cli "How many students are enrolled in Database Systems in Fall 2024?"

# 5. See the full execution trace
python -m university_qa.cli -t "Which teacher teaches the most courses?"

# 6. Interactive session
python -m university_qa.cli

# 7. Run the tests (offline — no API key needed)
pytest
```

### Configuration

The agent uses Claude (`claude-opus-4-8` by default) for NL→SQL and answer
synthesis, via the official `anthropic` SDK. Set `ANTHROPIC_API_KEY` — the CLI
exits with a clear error if it is missing. Pick a different model with
`UNIVERSITY_QA_MODEL=claude-sonnet-4-6`.

```bash
python -m university_qa.cli -t "Who is the top student by GPA in Computer Science?"
```

---

## What it does

The agent answers **complex** questions, including:


| Capability         | Example question                                                                            |
| ------------------ | ------------------------------------------------------------------------------------------- |
| Aggregations       | *"What is the average grade in CS101?"* → `3.45`                                            |
| Multi-table joins  | *"List all courses taught by Grace Hopper"*                                                 |
| Semester filters   | *"How many students are enrolled in Database Systems in Fall 2024?"* → `4`                  |
| Ranking / grouping | *"Which teacher teaches the most courses?"* → `Grace Hopper (4)`                            |
| Multi-step         | *"Who is the top student by GPA in the Computer Science department?"* → `Alice Smith (3.8)` |
| Ambiguous input    | *"What is the meaning of life?"* → asks for clarification                                   |


See `[docs/EXAMPLES.md](docs/EXAMPLES.md)` for the SQL behind each one.

---

## Architecture

Four layers, each with a single responsibility, wired together by the agent:

```
            ┌─────────────────────────────────────────────────────────┐
            │                      UniversityQAAgent                    │
            │                  (agent/  — LangGraph)                    │
            └───────────────┬───────────────────────┬──────────────────┘
                            │ uses                   │ uses
              ┌─────────────▼──────────┐   ┌─────────▼───────────┐
              │     LLM boundary        │   │    Database          │
              │     (llm/)              │   │    (db/)             │
              │  ┌───────────────────┐  │   │  run_query()         │
              │  │ AnthropicLLM      │  │   │  schema_description()│  ← introspected
              │  │ (Claude)          │  │   │  (SQLite, read-only)│
              │  └───────────────────┘  │   └──────────────────────┘
              │   prompts.py (isolated) │
              └─────────────┬───────────┘
                            │ records to
                  ┌─────────▼──────────┐
                  │   Tracer (tracing/)│   ← one Span per node
                  └────────────────────┘
```

- `**db/**` — owns the connection, executes read-only queries, and *introspects*
the schema at runtime. The agent never hard-codes table names.
- `**llm/`** — a tiny `LLMClient` interface with the real Claude backend
(`AnthropicLLM`) plus the prompt templates, kept separate.
- `**agent/`** — the LangGraph state machine: nodes, routing, and the facade.
- `**tracing/*`* — a custom tracer that records every node and renders the run.

---

## The LangGraph agent

The agent is a `StateGraph`. Each node does one thing and returns a state
update; conditional edges route on a `status` field. The two edges back to
`generate_sql` are the **self-correction loop**.

```
START
  │
  ▼
generate_sql ──clarify──────────────────────────► END      (ambiguous question)
  │  │ fail
  │  └──────────────────────────► handle_failure ► END
  ▼
validate_sql ──retry──► generate_sql                       (SQL unsafe → feedback)
  │  │ fail ───────────► handle_failure
  ▼
execute_sql ──retry───► generate_sql                       (DB error → feedback)
  │  │ fail ───────────► handle_failure
  ▼
inspect_results ──────► synthesize_answer ► END
```


| Node                | Responsibility                                                 |
| ------------------- | -------------------------------------------------------------- |
| `generate_sql`      | NL → SQL via the LLM (with error feedback on retries).         |
| `validate_sql`      | Safety guardrail: allow exactly one read-only `SELECT`/`WITH`. |
| `execute_sql`       | Run the query; normalize DB errors.                            |
| `inspect_results`   | Detect empty / NULL-aggregate results and annotate them.       |
| `synthesize_answer` | Results → concise human-readable answer.                       |
| `handle_failure`    | Graceful, honest failure message when retries are exhausted.   |


Dependencies (`llm`, `db`, introspected `schema`) are injected once when the
graph is built; the per-run `Tracer` is passed via LangGraph's
`config["configurable"]`, so the nodes stay decoupled and unit-testable.

---

## Tracing & observability

Every run produces a `Tracer` with one `Span` per node, capturing inputs,
outputs (SQL, row counts, the result table), timing, and errors. It renders the
full required path — **User Input → LangGraph Nodes → SQL → DB Results → Final
Answer** — and also exports to JSON (`result.tracer.to_json()`).

```bash
python -m university_qa.cli -t "What is the average grade in CS101?"
```

See `[docs/TRACES.md](docs/TRACES.md)` for fully annotated traces, including a
self-correction run.

---

## Debugging & error handling

The system detects and recovers from the failure modes the assignment calls out:

- **Incorrect SQL generation** → caught by `validate_sql` (unsafe SQL) or
`execute_sql` (syntax/unknown-column errors). The error is written into
`feedback` and the model retries, bounded by `max_attempts` (default 3).
- **Empty / inconsistent results** → `inspect_results` flags zero rows and NULL
aggregates so the answer is honest ("No matching records were found.") instead
of hallucinated.
- **Ambiguous questions** → the LLM returns `needs_clarification` and the agent
asks the user instead of guessing.
- **LLM/refusal/network errors** → surfaced as a clean failure message, never a
crash.

Because the whole path is in the trace, you debug by reading it top-to-bottom:
the exact SQL, the exact DB error, the feedback handed back, and the retry.

---

## Database-agnostic design

The agent's core logic does **not** depend on this particular schema:

- `Database` is a 3-method `Protocol` (`run_query`, `schema_description`,
`table_names`). Targeting Postgres = implement it for that engine; the agent
is unchanged.
- The schema is **introspected at runtime** (`CREATE TABLE` statements + foreign
keys) and injected into the prompt — no table names are hard-coded in the
agent or the real LLM.
- No component hard-codes table or column names: `AnthropicLLM` only ever sees
the introspected schema string, injected into the prompt at runtime.

See `[docs/DESIGN.md](docs/DESIGN.md#adapting-to-a-different-database)` for the
step-by-step "point it at another database" guide.

---

## Project layout

```
src/university_qa/
├── db/
│   ├── schema.sql          # SQL schema (teachers, students, courses, …)
│   ├── seed.sql            # deterministic seed data
│   └── database.py         # Database protocol + SQLiteDatabase + introspection
├── llm/
│   ├── base.py             # LLMClient interface + SQLGeneration type
│   ├── prompts.py          # prompt templates + structured-output schema (isolated)
│   └── anthropic_llm.py    # real Claude backend (official anthropic SDK)
├── agent/
│   ├── state.py            # LangGraph state + status constants
│   ├── nodes.py            # one function per node + routing + SQL guardrail
│   ├── graph.py            # builds the StateGraph
│   └── agent.py            # UniversityQAAgent facade + AgentResult
├── tracing/tracer.py       # custom tracing system
└── cli.py                  # command-line interface

tests/                      # database, e2e, tracing, Claude-path
scripts/demo.py             # end-to-end walkthrough
docs/                       # DESIGN, EXAMPLES, TRACES, PRODUCTION
```

---

## Tests

```bash
pytest            # 63 tests, runs fully offline, < 1s
```

Coverage maps to the assignment's required areas:

- **Database queries & joins** — `tests/test_database.py`
- **End-to-end agent behavior** — `tests/test_agent_e2e.py` (happy path,
self-correction, guardrail, empty results, clarification, trace contents)
- **Tracing & the safety validator** — `tests/test_tracing.py`
- **Real Claude path (mocked SDK)** — `tests/test_anthropic_llm.py`

---

## Where each requirement lives


| Assignment requirement         | Where                                               |
| ------------------------------ | --------------------------------------------------- |
| 1. Database design + seed data | `src/university_qa/db/schema.sql`, `seed.sql`       |
| 2. LangGraph QA agent          | `src/university_qa/agent/` (graph, nodes, state)    |
| 3. DB-agnostic design          | `db/database.py` (Protocol + introspection), `llm/` |
| 4. Tracing / observability     | `src/university_qa/tracing/`, `--trace` flag        |
| 5. Debugging & error handling  | `agent/nodes.py` (validate/retry/inspect/fail)      |
| 6. Unit tests                  | `tests/`                                            |
| 7. Code quality / clear layers | the `db` / `llm` / `agent` / `tracing` split        |
| 8. Production considerations   | `[docs/PRODUCTION.md](docs/PRODUCTION.md)`          |


---

## Further docs

- `[docs/DESIGN.md](docs/DESIGN.md)` — design decisions, schema rationale, how to adapt to another DB.
- `[docs/EXAMPLES.md](docs/EXAMPLES.md)` — example questions, their SQL, and outputs.
- `[docs/TRACES.md](docs/TRACES.md)` — annotated execution traces (normal + self-correction).
- `[docs/PRODUCTION.md](docs/PRODUCTION.md)` — reliability, scalability, monitoring, security, deployment.

