-- ============================================================================
-- University database schema (SQLite dialect)
-- ----------------------------------------------------------------------------
-- Core entities required by the assignment:  teachers, students, courses.
-- Relationships:
--   * A course is taught by a teacher in a specific semester -> course_offerings
--   * Students enroll in course offerings                    -> enrollments
--   * Students receive grades for enrolled courses           -> enrollments.grade
--
-- Design notes:
--   * `course_offerings` is the join entity between courses and teachers. It
--     carries the semester/year, so the SAME course can be taught by different
--     teachers in different terms. This keeps the model normalized.
--   * Grades are stored as letters and mapped to GPA points via `grade_scale`
--     (a lookup table) instead of duplicating the numeric value on every row.
--     Averages therefore JOIN grade_scale -- a clean, realistic multi-table join.
--   * A NULL grade means "enrolled but not yet graded" (in-progress course),
--     which lets the agent demonstrate correct handling of NULLs / empty results.
-- ============================================================================

PRAGMA foreign_keys = ON;

CREATE TABLE teachers (
    teacher_id  INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    department  TEXT NOT NULL,
    email       TEXT UNIQUE
);

CREATE TABLE students (
    student_id      INTEGER PRIMARY KEY,
    name            TEXT NOT NULL,
    major           TEXT NOT NULL,
    enrollment_year INTEGER NOT NULL
);

CREATE TABLE courses (
    course_id   INTEGER PRIMARY KEY,
    code        TEXT NOT NULL UNIQUE,   -- e.g. 'CS101'
    title       TEXT NOT NULL,          -- e.g. 'Introduction to Programming'
    credits     INTEGER NOT NULL,
    department  TEXT NOT NULL
);

-- Letter grade -> GPA points (4.0 scale). Normalized lookup table.
CREATE TABLE grade_scale (
    grade        TEXT PRIMARY KEY,
    grade_points REAL NOT NULL
);

-- A course taught by a teacher in a specific semester + year.
CREATE TABLE course_offerings (
    offering_id INTEGER PRIMARY KEY,
    course_id   INTEGER NOT NULL REFERENCES courses(course_id),
    teacher_id  INTEGER NOT NULL REFERENCES teachers(teacher_id),
    semester    TEXT NOT NULL CHECK (semester IN ('Fall', 'Spring', 'Summer')),
    year        INTEGER NOT NULL,
    UNIQUE (course_id, teacher_id, semester, year)
);

-- A student enrolled in a specific offering, with an optional grade.
-- grade IS NULL  ->  course in progress / not yet graded.
CREATE TABLE enrollments (
    enrollment_id INTEGER PRIMARY KEY,
    student_id    INTEGER NOT NULL REFERENCES students(student_id),
    offering_id   INTEGER NOT NULL REFERENCES course_offerings(offering_id),
    grade         TEXT REFERENCES grade_scale(grade),
    UNIQUE (student_id, offering_id)
);

-- Indexes on the foreign keys that the agent's joins filter/group on.
CREATE INDEX idx_offerings_course  ON course_offerings(course_id);
CREATE INDEX idx_offerings_teacher ON course_offerings(teacher_id);
CREATE INDEX idx_enroll_student    ON enrollments(student_id);
CREATE INDEX idx_enroll_offering   ON enrollments(offering_id);
