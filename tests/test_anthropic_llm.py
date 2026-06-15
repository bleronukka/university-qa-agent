"""Tests for the real Claude path (AnthropicLLM), driven by a mock SDK client.

These never hit the network. They verify the request we send (structured output
+ adaptive thinking) and the parsing of the response, plus a full agent run that
uses the AnthropicLLM backend end-to-end.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from university_qa import QueryResult, SQLiteDatabase, UniversityQAAgent
from university_qa.llm import AnthropicLLM
from university_qa.llm.base import LLMError


class _Block:
    def __init__(self, type_: str, text: str | None = None) -> None:
        self.type = type_
        self.text = text


class _Response:
    def __init__(self, content, *, model="claude-opus-4-8", stop_reason="end_turn"):
        self.content = content
        self.model = model
        self.stop_reason = stop_reason
        self.usage = SimpleNamespace(input_tokens=42, output_tokens=7)


class _Messages:
    """Records calls and returns a fixed or routed response."""

    def __init__(self, responder):
        self._responder = responder
        self.calls: list[dict] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self._responder(kwargs)


class _Client:
    def __init__(self, responder):
        self.messages = _Messages(responder)


def _sql_response(payload: dict) -> _Response:
    return _Response([_Block("thinking"), _Block("text", json.dumps(payload))])


# -- request shape & parsing --------------------------------------------------
def test_generate_sql_uses_structured_output_and_adaptive_thinking():
    payload = {
        "sql": "SELECT 1",
        "reasoning": "trivial",
        "needs_clarification": False,
        "clarification": "",
    }
    llm = AnthropicLLM(model="claude-opus-4-8", client=_Client(lambda _: _sql_response(payload)))
    gen = llm.generate_sql("list students", "MY_SCHEMA_MARKER")

    assert gen.sql == "SELECT 1"
    assert gen.needs_clarification is False
    assert gen.meta["backend"] == "anthropic"
    assert gen.meta["model"] == "claude-opus-4-8"
    assert gen.meta["usage"]["input_tokens"] == 42

    call = llm._client.messages.calls[0]
    assert call["model"] == "claude-opus-4-8"
    assert call["thinking"] == {"type": "adaptive"}
    assert call["output_config"]["format"]["type"] == "json_schema"
    # The schema and question must actually reach the model.
    from university_qa.llm import prompts

    assert call["system"] == prompts.SQL_SYSTEM
    user_content = call["messages"][0]["content"]
    assert "MY_SCHEMA_MARKER" in user_content
    assert "list students" in user_content


def test_generate_sql_passes_feedback_to_the_model():
    payload = {"sql": "SELECT 1", "reasoning": "r", "needs_clarification": False, "clarification": ""}
    llm = AnthropicLLM(client=_Client(lambda _: _sql_response(payload)))
    llm.generate_sql("q", "schema", feedback="ERR: no such table foo")
    user_content = llm._client.messages.calls[0]["messages"][0]["content"]
    assert "ERR: no such table foo" in user_content


def test_generate_sql_clarification_path():
    payload = {
        "sql": "",
        "reasoning": "ambiguous",
        "needs_clarification": True,
        "clarification": "Which course do you mean?",
    }
    llm = AnthropicLLM(client=_Client(lambda _: _sql_response(payload)))
    gen = llm.generate_sql("q", "schema")
    assert gen.sql is None
    assert gen.needs_clarification
    assert gen.clarification == "Which course do you mean?"


def test_refusal_raises_llm_error():
    llm = AnthropicLLM(client=_Client(lambda _: _Response([], stop_reason="refusal")))
    with pytest.raises(LLMError):
        llm.generate_sql("q", "schema")


def test_invalid_json_raises_llm_error():
    llm = AnthropicLLM(client=_Client(lambda _: _Response([_Block("text", "not json")])))
    with pytest.raises(LLMError):
        llm.generate_sql("q", "schema")


def test_synthesize_answer_strips_whitespace():
    llm = AnthropicLLM(client=_Client(lambda _: _Response([_Block("text", "  3.45 it is. ")])))
    out = llm.synthesize_answer("q", "SELECT 1", QueryResult(["avg"], [(3.45,)]))
    assert out == "3.45 it is."


# -- full agent run on the AnthropicLLM backend -------------------------------
def test_agent_end_to_end_with_mocked_claude():
    def responder(kwargs: dict) -> _Response:
        # The SQL step uses output_config; the answer step does not.
        if "output_config" in kwargs:
            return _sql_response(
                {
                    "sql": "SELECT COUNT(*) AS n FROM students",
                    "reasoning": "count students",
                    "needs_clarification": False,
                    "clarification": "",
                }
            )
        return _Response([_Block("text", "There are 8 students.")])

    db = SQLiteDatabase.create_seeded()
    agent = UniversityQAAgent(db, AnthropicLLM(client=_Client(responder)))
    result = agent.ask("How many students are there?")

    assert result.succeeded
    assert result.answer == "There are 8 students."
    assert result.sql == "SELECT COUNT(*) AS n FROM students"
    assert result.results.rows[0][0] == 8
