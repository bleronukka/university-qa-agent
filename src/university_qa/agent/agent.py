"""The public agent facade: ``UniversityQAAgent`` and its ``AgentResult``."""

from __future__ import annotations

from dataclasses import dataclass

from ..db import Database, QueryResult
from ..llm import build_llm
from ..llm.base import LLMClient
from ..tracing import Tracer
from .graph import build_agent_graph
from .state import STATUS_ANSWERED, STATUS_CLARIFICATION, STATUS_FAILED, make_initial_state


@dataclass
class AgentResult:
    """Everything a caller might want after one question."""

    question: str
    answer: str | None
    sql: str | None
    results: QueryResult | None
    status: str
    error: str | None
    attempts: int
    tracer: Tracer

    @property
    def succeeded(self) -> bool:
        return self.status == STATUS_ANSWERED

    @property
    def needs_clarification(self) -> bool:
        return self.status == STATUS_CLARIFICATION

    @property
    def failed(self) -> bool:
        return self.status == STATUS_FAILED

    def render_trace(self) -> str:
        return self.tracer.render()


class UniversityQAAgent:
    """Ask natural-language questions about the university database.

    Compose it from any :class:`Database` and any :class:`LLMClient`; if no LLM
    is given, the production Claude client is constructed (requires
    ``ANTHROPIC_API_KEY``).
    """

    def __init__(
        self,
        db: Database,
        llm: LLMClient | None = None,
        *,
        max_attempts: int = 3,
    ) -> None:
        self.db = db
        self.llm = llm or build_llm()
        self.max_attempts = max_attempts
        self.graph = build_agent_graph(self.llm, db, max_attempts=max_attempts)

    def ask(self, question: str) -> AgentResult:
        tracer = Tracer()
        tracer.start_run(question)
        initial = make_initial_state(question, self.max_attempts)
        config = {
            # Bound the self-correction loop well above max_attempts so a real
            # loop never trips the recursion guard, but a runaway still stops.
            "recursion_limit": 4 * self.max_attempts + 10,
            "configurable": {"tracer": tracer},
        }
        try:
            final = self.graph.invoke(initial, config=config)
        except Exception as exc:  # last-resort guard; surface, don't crash
            tracer.record_error(exc)
            final = {
                **initial,
                "status": STATUS_FAILED,
                "answer": f"Internal error: {exc}",
                "error": repr(exc),
            }

        tracer.finish(final.get("answer"))
        return AgentResult(
            question=question,
            answer=final.get("answer"),
            sql=final.get("sql"),
            results=final.get("results"),
            status=final.get("status", STATUS_FAILED),
            error=final.get("error"),
            attempts=final.get("attempts", 0),
            tracer=tracer,
        )
