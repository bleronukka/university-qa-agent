# Example queries and outputs

Every example below is produced by the agent against the seeded database. The
SQL shown is exactly what the agent generated and ran; the result is exactly
what the database returned. Reproduce any of them with:

```bash
python -m university_qa.cli -t "<question>"
```

The values are also pinned in the test suite, so they stay correct.

---

## Aggregations

### "What is the average grade in CS101?"

Averages a four-table join and reads numeric points from the `grade_scale`
lookup. In-progress (NULL) grades are excluded automatically by the inner join.

```sql
SELECT ROUND(AVG(gs.grade_points), 2) AS average_grade
  FROM enrollments e
  JOIN course_offerings co ON e.offering_id = co.offering_id
  JOIN courses c ON co.course_id = c.course_id
  JOIN grade_scale gs ON e.grade = gs.grade
  WHERE c.code = 'CS101'
```

**Result:** `3.45`  →  *"Average grade: 3.45."*

### "What is Alice Smith's GPA?"

```sql
SELECT ROUND(AVG(gs.grade_points), 2) AS gpa
  FROM students s
  JOIN enrollments e ON e.student_id = s.student_id
  JOIN grade_scale gs ON e.grade = gs.grade
  WHERE s.name = 'Alice Smith'
```

**Result:** `3.8`  →  *"Gpa: 3.8."*

### "How many students are there?"

```sql
SELECT COUNT(*) AS student_count FROM students
```

**Result:** `8`  →  *"Student count: 8."*

---

## Joins across multiple tables

### "List all courses taught by Grace Hopper"

```sql
SELECT DISTINCT c.code, c.title
  FROM course_offerings co
  JOIN courses c ON co.course_id = c.course_id
  JOIN teachers t ON co.teacher_id = t.teacher_id
  WHERE t.name = 'Grace Hopper'
  ORDER BY c.code
```

**Result:**

| code  | title                       |
| ----- | --------------------------- |
| CS101 | Introduction to Programming |
| CS201 | Data Structures             |
| CS305 | Database Systems            |
| CS410 | Machine Learning            |

---

## Filtering by semester / course / teacher / student

### "How many students are enrolled in Database Systems in Fall 2024?"

Filters by course **title** and by **semester + year**.

```sql
SELECT COUNT(DISTINCT e.student_id) AS student_count
  FROM enrollments e
  JOIN course_offerings co ON e.offering_id = co.offering_id
  JOIN courses c ON co.course_id = c.course_id
  WHERE c.title = 'Database Systems'
    AND co.semester = 'Fall'
    AND co.year = 2024
```

**Result:** `4`  →  *"Student count: 4."*

The course-code phrasing is handled too — `CS101`, `cs101`, `cs 101`, and
`CS-101` all resolve to the same course.

---

## Ranking / grouping

### "Which teacher teaches the most courses?"

```sql
SELECT t.name AS teacher, COUNT(*) AS offerings_taught
  FROM course_offerings co
  JOIN teachers t ON co.teacher_id = t.teacher_id
  GROUP BY t.teacher_id, t.name
  ORDER BY offerings_taught DESC
  LIMIT 1
```

**Result:** `('Grace Hopper', 4)`  →  *"Result: teacher=Grace Hopper, offerings_taught=4."*

---

## Multi-step reasoning

### "Who is the top student by GPA in the Computer Science department?"

Combines a department filter, a per-student aggregation, and a ranking:

```sql
SELECT s.name, ROUND(AVG(gs.grade_points), 2) AS gpa
  FROM students s
  JOIN enrollments e ON e.student_id = s.student_id
  JOIN grade_scale gs ON e.grade = gs.grade
  WHERE s.major = 'Computer Science'
  GROUP BY s.student_id, s.name
  ORDER BY gpa DESC
  LIMIT 1
```

**Result:** `('Alice Smith', 3.8)`  →  *"Result: name=Alice Smith, gpa=3.8."*

(Alice 3.8 edges out Eve 3.67 and Bob 3.65; Heidi has only in-progress courses
and is correctly excluded.)

---

## Edge cases the agent handles

### Empty / NULL-aggregate results — "What is the average grade in CS305?"

CS305 (Database Systems) is in progress this term, so every grade is NULL. The
inner join to `grade_scale` yields no rows and `AVG` returns `NULL`. The agent
reports this honestly instead of inventing a number:

> **"No matching records were found."**

### Ambiguous / out-of-scope — "What is the meaning of life?"

The model cannot map this to the schema, so it asks for clarification instead of
guessing:

> **"I can answer questions about teachers, students, courses, enrollments,
> semesters, and grades. Could you rephrase your question in those terms?"**

### Self-correction — a wrong query is fixed automatically

If the first generated query errors (e.g. references a missing table), the agent
feeds the database error back to the model and retries. See
[`TRACES.md`](TRACES.md) for a full trace of this loop.

### Destructive SQL is blocked

If the model ever emitted `DROP TABLE students`, the `validate_sql` guardrail
rejects it before execution and the data is untouched (independently enforced by
a SQLite read-only authorizer that denies all writes).
