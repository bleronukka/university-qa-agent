"""Shared pytest fixtures and a lightweight offline LLM stand-in.

The suite runs with no API key and no network: agent/graph behaviour is driven
by ``ScriptedLLM`` (canned SQL generations), and the real Claude path is covered
in ``test_anthropic_llm.py`` via a mock SDK client.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable

import pytest

from university_qa import QueryResult, SQLiteDatabase
from university_qa.llm import SQLGeneration


@pytest.fixture
def db() -> SQLiteDatabase:
    database = SQLiteDatabase.create_seeded()
    yield database
    database.close()


class ScriptedLLM:
    """Minimal offline ``LLMClient`` test double.

    ``generate_sql`` returns pre-baked :class:`SQLGeneration` objects in order,
    which is enough to drive every agent path deterministically: the happy path,
    the self-correction retry loop, the safety guardrail, and clarification.
    ``synthesize_answer`` renders results to a short, predictable string so tests
    can assert on the final answer text.
    """

    name = "scripted"

    def __init__(self, scripted: Iterable[SQLGeneration]) -> None:
        self._scripted: deque[SQLGeneration] = deque(scripted)

    def generate_sql(
        self, question: str, schema: str, feedback: str | None = None
    ) -> SQLGeneration:
        if not self._scripted:
            raise AssertionError("ScriptedLLM exhausted its scripted responses")
        return self._scripted.popleft()

    def synthesize_answer(
        self,
        question: str,
        sql: str,
        result: QueryResult,
        note: str | None = None,
    ) -> str:
        if result.is_empty:
            return "No matching records were found."
        # Single scalar result (the common aggregation case).
        if result.row_count == 1 and len(result.columns) == 1:
            value = result.rows[0][0]
            if value is None:
                return "No matching records were found."
            label = result.columns[0].replace("_", " ").capitalize()
            return f"{label}: {value}."
        # Single row, several columns.
        if result.row_count == 1:
            pairs = ", ".join(
                f"{col}={'NULL' if val is None else val}"
                for col, val in zip(result.columns, result.rows[0])
            )
            return f"Result: {pairs}."
        # Multiple rows.
        preview = "; ".join(
            ", ".join("NULL" if v is None else str(v) for v in row)
            for row in result.rows[:10]
        )
        suffix = "" if result.row_count <= 10 else " (showing first 10)"
        return f"Found {result.row_count} rows{suffix}: {preview}."
