"""Claude-backed implementation of :class:`LLMClient`.

Uses the official ``anthropic`` SDK directly. The NL->SQL step uses:
  * **structured outputs** (``output_config.format`` + a JSON Schema) so the
    model returns a validated ``{sql, reasoning, needs_clarification, ...}``
    object rather than free text we'd have to parse fragilely, and
  * **adaptive thinking**, which lets Claude reason about joins/aggregations
    before committing to a query.

Answer synthesis is a cheaper, plain text completion.
"""

from __future__ import annotations

import json
import os
from typing import Any

import anthropic

from ..db import QueryResult
from . import prompts
from .base import LLMError, SQLGeneration

DEFAULT_MODEL = "claude-opus-4-8"


class AnthropicLLM:
    """Real Claude client. Requires ANTHROPIC_API_KEY in the environment."""

    name = "anthropic"

    def __init__(
        self,
        model: str | None = None,
        client: "anthropic.Anthropic | None" = None,
    ) -> None:
        self._model = model or os.getenv("UNIVERSITY_QA_MODEL", DEFAULT_MODEL)
        # The SDK reads ANTHROPIC_API_KEY from the environment by default.
        self._client = client or anthropic.Anthropic()

    # -- LLMClient ------------------------------------------------------------
    def generate_sql(
        self, question: str, schema: str, feedback: str | None = None
    ) -> SQLGeneration:
        response = self._client.messages.create(
            model=self._model,
            max_tokens=4096,
            thinking={"type": "adaptive"},
            system=prompts.SQL_SYSTEM,
            output_config={
                "format": {
                    "type": "json_schema",
                    "schema": prompts.SQL_OUTPUT_SCHEMA,
                }
            },
            messages=[
                {
                    "role": "user",
                    "content": prompts.build_sql_user_prompt(
                        question, schema, feedback
                    ),
                }
            ],
        )
        text = self._first_text(response)
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:  # pragma: no cover - defensive
            raise LLMError(f"Model did not return valid JSON: {exc}") from exc

        sql = (data.get("sql") or "").strip() or None
        return SQLGeneration(
            sql=sql,
            reasoning=data.get("reasoning", ""),
            needs_clarification=bool(data.get("needs_clarification")),
            clarification=(data.get("clarification") or "").strip() or None,
            meta={
                "backend": self.name,
                "model": response.model,
                "usage": self._usage(response),
            },
        )

    def synthesize_answer(
        self,
        question: str,
        sql: str,
        result: QueryResult,
        note: str | None = None,
    ) -> str:
        response = self._client.messages.create(
            model=self._model,
            max_tokens=1024,
            system=prompts.ANSWER_SYSTEM,
            messages=[
                {
                    "role": "user",
                    "content": prompts.build_answer_user_prompt(
                        question, sql, result.to_markdown(), note
                    ),
                }
            ],
        )
        return self._first_text(response).strip()

    # -- helpers --------------------------------------------------------------
    @staticmethod
    def _first_text(response: Any) -> str:
        """Return the first text block, guarding against safety refusals."""
        if getattr(response, "stop_reason", None) == "refusal":
            raise LLMError("The model declined to answer this request.")
        for block in response.content:
            if getattr(block, "type", None) == "text":
                return block.text
        raise LLMError("The model returned no text content.")

    @staticmethod
    def _usage(response: Any) -> dict[str, int]:
        usage = getattr(response, "usage", None)
        if usage is None:  # pragma: no cover - defensive
            return {}
        return {
            "input_tokens": getattr(usage, "input_tokens", 0),
            "output_tokens": getattr(usage, "output_tokens", 0),
        }
