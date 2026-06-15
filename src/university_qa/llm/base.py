"""The LLM boundary.

The agent talks to *this* small interface, never to a vendor SDK directly.
That gives us three things the assignment asks for:

  * **Modularity / DB-agnosticism** -- the LLM receives the schema as a plain
    string argument, so it carries no knowledge of *which* schema it is using.
  * **Testability** -- the interface is tiny, so tests can drive the agent with a
    lightweight stand-in (see ``tests/conftest.py``) and exercise the real
    :class:`~university_qa.llm.anthropic_llm.AnthropicLLM` against a mock SDK
    client -- with no network or API key.
  * **Swappability** -- any client implementing this Protocol (a different model
    or provider) drops in without touching the agent.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from ..db import QueryResult


class LLMError(RuntimeError):
    """Raised when the model cannot produce a usable result (refusal, bad output)."""


@dataclass
class SQLGeneration:
    """The structured output of the NL->SQL step.

    Exactly one of these is meaningful:
      * ``sql`` set and ``needs_clarification`` False -> a query to run.
      * ``needs_clarification`` True -> the question was ambiguous/unanswerable
        and ``clarification`` explains what the user should provide.
    """

    sql: str | None
    reasoning: str = ""
    needs_clarification: bool = False
    clarification: str | None = None
    # Free-form diagnostics surfaced into the trace (model id, token usage, ...).
    meta: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class LLMClient(Protocol):
    """The two LLM-backed operations the agent needs."""

    #: Short identifier shown in traces, e.g. "anthropic".
    name: str

    def generate_sql(
        self, question: str, schema: str, feedback: str | None = None
    ) -> SQLGeneration:
        """Translate a natural-language question into SQL.

        ``feedback`` carries the error from a previous failed attempt so the
        model can self-correct on a retry.
        """
        ...

    def synthesize_answer(
        self,
        question: str,
        sql: str,
        result: QueryResult,
        note: str | None = None,
    ) -> str:
        """Turn query results into a concise, human-readable answer.

        ``note`` flags result-quality issues (e.g. "no rows") so the answer can
        address them honestly instead of inventing data.
        """
        ...
