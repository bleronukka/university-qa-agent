"""Database layer: connection, read-only query execution, schema introspection."""

from .database import (
    Database,
    QueryExecutionError,
    QueryResult,
    SQLiteDatabase,
)

__all__ = [
    "Database",
    "QueryExecutionError",
    "QueryResult",
    "SQLiteDatabase",
]
