"""Tests for the database layer: queries, joins, aggregations, introspection,
NULL handling, and the read-only guard."""

from __future__ import annotations

import pytest

from university_qa import QueryResult, SQLiteDatabase
from university_qa.db import QueryExecutionError


# -- schema / introspection ---------------------------------------------------
def test_table_names(db: SQLiteDatabase):
    assert db.table_names() == [
        "course_offerings",
        "courses",
        "enrollments",
        "grade_scale",
        "students",
        "teachers",
    ]


def test_schema_description_is_introspected(db: SQLiteDatabase):
    schema = db.schema_description()
    # Contains the actual DDL...
    assert "CREATE TABLE teachers" in schema
    assert "CREATE TABLE enrollments" in schema
    # ...and the discovered foreign-key relationships.
    assert "enrollments.student_id -> students.student_id" in schema
    assert "course_offerings.teacher_id -> teachers.teacher_id" in schema


# -- read-only guard ----------------------------------------------------------
@pytest.mark.parametrize(
    "sql",
    [
        "DROP TABLE students",
        "DELETE FROM students",
        "INSERT INTO students (student_id, name, major, enrollment_year) "
        "VALUES (99, 'X', 'Y', 2020)",
        "UPDATE students SET name = 'X'",
    ],
)
def test_writes_are_rejected(db: SQLiteDatabase, sql: str):
    with pytest.raises(QueryExecutionError):
        db.run_query(sql)
    # The table is untouched.
    assert db.run_query("SELECT COUNT(*) FROM students").rows[0][0] == 8


def test_bad_sql_raises_query_execution_error(db: SQLiteDatabase):
    with pytest.raises(QueryExecutionError):
        db.run_query("SELECT * FROM table_that_does_not_exist")


def test_read_only_is_independent_of_query_only_toggle(db: SQLiteDatabase):
    # The SQLite authorizer must block writes even if PRAGMA query_only is
    # turned off -- i.e. the read-only guarantee does not depend on that toggle.
    db.run_query("PRAGMA query_only = OFF")
    with pytest.raises(QueryExecutionError):
        db.run_query(
            "INSERT INTO teachers (teacher_id, name, department) "
            "VALUES (999, 'X', 'Y')"
        )
    assert db.run_query("SELECT COUNT(*) FROM teachers").rows[0][0] == 5


def test_views_are_introspected():
    db = SQLiteDatabase(
        schema_sql=(
            "CREATE TABLE t (id INTEGER, v INTEGER);"
            "CREATE VIEW totals AS SELECT id, SUM(v) AS s FROM t GROUP BY id;"
        )
    )
    assert "totals" in db.table_names()
    assert "CREATE VIEW totals" in db.schema_description()
    db.close()


# -- joins & aggregations -----------------------------------------------------
def test_average_grade_multi_join(db: SQLiteDatabase):
    result = db.run_query(
        """
        SELECT ROUND(AVG(gs.grade_points), 2) AS avg_grade
          FROM enrollments e
          JOIN course_offerings co ON e.offering_id = co.offering_id
          JOIN courses c ON co.course_id = c.course_id
          JOIN grade_scale gs ON e.grade = gs.grade
         WHERE c.code = 'CS101'
        """
    )
    assert result.rows[0][0] == 3.45


def test_enrollment_count_with_semester_filter(db: SQLiteDatabase):
    result = db.run_query(
        """
        SELECT COUNT(DISTINCT e.student_id)
          FROM enrollments e
          JOIN course_offerings co ON e.offering_id = co.offering_id
          JOIN courses c ON co.course_id = c.course_id
         WHERE c.title = 'Database Systems'
           AND co.semester = 'Fall' AND co.year = 2024
        """
    )
    assert result.rows[0][0] == 4


def test_teacher_with_most_offerings(db: SQLiteDatabase):
    result = db.run_query(
        """
        SELECT t.name, COUNT(*) AS n
          FROM course_offerings co
          JOIN teachers t ON co.teacher_id = t.teacher_id
         GROUP BY t.teacher_id ORDER BY n DESC, t.name LIMIT 1
        """
    )
    assert result.rows[0] == ("Grace Hopper", 4)


def test_top_cs_student_by_gpa(db: SQLiteDatabase):
    result = db.run_query(
        """
        SELECT s.name, ROUND(AVG(gs.grade_points), 2) AS gpa
          FROM students s
          JOIN enrollments e ON e.student_id = s.student_id
          JOIN grade_scale gs ON e.grade = gs.grade
         WHERE s.major = 'Computer Science'
         GROUP BY s.student_id ORDER BY gpa DESC LIMIT 1
        """
    )
    assert result.rows[0] == ("Alice Smith", 3.8)


# -- NULL / in-progress handling ----------------------------------------------
def test_null_grades_excluded_from_average(db: SQLiteDatabase):
    # CS305 (Database Systems) is in progress -> every grade is NULL.
    # An inner join to grade_scale excludes them, so AVG is NULL (no rows).
    result = db.run_query(
        """
        SELECT AVG(gs.grade_points)
          FROM enrollments e
          JOIN course_offerings co ON e.offering_id = co.offering_id
          JOIN courses c ON co.course_id = c.course_id
          JOIN grade_scale gs ON e.grade = gs.grade
         WHERE c.code = 'CS305'
        """
    )
    assert result.rows[0][0] is None


def test_in_progress_enrollments_still_counted(db: SQLiteDatabase):
    # ...but the students ARE enrolled (4 of them), grade or not.
    result = db.run_query(
        """
        SELECT COUNT(*)
          FROM enrollments e
          JOIN course_offerings co ON e.offering_id = co.offering_id
          JOIN courses c ON co.course_id = c.course_id
         WHERE c.code = 'CS305'
        """
    )
    assert result.rows[0][0] == 4


# -- QueryResult helpers ------------------------------------------------------
def test_query_result_helpers(db: SQLiteDatabase):
    result = db.run_query(
        "SELECT name, department FROM teachers ORDER BY teacher_id LIMIT 2"
    )
    assert isinstance(result, QueryResult)
    assert result.columns == ["name", "department"]
    assert result.row_count == 2
    assert not result.is_empty
    assert result.to_dicts()[0] == {"name": "Alan Turing", "department": "Computer Science"}
    assert "Alan Turing" in result.to_markdown()


def test_empty_result(db: SQLiteDatabase):
    result = db.run_query("SELECT * FROM students WHERE 1 = 0")
    assert result.is_empty
    assert result.row_count == 0
