"""University Database + LangGraph QA Agent.

A natural-language-to-SQL question answering system over a university database,
built with LangGraph. See README.md for the full walkthrough.

Quick start::

    from university_qa import build_default_agent

    agent = build_default_agent()
    result = agent.ask("What is the average grade in CS101?")
    print(result.answer)
    print(result.render_trace())
"""

from __future__ import annotations

from .agent import AgentResult, UniversityQAAgent
from .db import Database, QueryResult, SQLiteDatabase
from .llm import AnthropicLLM, build_llm
from .llm.base import LLMClient
from .tracing import Tracer

__all__ = [
    "AgentResult",
    "AnthropicLLM",
    "Database",
    "LLMClient",
    "QueryResult",
    "SQLiteDatabase",
    "Tracer",
    "UniversityQAAgent",
    "build_default_agent",
    "build_llm",
]


def build_default_agent(
    *,
    db_path: str = ":memory:",
    llm: LLMClient | None = None,
    max_attempts: int = 3,
) -> UniversityQAAgent:
    """Convenience builder: a seeded SQLite database + auto-selected LLM."""
    db = SQLiteDatabase.create_seeded(db_path)
    return UniversityQAAgent(db, llm=llm, max_attempts=max_attempts)
