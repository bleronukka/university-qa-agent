# Execution traces

Every `agent.ask(...)` produces a trace covering the full required path:

```
User Input → LangGraph Nodes → SQL → DB Results → Final Answer
```

Reproduce these with `python -m university_qa.cli -t "<question>"` (with
`ANTHROPIC_API_KEY` set), or get the machine-readable form with
`result.tracer.to_json()`. The exact SQL and wording are model-generated and may
vary slightly run to run; the structure is stable.

---

## 1. A normal run

Question: **"What is the average grade in CS101?"**

```
════════════════════════════════════════════════════════════════════════
EXECUTION TRACE
════════════════════════════════════════════════════════════════════════
User input : What is the average grade in CS101?

LangGraph node path:
  generate_sql → validate_sql → execute_sql → inspect_results → synthesize_answer

[1] generate_sql  (0.0 ms)
      in  question: What is the average grade in CS101?
      in  attempt: 1
      out sql:
        SELECT ROUND(AVG(gs.grade_points), 2) AS average_grade
          FROM enrollments e
          JOIN course_offerings co ON e.offering_id = co.offering_id
          JOIN courses c ON co.course_id = c.course_id
          JOIN grade_scale gs ON e.grade = gs.grade
          WHERE c.code = 'CS101'
      out reasoning: Average grade_points across all CS101 enrollments.
      out needs_clarification: false
      out llm: {"backend": "anthropic", "model": "claude-opus-4-8", "usage": {"input_tokens": 412, "output_tokens": 87}}

[2] validate_sql  (0.0 ms)
      in  sql: <the SQL above>
      out valid: true
      out reason: ok

[3] execute_sql  (0.1 ms)
      in  sql: <the SQL above>
      out rows: 1
      out columns: ["average_grade"]
      out result:
        average_grade
        ---
        3.45

[4] inspect_results  (0.0 ms)
      out empty: false
      out rows: 1

[5] synthesize_answer  (0.0 ms)
      in  sql: <the SQL above>
      out answer: Average grade: 3.45.

Final answer: Average grade: 3.45.
Total time : 3.0 ms
════════════════════════════════════════════════════════════════════════
```

**Reading it:**
- **[1] generate_sql** — the NL→SQL step. `attempt: 1`, the chosen SQL, the
  model's reasoning, and the `llm` metadata (backend, model id, and token usage).
- **[2] validate_sql** — the safety guardrail confirms it is a single read-only
  `SELECT` (`valid: true`).
- **[3] execute_sql** — the query runs; the trace shows the **DB results** as a
  small table (`3.45`).
- **[4] inspect_results** — no empty/NULL issue to flag.
- **[5] synthesize_answer** — results become the final human answer.

(`<the SQL above>` is shown verbatim in the real output; abbreviated here for
brevity.)

---

## 2. A self-correcting run

This is the key debuggability story. The first generated query is wrong (it
references a table that doesn't exist). The agent catches the database error,
feeds it back to the model, and the second attempt succeeds. You can read the
entire recovery in the trace.

Question: **"list all teachers"** — a representative self-correction trace: the
first attempt fails and is recovered. This exact path is exercised in
`tests/test_agent_e2e.py`.

```
════════════════════════════════════════════════════════════════════════
EXECUTION TRACE
════════════════════════════════════════════════════════════════════════
User input : list all teachers

LangGraph node path:
  generate_sql → validate_sql → execute_sql → generate_sql → validate_sql → execute_sql → inspect_results → synthesize_answer

[1] generate_sql  (0.0 ms)
      in  question: list all teachers
      in  attempt: 1
      out sql: SELECT name FROM nonexistent
      out reasoning: bad guess
      out needs_clarification: false

[2] validate_sql  (0.0 ms)
      in  sql: SELECT name FROM nonexistent
      out valid: true
      out reason: ok

[3] execute_sql  (0.0 ms)
      in  sql: SELECT name FROM nonexistent
      out error: no such table: nonexistent

[4] generate_sql  (0.0 ms)
      in  question: list all teachers
      in  attempt: 2
      in  feedback:
        The previous SQL failed to execute. Database error:
        no such table: nonexistent
        Failing SQL:
        SELECT name FROM nonexistent
      out sql: SELECT name, department FROM teachers ORDER BY name
      out reasoning: corrected query
      out needs_clarification: false

[5] validate_sql  (0.0 ms)
      in  sql: SELECT name, department FROM teachers ORDER BY name
      out valid: true
      out reason: ok

[6] execute_sql  (0.0 ms)
      in  sql: SELECT name, department FROM teachers ORDER BY name
      out rows: 5
      out columns: ["name", "department"]
      out result:
        name | department
        --- | ---
        Ada Lovelace | Mathematics
        Alan Turing | Computer Science
        Carl Gauss | Mathematics
        Grace Hopper | Computer Science
        Niels Bohr | Physics

[7] inspect_results  (0.0 ms)
      out empty: false
      out rows: 5

[8] synthesize_answer  (0.0 ms)
      out answer: Found 5 rows: Ada Lovelace, Mathematics; Alan Turing, Computer Science; ...

Final answer: Found 5 rows: ...
Total time : 1.6 ms
════════════════════════════════════════════════════════════════════════
```

**Reading it:**
- The node path itself shows the loop: `generate_sql` and `execute_sql` each
  appear twice.
- **[3]** records the exact DB error (`no such table: nonexistent`).
- **[4]** shows that error fed back to the model as `feedback`, and the
  corrected SQL it produced as a result.
- From there the run proceeds normally to a correct answer.

The retry is bounded by `max_attempts` (default 3). If every attempt fails, the
run ends in a `handle_failure` node with an honest message — also visible in the
trace.

---

## How to debug with traces

1. **Wrong answer?** Read `generate_sql` → is the SQL what you'd write? If not,
   it's a prompt/model issue.
2. **No answer / failure?** Find the `execute_sql` span with an `error`, or the
   `validate_sql` span with `valid: false`, and read the `feedback` passed to
   the next `generate_sql`.
3. **Empty/odd answer?** Check `inspect_results` for the `empty`/`note` flags.
4. **Programmatic analysis?** Use `result.tracer.to_dict()` / `.to_json()` to
   assert on spans in tests or ship them to a log aggregator.
