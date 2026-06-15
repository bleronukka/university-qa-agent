"""Database layer.

Responsibilities (and *only* these):
  * Hold the connection to a relational database.
  * Execute a read-only SQL query and return a structured ``QueryResult``.
  * Describe the schema *by introspection* so the agent never hard-codes it.

The agent depends on the small :class:`Database` Protocol below -- not on
SQLite specifically. To target another engine (e.g. Postgres) you implement the
same three methods; nothing in the agent changes. That is what keeps the system
"database-agnostic": the schema is discovered at runtime and the engine sits
behind an interface.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

_SQL_DIR = Path(__file__).parent
SCHEMA_SQL = _SQL_DIR / "schema.sql"
SEED_SQL = _SQL_DIR / "seed.sql"


def _denied_write_actions() -> set[int]:
    """SQLite authorizer action codes that modify data or schema.

    Used to make the query connection read-only at the SQLite level, in a way
    that (unlike ``PRAGMA query_only``) cannot be toggled off by a later SQL
    statement. Built defensively from whatever this SQLite build exposes.
    """
    names = (
        "SQLITE_INSERT", "SQLITE_UPDATE", "SQLITE_DELETE",
        "SQLITE_CREATE_INDEX", "SQLITE_CREATE_TABLE", "SQLITE_CREATE_TRIGGER",
        "SQLITE_CREATE_VIEW", "SQLITE_CREATE_VTABLE",
        "SQLITE_CREATE_TEMP_INDEX", "SQLITE_CREATE_TEMP_TABLE",
        "SQLITE_CREATE_TEMP_TRIGGER", "SQLITE_CREATE_TEMP_VIEW",
        "SQLITE_DROP_INDEX", "SQLITE_DROP_TABLE", "SQLITE_DROP_TRIGGER",
        "SQLITE_DROP_VIEW", "SQLITE_DROP_VTABLE",
        "SQLITE_DROP_TEMP_INDEX", "SQLITE_DROP_TEMP_TABLE",
        "SQLITE_DROP_TEMP_TRIGGER", "SQLITE_DROP_TEMP_VIEW",
        "SQLITE_ALTER_TABLE", "SQLITE_REINDEX", "SQLITE_ATTACH", "SQLITE_DETACH",
    )
    return {getattr(sqlite3, name) for name in names if hasattr(sqlite3, name)}


@dataclass
class QueryResult:
    """The structured result of a SQL query -- engine-independent."""

    columns: list[str] = field(default_factory=list)
    rows: list[tuple[Any, ...]] = field(default_factory=list)

    @property
    def row_count(self) -> int:
        return len(self.rows)

    @property
    def is_empty(self) -> bool:
        return not self.rows

    def to_dicts(self) -> list[dict[str, Any]]:
        """Rows as a list of column->value dicts (handy for answer synthesis)."""
        return [dict(zip(self.columns, row)) for row in self.rows]

    def to_markdown(self, max_rows: int = 20) -> str:
        """Render as a small Markdown-ish table for traces / LLM prompts."""
        if not self.columns:
            return "(no columns)"
        header = " | ".join(self.columns)
        sep = " | ".join("---" for _ in self.columns)
        shown = self.rows[:max_rows]
        body = "\n".join(
            " | ".join("NULL" if v is None else str(v) for v in row) for row in shown
        )
        out = f"{header}\n{sep}\n{body}" if body else f"{header}\n{sep}\n(0 rows)"
        if self.row_count > max_rows:
            out += f"\n… ({self.row_count - max_rows} more rows)"
        return out


@runtime_checkable
class Database(Protocol):
    """Everything the agent needs from a database. Implement this for any engine.

    Implementations MUST raise :class:`QueryExecutionError` (not an engine-
    specific exception) when a query fails to execute. The agent's
    self-correction loop catches exactly that type and feeds the message back to
    the model; an engine that leaks ``psycopg``/other errors would break the
    loop. Wrap engine errors, as :class:`SQLiteDatabase` does.
    """

    def run_query(self, sql: str) -> QueryResult:
        """Execute a single read-only SQL statement and return its result.

        Raises :class:`QueryExecutionError` if the statement is invalid or fails.
        """
        ...

    def schema_description(self) -> str:
        """A human/LLM-readable description of the schema, discovered at runtime."""
        ...

    def table_names(self) -> list[str]:
        """The names of the user tables in the database."""
        ...


class QueryExecutionError(RuntimeError):
    """Raised when a query fails to execute (bad SQL, unknown column, etc.)."""


class SQLiteDatabase:
    """A concrete :class:`Database` backed by SQLite.

    Pass a file path for a persistent DB, or omit it for an in-memory DB
    (the default), which is ideal for tests and demos.
    """

    def __init__(
        self,
        path: str = ":memory:",
        *,
        schema_sql: str | None = None,
        seed_sql: str | None = None,
    ) -> None:
        # check_same_thread=False keeps things simple if the agent is ever
        # driven from a worker thread; this app is otherwise single-threaded.
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.execute("PRAGMA foreign_keys = ON")
        if schema_sql:
            self._conn.executescript(schema_sql)
        if seed_sql:
            self._conn.executescript(seed_sql)
        self._conn.commit()
        # Defense in depth, independent of the agent's validation guardrail:
        # install a SQLite authorizer that denies every write/DDL action. Unlike
        # `PRAGMA query_only` (a session toggle that a later statement could turn
        # off), the authorizer is enforced by SQLite on every statement and
        # cannot be disabled via SQL -- so even a fully bypassed guardrail, or a
        # `PRAGMA query_only = OFF` followed by an INSERT, still cannot write.
        # Read-only PRAGMAs (e.g. table_info) and SELECTs remain allowed.
        self._denied_actions = _denied_write_actions()
        self._conn.execute("PRAGMA query_only = ON")  # extra belt-and-suspenders
        self._conn.set_authorizer(self._authorizer)

    def _authorizer(self, action, arg1, arg2, db_name, trigger):  # noqa: ANN001
        if action in self._denied_actions:
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    # -- factory --------------------------------------------------------------
    @classmethod
    def create_seeded(cls, path: str = ":memory:") -> "SQLiteDatabase":
        """Build a database initialized from the packaged schema.sql + seed.sql."""
        return cls(
            path,
            schema_sql=SCHEMA_SQL.read_text(),
            seed_sql=SEED_SQL.read_text(),
        )

    # -- Database protocol ----------------------------------------------------
    def run_query(self, sql: str) -> QueryResult:
        cursor = self._conn.cursor()
        try:
            cursor.execute(sql)
        except sqlite3.Error as exc:
            # Normalize every driver error into one app-level exception so the
            # agent can catch a single type and feed the message back to the LLM.
            raise QueryExecutionError(str(exc)) from exc
        columns = [d[0] for d in cursor.description] if cursor.description else []
        rows = cursor.fetchall()
        return QueryResult(columns=columns, rows=rows)

    def table_names(self) -> list[str]:
        # Include views: on a real schema the agent should be able to query
        # curated read-only views, not just base tables.
        result = self.run_query(
            "SELECT name FROM sqlite_master "
            "WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%' "
            "ORDER BY name"
        )
        return [row[0] for row in result.rows]

    def schema_description(self) -> str:
        """Introspect the live database into a description the LLM can read.

        We emit the actual ``CREATE TABLE`` statements (the most precise schema
        representation a SQL-fluent model can use) plus an explicit list of
        foreign-key relationships. Nothing here is specific to *this* schema --
        point the class at a different SQLite file and it describes that one.
        """
        creates = self.run_query(
            "SELECT sql FROM sqlite_master "
            "WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%' "
            "AND sql IS NOT NULL ORDER BY type, name"
        )
        ddl = ";\n\n".join(row[0].strip() for row in creates.rows) + ";"

        relationships = self._foreign_keys()
        rel_text = (
            "\n".join(f"  {r}" for r in relationships)
            if relationships
            else "  (none)"
        )

        return (
            "-- Schema (introspected from the live database) --\n"
            f"{ddl}\n\n"
            "-- Foreign-key relationships --\n"
            f"{rel_text}"
        )

    # -- internals ------------------------------------------------------------
    def _foreign_keys(self) -> list[str]:
        rels: list[str] = []
        for table in self.table_names():
            # PRAGMA can't be parameterized; table names come from our own
            # introspection (sqlite_master), so this is not user input.
            fks = self.run_query(f"PRAGMA foreign_key_list('{table}')")
            cols = fks.columns
            for row in fks.rows:
                fk = dict(zip(cols, row))
                rels.append(
                    f"{table}.{fk['from']} -> {fk['table']}.{fk['to']}"
                )
        return sorted(rels)

    def close(self) -> None:
        self._conn.close()
