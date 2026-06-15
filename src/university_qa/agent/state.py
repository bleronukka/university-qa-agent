"""The LangGraph state object and the status values that drive routing.

The state is the single data structure threaded through every node. Each node
returns a partial dict that LangGraph merges into the state. Keeping the state
small and explicit is what makes a run easy to read in the trace.
"""

from __future__ import annotations

from typing import TypedDict

from ..db import QueryResult


class AgentState(TypedDict, total=False):
    # Inputs
    question: str
    max_attempts: int

    # Working values produced by the nodes
    sql: str | None
    reasoning: str
    results: QueryResult | None
    note: str | None         # result-quality note (e.g. "no rows")
    feedback: str | None     # error fed back to the LLM for self-correction
    attempts: int            # how many times we've generated SQL so far

    # Outputs
    answer: str | None
    error: str | None
    status: str              # see the STATUS_* constants below


# Status values. Nodes set these; the routing functions map them to edges.
STATUS_GENERATED = "sql_generated"
STATUS_CLARIFICATION = "needs_clarification"
STATUS_VALIDATED = "sql_validated"
STATUS_INVALID = "sql_invalid"        # retryable
STATUS_EXECUTED = "executed"
STATUS_DB_ERROR = "db_error"          # retryable
STATUS_INSPECTED = "results_inspected"
STATUS_ANSWERED = "answered"
STATUS_FAILED = "failed"              # terminal failure


def make_initial_state(question: str, max_attempts: int = 3) -> AgentState:
    return AgentState(
        question=question,
        max_attempts=max_attempts,
        attempts=0,
        sql=None,
        reasoning="",
        results=None,
        note=None,
        feedback=None,
        answer=None,
        error=None,
        status="start",
    )
