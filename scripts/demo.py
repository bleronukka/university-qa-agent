#!/usr/bin/env python3
"""End-to-end demo. Runs a set of representative questions through the
Claude-backed agent and prints the answers plus one full execution trace.

Requires an Anthropic API key::

    ANTHROPIC_API_KEY=sk-... python scripts/demo.py

Optionally set UNIVERSITY_QA_MODEL to pick a model (e.g. claude-sonnet-4-6).
"""

from __future__ import annotations

import sys
from pathlib import Path

# Allow running straight from a checkout without `pip install`.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

try:  # optional: load .env if python-dotenv is installed
    from dotenv import load_dotenv

    load_dotenv()
except Exception:  # pragma: no cover
    pass

from university_qa import SQLiteDatabase, UniversityQAAgent, build_llm  # noqa: E402
from university_qa.llm import LLMClient, SQLGeneration  # noqa: E402

QUESTIONS = [
    "What is the average grade in CS101?",
    "How many students are enrolled in Database Systems in Fall 2024?",
    "Which teacher teaches the most courses?",
    "List all courses taught by Grace Hopper",
    "What is Alice Smith's GPA?",
    "Who is the top student by GPA in the Computer Science department?",
    "How many students are there?",
    "What is the meaning of life?",  # ambiguous / unanswerable -> clarification
]


class _FailFirstLLM:
    """Wraps a real LLM but sabotages the *first* ``generate_sql`` call.

    The first attempt returns a query against a non-existent table, so
    ``execute_sql`` raises a DB error and the agent's self-correction loop
    kicks in. On the retry the error is fed back to the *real* model, which
    produces a correct query. This demonstrates the loop end-to-end on the
    real backend -- the recovery is genuinely the model using the feedback,
    not a canned response. Used only by the demo to force a retry, since a
    capable model rarely fails on the first try for these clean questions.
    """

    def __init__(self, inner: LLMClient) -> None:
        self._inner = inner
        self.name = f"{inner.name} (fail-first demo wrapper)"
        self._sabotaged = False

    def generate_sql(
        self, question: str, schema: str, feedback: str | None = None
    ) -> SQLGeneration:
        if not self._sabotaged and feedback is None:
            self._sabotaged = True
            return SQLGeneration(
                # `enrollment_records` does not exist (the real table is
                # `enrollments`) -> execute_sql fails -> self-correction.
                sql="SELECT AVG(grade_points) AS avg_grade FROM enrollment_records",
                reasoning="(demo) deliberately broken first attempt to force a retry",
            )
        return self._inner.generate_sql(question, schema, feedback)

    def synthesize_answer(self, question, sql, result, note=None):  # noqa: ANN001
        return self._inner.synthesize_answer(question, sql, result, note)


def banner(text: str) -> None:
    print("\n" + "#" * 72)
    print(f"# {text}")
    print("#" * 72)


def main() -> None:
    try:
        llm = build_llm()  # Claude; raises a clear error if ANTHROPIC_API_KEY is unset
    except RuntimeError as exc:
        print(f"\n{exc}\n", file=sys.stderr)
        raise SystemExit(1)

    db = SQLiteDatabase.create_seeded()
    agent = UniversityQAAgent(db, llm)

    banner(f"University QA Agent  (LLM backend: {llm.name})")
    print("\nIntrospected schema the agent sees:\n")
    print(agent.db.schema_description())

    banner("Example questions and answers")
    for question in QUESTIONS:
        result = agent.ask(question)
        print(f"\nQ: {question}")
        if result.sql:
            print(f"   SQL    : {result.sql.splitlines()[0]} ...")
        print(f"   Answer : {result.answer}")
        print(f"   Status : {result.status}  (attempts: {result.attempts})")

    banner("Full execution trace for one question")
    print(agent.ask("What is the average grade in CS101?").render_trace())

    banner("Self-correction in action (forced retry on the real backend)")
    print(
        "\nThe first SQL attempt is deliberately broken (it hits a non-existent\n"
        "table), so execute_sql fails and the agent feeds the error back to the\n"
        "real model, which recovers on attempt 2. Watch generate_sql appear twice.\n"
    )
    sc_agent = UniversityQAAgent(db, _FailFirstLLM(llm))
    sc_result = sc_agent.ask("What is the average grade in CS101?")
    print(sc_result.render_trace())
    print(
        f"\n=> recovered after {sc_result.attempts} attempts; "
        f"status: {sc_result.status}"
    )

    print(
        "\nNote: the deterministic version of this loop is also exercised offline "
        "in tests/test_agent_e2e.py and illustrated in docs/TRACES.md."
    )


if __name__ == "__main__":
    main()
