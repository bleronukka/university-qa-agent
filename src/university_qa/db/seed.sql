-- ============================================================================
-- Deterministic seed data.
-- Small but rich enough to exercise aggregations, multi-table joins, semester
-- filtering, NULL/in-progress grades, and multi-step reasoning.
-- The numbers below are referenced verbatim in docs/EXAMPLES.md and the tests,
-- so keep them in sync if you edit the data.
-- ============================================================================

-- Letter grade -> GPA points -------------------------------------------------
INSERT INTO grade_scale (grade, grade_points) VALUES
    ('A',  4.0), ('A-', 3.7),
    ('B+', 3.3), ('B',  3.0), ('B-', 2.7),
    ('C+', 2.3), ('C',  2.0), ('C-', 1.7),
    ('D',  1.0), ('F',  0.0);

-- Teachers -------------------------------------------------------------------
INSERT INTO teachers (teacher_id, name, department, email) VALUES
    (1, 'Alan Turing',   'Computer Science', 'turing@university.edu'),
    (2, 'Grace Hopper',  'Computer Science', 'hopper@university.edu'),
    (3, 'Ada Lovelace',  'Mathematics',      'lovelace@university.edu'),
    (4, 'Carl Gauss',    'Mathematics',      'gauss@university.edu'),
    (5, 'Niels Bohr',    'Physics',          'bohr@university.edu');

-- Students -------------------------------------------------------------------
INSERT INTO students (student_id, name, major, enrollment_year) VALUES
    (1, 'Alice Smith',  'Computer Science', 2022),
    (2, 'Bob Jones',    'Computer Science', 2023),
    (3, 'Carol White',  'Mathematics',      2022),
    (4, 'David Brown',  'Physics',          2023),
    (5, 'Eve Davis',    'Computer Science', 2021),
    (6, 'Frank Miller', 'Mathematics',      2023),
    (7, 'Grace Lee',    'Physics',          2022),
    (8, 'Heidi Khan',   'Computer Science', 2024);

-- Courses --------------------------------------------------------------------
INSERT INTO courses (course_id, code, title, credits, department) VALUES
    (1, 'CS101',   'Introduction to Programming', 4, 'Computer Science'),
    (2, 'CS201',   'Data Structures',             4, 'Computer Science'),
    (3, 'CS305',   'Database Systems',            3, 'Computer Science'),
    (4, 'MATH101', 'Calculus I',                  4, 'Mathematics'),
    (5, 'MATH210', 'Linear Algebra',              3, 'Mathematics'),
    (6, 'PHYS101', 'Classical Mechanics',         4, 'Physics'),
    (7, 'CS410',   'Machine Learning',            3, 'Computer Science'),
    (8, 'MATH305', 'Probability',                 3, 'Mathematics');

-- Course offerings (course taught by a teacher in a term) --------------------
-- Grace Hopper (id 2) teaches the most offerings: 2, 4, 8, 11  -> 4 total.
INSERT INTO course_offerings (offering_id, course_id, teacher_id, semester, year) VALUES
    (1,  1, 1, 'Fall',   2023),   -- CS101   by Turing
    (2,  1, 2, 'Fall',   2024),   -- CS101   by Hopper   (in progress)
    (3,  2, 1, 'Spring', 2024),   -- CS201   by Turing
    (4,  3, 2, 'Fall',   2024),   -- CS305   by Hopper   (in progress)
    (5,  4, 3, 'Fall',   2023),   -- MATH101 by Lovelace
    (6,  5, 4, 'Spring', 2024),   -- MATH210 by Gauss
    (7,  6, 5, 'Fall',   2024),   -- PHYS101 by Bohr     (in progress)
    (8,  7, 2, 'Spring', 2024),   -- CS410   by Hopper
    (9,  8, 4, 'Fall',   2024),   -- MATH305 by Gauss    (in progress)
    (10, 1, 1, 'Spring', 2024),   -- CS101   by Turing
    (11, 2, 2, 'Fall',   2024);   -- CS201   by Hopper   (in progress)

-- Enrollments (grade NULL = in progress / not yet graded) --------------------
INSERT INTO enrollments (enrollment_id, student_id, offering_id, grade) VALUES
    -- CS101, Fall 2023 (offering 1)
    (1,  1, 1,  'A'),
    (2,  2, 1,  'B+'),
    (3,  5, 1,  'A-'),
    (4,  3, 1,  'B'),
    -- CS101, Fall 2024 (offering 2) -- in progress
    (5,  8, 2,  NULL),
    (6,  4, 2,  NULL),
    -- CS101, Spring 2024 (offering 10)
    (7,  6, 10, 'B-'),
    (8,  7, 10, 'A'),
    -- CS201, Spring 2024 (offering 3)
    (9,  1, 3,  'A-'),
    (10, 5, 3,  'B+'),
    (11, 2, 3,  'A'),
    -- CS305 Database Systems, Fall 2024 (offering 4) -- in progress, 4 students
    (12, 1, 4,  NULL),
    (13, 5, 4,  NULL),
    (14, 2, 4,  NULL),
    (15, 8, 4,  NULL),
    -- MATH101, Fall 2023 (offering 5)
    (16, 3, 5,  'A'),
    (17, 4, 5,  'B'),
    (18, 6, 5,  'C+'),
    -- MATH210, Spring 2024 (offering 6)
    (19, 3, 6,  'A-'),
    (20, 6, 6,  'B'),
    -- PHYS101, Fall 2024 (offering 7) -- in progress
    (21, 4, 7,  NULL),
    (22, 7, 7,  NULL),
    -- CS410 Machine Learning, Spring 2024 (offering 8)
    (23, 5, 8,  'A'),
    (24, 1, 8,  'A-'),
    -- MATH305, Fall 2024 (offering 9) -- in progress
    (25, 3, 9,  NULL),
    (26, 6, 9,  NULL),
    -- CS201, Fall 2024 (offering 11) -- in progress
    (27, 8, 11, NULL),
    (28, 4, 11, NULL);
