"""Command-line interface.

Usage examples::

    # one question (uses Claude; requires ANTHROPIC_API_KEY)
    python -m university_qa.cli "What is the average grade in CS101?"

    # show the full execution trace
    python -m university_qa.cli -t "Which teacher teaches the most courses?"

    # interactive session
    python -m university_qa.cli

    # persist the DB to a file instead of the in-memory seed
    python -m university_qa.cli --db university.db
"""

from __future__ import annotations

import argparse
import sys

try:  # optional: load .env if python-dotenv is installed
    from dotenv import load_dotenv

    load_dotenv()
except Exception:  # pragma: no cover
    pass

from . import build_default_agent
from .agent import AgentResult, UniversityQAAgent


def _print_result(result: AgentResult, *, show_trace: bool, as_json: bool) -> None:
    if as_json:
        print(result.tracer.to_json())
        return
    print(f"\nAnswer: {result.answer}")
    if result.sql:
        print(f"\nSQL:\n{result.sql}")
    if show_trace:
        print()
        print(result.render_trace())


def _repl(agent: UniversityQAAgent, *, show_trace: bool) -> None:
    print("Ask a question about the university database.")
    print("Commands: ':trace' toggles traces, ':quit' exits.\n")
    while True:
        try:
            question = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not question:
            continue
        if question in (":quit", ":q", "exit", "quit"):
            break
        if question == ":trace":
            show_trace = not show_trace
            print(f"(traces {'on' if show_trace else 'off'})")
            continue
        result = agent.ask(question)
        _print_result(result, show_trace=show_trace, as_json=False)
        print()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="university-qa",
        description="Ask natural-language questions about a university database.",
    )
    parser.add_argument("question", nargs="?", help="Question to ask (omit for REPL).")
    parser.add_argument(
        "-t", "--trace", action="store_true", help="Print the full execution trace."
    )
    parser.add_argument(
        "--json", action="store_true", help="Print the trace as JSON (implies a run)."
    )
    parser.add_argument(
        "--db", default=":memory:", help="SQLite path (default: in-memory, seeded)."
    )
    parser.add_argument(
        "--max-attempts", type=int, default=3, help="Max SQL self-correction attempts."
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    agent = build_default_agent(db_path=args.db, max_attempts=args.max_attempts)
    print(f"[LLM backend: {agent.llm.name}]", file=sys.stderr)

    if args.question:
        result = agent.ask(args.question)
        _print_result(result, show_trace=args.trace, as_json=args.json)
        return 0

    _repl(agent, show_trace=args.trace)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
