"""End-to-end tests for the LangGraph agent: full runs, the self-correction
loop, the validation guardrail, empty-result handling, clarification, and the
contents of the trace.

These run offline: ``ScriptedLLM`` (see conftest) supplies the SQL that the LLM
would otherwise generate, so the agent's control flow is exercised
deterministically. The real Claude path is covered in test_anthropic_llm.py.
"""

from __future__ import annotations

import pytest
from conftest import ScriptedLLM

from university_qa import SQLiteDatabase, UniversityQAAgent
from university_qa.agent.state import (
    STATUS_ANSWERED,
    STATUS_CLARIFICATION,
    STATUS_FAILED,
)
from university_qa.llm import SQLGeneration

# Canned queries the happy-path tests would otherwise get from the model. Each
# is asserted (in test_database.py) to execute to the expected value, so using
# them here keeps these tests end-to-end honest, not just "the stub agreed".
SQL_AVG_CS101 = (
    "SELECT ROUND(AVG(gs.grade_points), 2) AS average_grade\n"
    "  FROM enrollments e\n"
    "  JOIN course_offerings co ON e.offering_id = co.offering_id\n"
    "  JOIN courses c ON co.course_id = c.course_id\n"
    "  JOIN grade_scale gs ON e.grade = gs.grade\n"
    "  WHERE c.code = 'CS101'"
)
SQL_DBSYS_FALL2024 = (
    "SELECT COUNT(DISTINCT e.student_id) AS student_count\n"
    "  FROM enrollments e\n"
    "  JOIN course_offerings co ON e.offering_id = co.offering_id\n"
    "  JOIN courses c ON co.course_id = c.course_id\n"
    "  WHERE c.title = 'Database Systems'\n"
    "    AND co.semester = 'Fall' AND co.year = 2024"
)
SQL_TEACHER_MOST = (
    "SELECT t.name AS teacher, COUNT(*) AS offerings_taught\n"
    "  FROM course_offerings co\n"
    "  JOIN teachers t ON co.teacher_id = t.teacher_id\n"
    "  GROUP BY t.teacher_id, t.name\n"
    "  ORDER BY offerings_taught DESC\n"
    "  LIMIT 1"
)
SQL_ALICE_GPA = (
    "SELECT ROUND(AVG(gs.grade_points), 2) AS gpa\n"
    "  FROM students s\n"
    "  JOIN enrollments e ON e.student_id = s.student_id\n"
    "  JOIN grade_scale gs ON e.grade = gs.grade\n"
    "  WHERE s.name = 'Alice Smith'"
)
SQL_TOP_CS_STUDENT = (
    "SELECT s.name, ROUND(AVG(gs.grade_points), 2) AS gpa\n"
    "  FROM students s\n"
    "  JOIN enrollments e ON e.student_id = s.student_id\n"
    "  JOIN grade_scale gs ON e.grade = gs.grade\n"
    "  WHERE s.major = 'Computer Science'\n"
    "  GROUP BY s.student_id, s.name\n"
    "  ORDER BY gpa DESC\n"
    "  LIMIT 1"
)
SQL_COURSES_BY_HOPPER = (
    "SELECT DISTINCT c.code, c.title\n"
    "  FROM course_offerings co\n"
    "  JOIN courses c ON co.course_id = c.course_id\n"
    "  JOIN teachers t ON co.teacher_id = t.teacher_id\n"
    "  WHERE t.name = 'Grace Hopper'\n"
    "  ORDER BY c.code"
)
SQL_AVG_CS305 = SQL_AVG_CS101.replace("'CS101'", "'CS305'")
SQL_COUNT_STUDENTS = "SELECT COUNT(*) AS student_count FROM students"


def _agent(db: SQLiteDatabase, *sqls: str, max_attempts: int = 3) -> UniversityQAAgent:
    """Build an agent whose LLM yields the given SQL string(s) in order."""
    gens = [SQLGeneration(sql=sql, reasoning="scripted") for sql in sqls]
    return UniversityQAAgent(db, ScriptedLLM(gens), max_attempts=max_attempts)


# -- happy path ---------------------------------------------------------------
@pytest.mark.parametrize(
    "sql, expected_in_answer",
    [
        (SQL_AVG_CS101, "3.45"),
        (SQL_DBSYS_FALL2024, "4"),
        (SQL_TEACHER_MOST, "Grace Hopper"),
        (SQL_ALICE_GPA, "3.8"),
        (SQL_TOP_CS_STUDENT, "Alice Smith"),
    ],
)
def test_answers_are_correct(db, sql, expected_in_answer):
    result = _agent(db, sql).ask("a question")
    assert result.succeeded
    assert result.status == STATUS_ANSWERED
    assert result.attempts == 1
    assert expected_in_answer in result.answer
    assert result.results is not None  # the QueryResult is surfaced too


def test_clarification_path(db):
    llm = ScriptedLLM(
        [
            SQLGeneration(
                sql=None,
                reasoning="ambiguous",
                needs_clarification=True,
                clarification="Could you rephrase that in terms of the schema?",
            )
        ]
    )
    result = UniversityQAAgent(db, llm).ask("What is the meaning of life?")
    assert result.needs_clarification
    assert result.status == STATUS_CLARIFICATION
    assert result.sql is None


# -- self-correction (the retry loop) -----------------------------------------
def test_self_correction_on_db_error(db: SQLiteDatabase):
    # First attempt references a missing table; second is valid.
    result = _agent(
        db,
        "SELECT * FROM does_not_exist",
        "SELECT COUNT(*) AS n FROM students",
    ).ask("how many students")
    assert result.succeeded
    assert result.attempts == 2
    assert result.sql == "SELECT COUNT(*) AS n FROM students"
    # The trace shows the loop: generate appears twice.
    node_path = [s.name for s in result.tracer.spans]
    assert node_path.count("generate_sql") == 2


