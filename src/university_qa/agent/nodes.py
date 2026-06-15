"""The LangGraph nodes and the routing functions between them.

Graph shape (see graph.py for the wiring):

    START
      │
      ▼
    generate_sql ──clarify──────────────► END
      │  │ fail
      │  └───────────────► handle_failure ► END
      ▼
    validate_sql ──retry──► generate_sql
      │  │ fail ──────────► handle_failure
      ▼
    execute_sql ──retry───► generate_sql
      │  │ fail ──────────► handle_failure
      ▼
    inspect_results ─────► synthesize_answer ► END

The retry edges (validate/execute → generate_sql) implement self-correction:
the failing SQL and its error are written into ``feedback`` and handed back to
the model on the next attempt, bounded by ``max_attempts``.
"""

from __future__ import annotations

import re
from typing import Any

from langchain_core.runnables import RunnableConfig

from ..db import Database, QueryExecutionError, QueryResult
from ..llm.base import LLMClient
from ..tracing import get_tracer
from .state import (
    STATUS_ANSWERED,
    STATUS_CLARIFICATION,
    STATUS_DB_ERROR,
    STATUS_EXECUTED,
    STATUS_FAILED,
    STATUS_GENERATED,
    STATUS_INSPECTED,
    STATUS_INVALID,
    STATUS_VALIDATED,
    AgentState,
)

# Write/DDL keywords that must never appear as a statement in a generated query
# (defense in depth -- the database connection is also read-only via a SQLite
# authorizer). `replace` is intentionally NOT listed: REPLACE() is a read-only
# scalar function; the dangerous `REPLACE INTO` form is already rejected because
# the statement does not start with SELECT/WITH.
_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|drop|alter|create|attach|detach|"
    r"pragma|vacuum|reindex|truncate|grant|revoke)\b",
    re.IGNORECASE,
)

# String literals and comments, stripped before structural validation so a
# keyword or ';' inside a string literal can't cause a false rejection.
_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
_LINE_COMMENT = re.compile(r"--[^\n]*")
_SINGLE_QUOTED = re.compile(r"'(?:[^']|'')*'")
_DOUBLE_QUOTED = re.compile(r'"(?:[^"]|"")*"')


