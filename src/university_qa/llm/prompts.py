"""Prompt templates and the structured-output schema.

Isolated on purpose: prompt wording is its own responsibility and the thing you
tune most often, so it lives away from the orchestration and SDK code. Note that
none of these prompts hard-code table or column names -- the schema is injected
at runtime, which is what keeps the agent database-agnostic.
"""

from __future__ import annotations

# JSON Schema for the NL->SQL step (Anthropic structured outputs / output_config).
# `additionalProperties: false` and listing every field in `required` are
# requirements of the structured-output feature.
SQL_OUTPUT_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "sql": {
            "type": "string",
            "description": (
                "A single read-only SQL SELECT statement (or a WITH ... SELECT) "
                "that answers the question. Empty string when needs_clarification "
                "is true."
            ),
        },
        "reasoning": {
            "type": "string",
            "description": "One or two sentences explaining the query.",
        },
        "needs_clarification": {
            "type": "boolean",
            "description": (
                "True if the question is ambiguous or cannot be answered from the "
                "schema. Do not guess in that case."
            ),
        },
        "clarification": {
            "type": "string",
            "description": (
                "If needs_clarification is true, the clarifying question to ask "
                "the user. Otherwise an empty string."
            ),
        },
    },
    "required": ["sql", "reasoning", "needs_clarification", "clarification"],
    "additionalProperties": False,
}


SQL_SYSTEM = """\
You are a careful data analyst. You translate natural-language questions into \
SQL for a READ-ONLY SQLite database.

Follow these rules strictly:
- Use ONLY the tables and columns that appear in the provided schema. Do not \
assume any table, column, or relationship that is not shown there.
- Output exactly ONE statement: a SELECT (or WITH ... SELECT). Never write \
INSERT, UPDATE, DELETE, DROP, ALTER, or multiple statements.
- Use explicit JOINs and qualify columns with table aliases. Follow the \
foreign-key relationships listed in the schema.
- When a question needs a value that lives in a lookup/reference table, JOIN to \
that table to read it.
- Treat NULL as "missing / not applicable": aggregate only over non-NULL values, \
and remember that an inner join drops rows whose join key is NULL.
- When the question implies ranking ("top", "most", "highest", "lowest"), add an \
appropriate ORDER BY and LIMIT.
- If the question is ambiguous or cannot be answered from the schema, set \
needs_clarification=true and write what you need; do not guess.
"""


ANSWER_SYSTEM = """\
You turn SQL query results into a concise, accurate, human-readable answer.

Rules:
- Use ONLY the data provided. Never invent numbers or names.
- If there are no rows, say so plainly (e.g. "No matching records were found.").
- Prefer one or two sentences. Include the key figures from the result.
- Do not mention SQL, tables, or columns unless it clarifies the answer.
"""


def build_sql_user_prompt(
    question: str, schema: str, feedback: str | None = None
) -> str:
    parts = [
        "Database schema:",
        schema,
        "",
        f"Question: {question}",
    ]
    if feedback:
        parts += [
            "",
            "A previous attempt was rejected. Read the feedback and fix the query:",
            feedback,
        ]
    parts += ["", "Produce the SQL that answers the question."]
    return "\n".join(parts)


def build_answer_user_prompt(
    question: str, sql: str, result_markdown: str, note: str | None = None
) -> str:
    parts = [
        f"Question: {question}",
        "",
        "SQL that was executed:",
        sql,
        "",
        "Query result:",
        result_markdown,
    ]
    if note:
        parts += ["", f"Note about the result: {note}"]
    parts += ["", "Write the answer for the user."]
    return "\n".join(parts)
