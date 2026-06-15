"""A small, self-contained tracing system.

The assignment requires that we can present the full run path:

    User Input -> LangGraph Nodes -> SQL -> DB Results -> Final Answer

Rather than depend on LangSmith (an external account/service), we record a
``Span`` per node as it executes and render a readable, step-by-step trace. The
``Tracer`` is created once per ``agent.ask()`` call and passed to the graph via
LangGraph's ``config["configurable"]``, so the nodes stay decoupled from it.
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from dataclasses import dataclass, field
from time import perf_counter
from typing import Any, Iterator


@dataclass
class Span:
    """One node execution: its inputs, outputs, timing, and any error."""

    name: str
    inputs: dict[str, Any] = field(default_factory=dict)
    outputs: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    started_at: float = field(default_factory=perf_counter)
    ended_at: float | None = None

    def log(self, **outputs: Any) -> None:
        """Attach output/diagnostic values to this span."""
        self.outputs.update(outputs)

    @property
    def duration_ms(self) -> float:
        end = self.ended_at if self.ended_at is not None else perf_counter()
        return (end - self.started_at) * 1000.0


class Tracer:
    """Collects spans for a single agent run and renders them."""

    def __init__(self) -> None:
        self.question: str | None = None
        self.spans: list[Span] = []
        self.final_answer: str | None = None
        self.run_error: str | None = None
        self._started_at = perf_counter()
        self._ended_at: float | None = None

    # -- recording ------------------------------------------------------------
    def start_run(self, question: str) -> None:
        self.question = question

    @contextmanager
    def span(self, name: str, inputs: dict[str, Any] | None = None) -> Iterator[Span]:
        span = Span(name=name, inputs={k: v for k, v in (inputs or {}).items()})
        self.spans.append(span)
        try:
            yield span
        except Exception as exc:  # record then re-raise; agent decides what to do
            span.error = f"{type(exc).__name__}: {exc}"
            span.ended_at = perf_counter()
            raise
        else:
            span.ended_at = perf_counter()

    def record_error(self, exc: BaseException) -> None:
        self.run_error = f"{type(exc).__name__}: {exc}"

    def finish(self, answer: str | None = None) -> None:
        self.final_answer = answer
        self._ended_at = perf_counter()

    @property
    def total_ms(self) -> float:
        end = self._ended_at if self._ended_at is not None else perf_counter()
        return (end - self._started_at) * 1000.0

    # -- export ---------------------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        return {
            "question": self.question,
            "final_answer": self.final_answer,
            "run_error": self.run_error,
            "total_ms": round(self.total_ms, 2),
            "spans": [
                {
                    "name": s.name,
                    "inputs": _jsonable(s.inputs),
                    "outputs": _jsonable(s.outputs),
                    "error": s.error,
                    "duration_ms": round(s.duration_ms, 2),
                }
                for s in self.spans
            ],
        }

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, default=str)

    # -- human-readable render ------------------------------------------------
    def render(self) -> str:
        lines: list[str] = []
        rule = "═" * 72
        lines.append(rule)
        lines.append("EXECUTION TRACE")
        lines.append(rule)
        lines.append(f"User input : {self.question}")
        lines.append("")
        lines.append("LangGraph node path:")
        lines.append("  " + " → ".join(s.name for s in self.spans) if self.spans else "  (none)")
        lines.append("")

        for i, span in enumerate(self.spans, start=1):
            lines.append(f"[{i}] {span.name}  ({span.duration_ms:.1f} ms)")
            for key, value in span.inputs.items():
                if value is None or value == {}:
                    continue
                lines.extend(_render_field(f"in  {key}", value))
            for key, value in span.outputs.items():
                if value is None:
                    continue
                lines.extend(_render_field(f"out {key}", value))
            if span.error:
                lines.append(f"      ! error: {span.error}")
            lines.append("")

        if self.run_error:
            lines.append(f"Run error  : {self.run_error}")
        lines.append(f"Final answer: {self.final_answer}")
        lines.append(f"Total time : {self.total_ms:.1f} ms")
        lines.append(rule)
        return "\n".join(lines)


def _render_field(label: str, value: Any) -> list[str]:
    """Render one input/output field, indenting multi-line values (SQL, tables)."""
    text = value if isinstance(value, str) else _compact(value)
    if "\n" in text:
        out = [f"      {label}:"]
        out += [f"        {line}" for line in text.splitlines()]
        return out
    return [f"      {label}: {text}"]


def _compact(value: Any) -> str:
    try:
        return json.dumps(value, default=str)
    except TypeError:  # pragma: no cover - defensive
        return str(value)


def _jsonable(d: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in d.items():
        try:
            json.dumps(v)
            out[k] = v
        except TypeError:
            out[k] = str(v)
    return out


def get_tracer(config: Any) -> Tracer:
    """Pull the per-run tracer out of LangGraph's config; fall back to a fresh one.

    Nodes call this so they never need a direct reference to the tracer; the
    agent injects it via ``config={"configurable": {"tracer": tracer}}``.
    """
    if isinstance(config, dict):
        configurable = config.get("configurable") or {}
        tracer = configurable.get("tracer")
        if isinstance(tracer, Tracer):
            return tracer
    return Tracer()