def test_self_correction_feedback_reaches_the_model(db: SQLiteDatabase):
    # Prove the *content* of the error is fed back, not just that a retry happens.
    result = _agent(
        db,
        "SELECT * FROM does_not_exist",
        "SELECT COUNT(*) AS n FROM students",
    ).ask("how many students")
    generate_spans = [s for s in result.tracer.spans if s.name == "generate_sql"]
    # The second generation received feedback that names the actual DB error.
    feedback = generate_spans[1].inputs.get("feedback") or ""
    assert "does_not_exist" in feedback
    assert "no such table" in feedback


def test_self_correction_recovers_from_invalid_sql(db: SQLiteDatabase):
    # validate_sql rejects attempt 1; the agent retries and succeeds on attempt 2.
    result = _agent(
        db,
        "DROP TABLE students",
        "SELECT COUNT(*) AS n FROM students",
        max_attempts=2,
    ).ask("how many students")
    assert result.succeeded
    assert result.attempts == 2
    validate_spans = [s for s in result.tracer.spans if s.name == "validate_sql"]
    assert validate_spans[0].outputs["valid"] is False
    assert validate_spans[1].outputs["valid"] is True
    # The validation reason was fed back to the second generation.
    generate_spans = [s for s in result.tracer.spans if s.name == "generate_sql"]
    assert "validation" in (generate_spans[1].inputs.get("feedback") or "").lower()


def test_answer_falls_back_when_synthesis_raises(db: SQLiteDatabase):
    # If the LLM's answer step fails, the run still returns a sensible answer
    # built from the data, instead of crashing.
    class FlakyAnswerLLM(ScriptedLLM):
        def synthesize_answer(self, *args, **kwargs):
            raise RuntimeError("answer model unavailable")

    llm = FlakyAnswerLLM([SQLGeneration(sql=SQL_COUNT_STUDENTS, reasoning="count")])
    result = UniversityQAAgent(db, llm).ask("How many students are there?")
    assert result.succeeded
    assert "8" in result.answer  # _fallback_answer rendered the scalar
    synth = [s for s in result.tracer.spans if s.name == "synthesize_answer"][0]
    assert synth.outputs.get("error")  # the failure was recorded in the trace


def test_multi_row_answer_end_to_end(db: SQLiteDatabase):
    result = _agent(db, SQL_COURSES_BY_HOPPER).ask("List all courses taught by Grace Hopper")
    assert result.succeeded
    assert result.results.row_count == 4
    assert "Database Systems" in result.answer


def test_retry_exhaustion_fails_gracefully(db: SQLiteDatabase):
    result = _agent(
        db, *(["SELECT * FROM nope"] * 3), max_attempts=3
    ).ask("anything")
    assert result.failed
    assert result.status == STATUS_FAILED
    assert result.attempts == 3
    assert "couldn't answer" in result.answer.lower()


# -- validation guardrail -----------------------------------------------------
def test_dangerous_sql_is_blocked_and_not_executed(db: SQLiteDatabase):
    # If the model ever emits a destructive statement, validation must stop it
    # before execution -- and the data must remain intact.
    result = _agent(db, "DROP TABLE students", max_attempts=1).ask("delete everything")
    assert result.failed
    # The validate_sql span recorded the rejection...
    validate_spans = [s for s in result.tracer.spans if s.name == "validate_sql"]
    assert validate_spans and validate_spans[0].outputs["valid"] is False
    # ...and students still exist.
    assert db.run_query("SELECT COUNT(*) FROM students").rows[0][0] == 8


def test_multiple_statements_rejected(db: SQLiteDatabase):
    result = _agent(db, "SELECT 1; DROP TABLE students", max_attempts=1).ask("x")
    assert result.failed


# -- empty / inconsistent results ---------------------------------------------
def test_empty_results_are_handled(db: SQLiteDatabase):
    result = _agent(db, "SELECT name FROM students WHERE 1 = 0").ask("students named nobody")
    assert result.succeeded  # an empty result is a valid answer, not a failure
    assert "no matching records" in result.answer.lower()
    inspect = [s for s in result.tracer.spans if s.name == "inspect_results"][0]
    assert inspect.outputs["empty"] is True


def test_null_aggregate_is_handled(db: SQLiteDatabase):
    # Average grade for an in-progress course -> NULL aggregate.
    result = _agent(db, SQL_AVG_CS305).ask("What is the average grade in CS305?")
    assert result.succeeded
    assert "no matching records" in result.answer.lower()


# -- trace completeness -------------------------------------------------------
def test_trace_shows_full_path(db: SQLiteDatabase):
    result = _agent(db, SQL_AVG_CS101).ask("What is the average grade in CS101?")
    rendered = result.render_trace()
    # User input -> nodes -> SQL -> DB results -> final answer all present.
    assert "User input : What is the average grade in CS101?" in rendered
    assert "generate_sql" in rendered
    assert "execute_sql" in rendered
    assert "SELECT" in rendered            # the SQL
    assert "average_grade" in rendered     # the DB result column
    assert "Final answer: Average grade: 3.45." in rendered


def test_max_attempts_is_respected(db: SQLiteDatabase):
    result = _agent(
        db, *(["SELECT * FROM nope"] * 5), max_attempts=2
    ).ask("x")
    assert result.failed
    assert result.attempts == 2
