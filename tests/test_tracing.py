"""Tests for the tracing layer and the SQL-safety validator."""

from __future__ import annotations

import pytest

from university_qa.agent.nodes import AgentNodes
from university_qa.tracing import Tracer


# -- Tracer -------------------------------------------------------------------
def test_span_records_outputs_and_timing():
    tracer = Tracer()
    tracer.start_run("a question")
    with tracer.span("node_a", {"x": 1}) as span:
        span.log(y=2)
    assert len(tracer.spans) == 1
    s = tracer.spans[0]
    assert s.name == "node_a"
    assert s.inputs == {"x": 1}
    assert s.outputs == {"y": 2}
    assert s.error is None
    assert s.duration_ms >= 0.0


def test_span_records_errors_and_reraises():
    tracer = Tracer()
    with pytest.raises(ValueError):
        with tracer.span("boom"):
            raise ValueError("kaboom")
    assert tracer.spans[0].error is not None
    assert "kaboom" in tracer.spans[0].error


def test_to_dict_and_json_roundtrip():
    tracer = Tracer()
    tracer.start_run("q")
    with tracer.span("n") as span:
        span.log(value="v")
    tracer.finish("the answer")

    d = tracer.to_dict()
    assert d["question"] == "q"
    assert d["final_answer"] == "the answer"
    assert d["spans"][0]["name"] == "n"
    # JSON export must not raise even with non-serializable span values.
    assert "the answer" in tracer.to_json()


def test_render_contains_node_path_and_answer():
    tracer = Tracer()
    tracer.start_run("q")
    with tracer.span("generate_sql") as span:
        span.log(sql="SELECT 1")
    tracer.finish("done")
    rendered = tracer.render()
    assert "generate_sql" in rendered
    assert "SELECT 1" in rendered
    assert "Final answer: done" in rendered


# -- SQL validator (safety guardrail) -----------------------------------------
@pytest.mark.parametrize(
    "sql, ok",
    [
        ("SELECT * FROM students", True),
        ("  select name from teachers  ", True),
        ("WITH x AS (SELECT 1) SELECT * FROM x", True),
        ("SELECT * FROM students;", True),          # single trailing ; allowed
        ("DROP TABLE students", False),
        ("DELETE FROM students", False),
        ("INSERT INTO students VALUES (1)", False),
        ("UPDATE students SET name='x'", False),
        ("SELECT 1; DROP TABLE students", False),   # multiple statements
        ("", False),
        ("PRAGMA table_info(students)", False),
        ("REPLACE INTO students VALUES (1)", False),  # write disguised as REPLACE
        # --- the following are VALID and must NOT be false-positives ---
        ("SELECT code FROM courses WHERE title = 'Database Update'", True),  # keyword in literal
        ("SELECT name FROM students WHERE name = 'a;b'", True),              # ';' in literal
        ("SELECT REPLACE(name, 'a', 'b') FROM students", True),             # read-only function
        ("-- a leading comment\nSELECT 1", True),                           # leading comment
        ("/* block */ WITH x AS (SELECT 1) SELECT * FROM x", True),         # leading block comment
    ],
)
def test_validate_guardrail(sql, ok):
    valid, reason = AgentNodes._validate(sql)
    assert valid is ok, reason