class AgentNodes:
    """Bundles the agent's dependencies and exposes one callable per node.

    Dependencies (llm, db, schema) are injected once at construction; the
    per-run tracer arrives through LangGraph's ``config``. This keeps the nodes
    pure-ish and trivially unit-testable.
    """

    def __init__(
        self,
        llm: LLMClient,
        db: Database,
        schema: str,
        max_attempts: int = 3,
    ) -> None:
        self.llm = llm
        self.db = db
        self.schema = schema
        self.max_attempts = max_attempts

    # === Nodes ===============================================================
    def generate_sql(self, state: AgentState, config: RunnableConfig) -> dict[str, Any]:
        tracer = get_tracer(config)
        attempt = state.get("attempts", 0) + 1
        with tracer.span(
            "generate_sql",
            {"question": state["question"], "attempt": attempt,
             "feedback": state.get("feedback")},
        ) as span:
            try:
                gen = self.llm.generate_sql(
                    state["question"], self.schema, state.get("feedback")
                )
            except Exception as exc:  # LLM/network failure -> terminal, not retryable
                span.log(error=repr(exc))
                return {
                    "attempts": attempt,
                    "status": STATUS_FAILED,
                    "error": f"LLM error during SQL generation: {exc}",
                }

            span.log(
                sql=gen.sql,
                reasoning=gen.reasoning,
                needs_clarification=gen.needs_clarification,
            )
            if gen.meta:
                span.log(llm=gen.meta)

            update: dict[str, Any] = {
                "attempts": attempt,
                "reasoning": gen.reasoning,
                "feedback": None,  # consumed; clear so it isn't reused
            }
            if gen.needs_clarification or not gen.sql:
                update["answer"] = (
                    gen.clarification
                    or "I need more information to answer that question."
                )
                update["status"] = STATUS_CLARIFICATION
                # Clear any working values from earlier attempts so a stale SQL
                # / result from a prior try doesn't leak into the final result.
                update["sql"] = None
                update["results"] = None
                update["note"] = None
            else:
                update["sql"] = gen.sql
                update["status"] = STATUS_GENERATED
            return update

    def validate_sql(self, state: AgentState, config: RunnableConfig) -> dict[str, Any]:
        tracer = get_tracer(config)
        sql = state.get("sql") or ""
        with tracer.span("validate_sql", {"sql": sql}) as span:
            ok, reason = self._validate(sql)
            span.log(valid=ok, reason=reason)
            if ok:
                return {"status": STATUS_VALIDATED}
            max_attempts = state.get("max_attempts") or self.max_attempts
            if state.get("attempts", 0) >= max_attempts:
                return {
                    "status": STATUS_FAILED,
                    "error": f"Generated SQL failed validation: {reason}",
                }
            return {
                "status": STATUS_INVALID,
                "feedback": (
                    f"The previous SQL was rejected by a safety/validation check: "
                    f"{reason}.\nRejected SQL:\n{sql}"
                ),
            }

    def execute_sql(self, state: AgentState, config: RunnableConfig) -> dict[str, Any]:
        tracer = get_tracer(config)
        sql = state["sql"]
        with tracer.span("execute_sql", {"sql": sql}) as span:
            try:
                result: QueryResult = self.db.run_query(sql)
            except QueryExecutionError as exc:
                span.log(error=str(exc))
                max_attempts = state.get("max_attempts") or self.max_attempts
                if state.get("attempts", 0) >= max_attempts:
                    return {
                        "status": STATUS_FAILED,
                        "error": f"Query execution failed: {exc}",
                    }
                return {
                    "status": STATUS_DB_ERROR,
                    "feedback": (
                        f"The previous SQL failed to execute. Database error:\n"
                        f"{exc}\nFailing SQL:\n{sql}"
                    ),
                }
            span.log(
                rows=result.row_count,
                columns=result.columns,
                result=result.to_markdown(),
            )
            return {"status": STATUS_EXECUTED, "results": result}

    def inspect_results(self, state: AgentState, config: RunnableConfig) -> dict[str, Any]:
        """Detect empty / inconsistent results and annotate for the answer step."""
        tracer = get_tracer(config)
        with tracer.span("inspect_results") as span:
            result: QueryResult = state["results"]
            note: str | None = None
            if result.is_empty:
                note = "The query returned no rows."
            elif (
                result.row_count == 1
                and len(result.columns) == 1
                and result.rows[0][0] is None
            ):
                # e.g. AVG over zero graded rows -> NULL
                note = "The aggregate value is NULL (no graded records matched)."
            span.log(empty=result.is_empty, rows=result.row_count, note=note)
            return {"status": STATUS_INSPECTED, "note": note}

    def synthesize_answer(self, state: AgentState, config: RunnableConfig) -> dict[str, Any]:
        tracer = get_tracer(config)
        with tracer.span("synthesize_answer", {"sql": state.get("sql")}) as span:
            result: QueryResult = state["results"]
            try:
                answer = self.llm.synthesize_answer(
                    state["question"], state["sql"], result, state.get("note")
                )
            except Exception as exc:  # never fail the run just because phrasing failed
                span.log(error=repr(exc))
                answer = self._fallback_answer(result, state.get("note"))
            span.log(answer=answer)
            return {"status": STATUS_ANSWERED, "answer": answer}

    def handle_failure(self, state: AgentState, config: RunnableConfig) -> dict[str, Any]:
        """Terminal node: produce a graceful, honest failure message."""
        tracer = get_tracer(config)
        with tracer.span("handle_failure") as span:
            error = state.get("error") or "Unknown error."
            attempts = state.get("attempts", 0)
            span.log(error=error, attempts=attempts)
            message = (
                f"Sorry, I couldn't answer that after {attempts} attempt(s). "
                f"Reason: {error}"
            )
            return {"status": STATUS_FAILED, "answer": message}

    # === Routing =============================================================
    def route_after_generate(self, state: AgentState) -> str:
        status = state["status"]
        if status == STATUS_CLARIFICATION:
            return "clarify"
        if status == STATUS_FAILED:
            return "fail"
        return "validate"

    def route_after_validate(self, state: AgentState) -> str:
        status = state["status"]
        if status == STATUS_VALIDATED:
            return "execute"
        if status == STATUS_FAILED:
            return "fail"
        return "retry"

    def route_after_execute(self, state: AgentState) -> str:
        status = state["status"]
        if status == STATUS_EXECUTED:
            return "inspect"
        if status == STATUS_FAILED:
            return "fail"
        return "retry"

    # === Helpers =============================================================
    @staticmethod
    def _strip_literals_and_comments(sql: str) -> str:
        """Blank out string literals and comments, preserving SQL structure.

        This is what lets the structural checks below run on real SQL: a query
        like ``WHERE title = 'Database Update; v2'`` keeps its shape but its
        literal no longer contributes a stray ``;`` or ``update`` keyword.
        """
        s = _BLOCK_COMMENT.sub(" ", sql)
        s = _LINE_COMMENT.sub(" ", s)
        s = _SINGLE_QUOTED.sub("''", s)
        s = _DOUBLE_QUOTED.sub('""', s)
        return s

    @staticmethod
    def _validate(sql: str) -> tuple[bool, str]:
        """Guardrail: allow exactly one read-only SELECT/WITH statement.

        Checks run on a copy with string literals and comments stripped, so the
        guardrail never rejects a legitimate query just because a literal
        happens to contain a keyword or a semicolon.
        """
        if not sql.strip():
            return False, "empty SQL"
        structural = AgentNodes._strip_literals_and_comments(sql).strip()
        if not structural:
            return False, "no executable SQL (only comments?)"
        core = structural[:-1].strip() if structural.endswith(";") else structural
        if ";" in core:
            return False, "multiple statements are not allowed"
        low = core.lower()
        if not (low.startswith("select") or low.startswith("with")):
            return False, "only SELECT / WITH queries are allowed"
        match = _FORBIDDEN.search(core)
        if match:
            return False, f"forbidden keyword '{match.group(1).lower()}'"
        return True, "ok"

    @staticmethod
    def _fallback_answer(result: QueryResult, note: str | None) -> str:
        if result.is_empty:
            return "No matching records were found."
        if result.row_count == 1 and len(result.columns) == 1:
            value = result.rows[0][0]
            if value is None:
                return "No matching records were found."
            return f"{result.columns[0].replace('_', ' ').capitalize()}: {value}."
        return f"The query returned {result.row_count} row(s)."
