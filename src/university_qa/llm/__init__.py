"""LLM layer: the model boundary plus the real Claude implementation."""

from __future__ import annotations

import os

from .anthropic_llm import AnthropicLLM
from .base import LLMClient, LLMError, SQLGeneration

__all__ = [
    "AnthropicLLM",
    "LLMClient",
    "LLMError",
    "SQLGeneration",
    "build_llm",
]


def build_llm() -> LLMClient:
    """Construct the production LLM client (Claude via the Anthropic SDK).

    Requires ``ANTHROPIC_API_KEY`` in the environment; the model is configurable
    via ``UNIVERSITY_QA_MODEL`` (default: ``claude-opus-4-8``).
    """
    if not os.getenv("ANTHROPIC_API_KEY"):
        raise RuntimeError(
            "ANTHROPIC_API_KEY is not set. Export your Anthropic API key "
            "(see .env.example) to run the agent."
        )
    return AnthropicLLM()
