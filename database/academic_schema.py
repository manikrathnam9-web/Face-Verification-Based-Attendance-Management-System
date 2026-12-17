import sqlite3


def ensure_academic_schema(connection: sqlite3.Connection) -> None:
    """
    Create and index all normalized academic, classroom, camera, timetable,
    session-attendance, recognition-event, and manual-correction tables
    non-destructively in strict foreign-key dependency order.
    """
    cur = connection.cursor()

    # 1. Departments & Branches
    cur.execute("""
        CREATE TABLE IF NOT EXISTS departments (
            dept_code TEXT PRIMARY KEY,
            dept_name TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS branches (
            branch_code TEXT PRIMARY KEY,
            branch_name TEXT NOT NULL,
            dept_code TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (dept_code) REFERENCES departments(dept_code)
                ON UPDATE CASCADE ON DELETE RESTRICT
        )
    """)

    # 2. Academic Years, Semesters & Sections
    cur.execute("""
        CREATE TABLE IF NOT EXISTS academic_years (
            academic_year TEXT PRIMARY KEY,
            start_year INTEGER,
            end_year INTEGER,
            is_active INTEGER NOT NULL DEFAULT 1
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS semesters (
            semester_code TEXT PRIMARY KEY,
            semester_name TEXT NOT NULL,
            year_number INTEGER NOT NULL DEFAULT 1,
            is_active INTEGER NOT NULL DEFAULT 1
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS sections (
            section_id TEXT PRIMARY KEY,
            section_name TEXT NOT NULL,
            branch_code TEXT,
            semester_code TEXT,
            is_active INTEGER NOT NULL DEFAULT 1,
            FOREIGN KEY (branch_code) REFERENCES branches(branch_code)
                ON UPDATE CASCADE ON DELETE SET NULL,
            FOREIGN KEY (semester_code) REFERENCES semesters(semester_code)
                ON UPDATE CASCADE ON DELETE SET NULL
        )
    """)

    # 3. Authorized Cameras (never stores raw RTSP password plaintext; uses env_secret_key)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS cameras (
            camera_id TEXT PRIMARY KEY,
            camera_name TEXT NOT NULL,
            source_type TEXT NOT NULL,
            classroom_id TEXT DEFAULT NULL,
            device_index INTEGER,
            stream_url TEXT,
            env_secret_key TEXT,
            username_ref TEXT,
            resolution_width INTEGER NOT NULL DEFAULT 640,
            resolution_height INTEGER NOT NULL DEFAULT 480,
            sample_interval_sec REAL NOT NULL DEFAULT 0.5,
            authorization_ref TEXT,
            is_active INTEGER NOT NULL DEFAULT 1,
            health_status TEXT NOT NULL DEFAULT 'UNKNOWN',
            last_checked_at TEXT,
            last_frame_at TEXT,
            last_error TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """)

    # Non-destructive migration for existing cameras table missing classroom_id / last_frame_at
    cur.execute("PRAGMA table_info(cameras)")
    cam_cols = {row[1] for row in cur.fetchall()}
    if "classroom_id" not in cam_cols:
        cur.execute("ALTER TABLE cameras ADD COLUMN classroom_id TEXT DEFAULT NULL")
    if "last_frame_at" not in cam_cols:
        cur.execute("ALTER TABLE cameras ADD COLUMN last_frame_at TEXT DEFAULT NULL")
    cur.execute("""
        CREATE INDEX IF NOT EXISTS idx_cameras_classroom
        ON cameras (classroom_id, is_active)
    """)

    # 4. Classrooms
    cur.execute("""
        CREATE TABLE IF NOT EXISTS classrooms (
            classroom_id TEXT PRIMARY KEY,
            classroom_name TEXT NOT NULL UNIQUE,
            building TEXT NOT NULL,
            floor TEXT NOT NULL,
            capacity INTEGER NOT NULL DEFAULT 60,
            department TEXT NOT NULL,
            branch TEXT,
            section TEXT,
            camera_id TEXT,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (camera_id) REFERENCES cameras(camera_id)
                ON UPDATE CASCADE ON DELETE SET NULL
        )
    """)

    # 5. Faculty & Subjects (faculty.linked_username references users(username) when users table exists)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS faculty (
            faculty_id TEXT PRIMARY KEY,
            full_name TEXT NOT NULL,
            email TEXT,
            phone TEXT,
            department TEXT NOT NULL,
            designation TEXT DEFAULT 'Assistant Professor',
            linked_username TEXT,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS subjects (
            subject_id TEXT PRIMARY KEY,
            subject_code TEXT NOT NULL UNIQUE,
            subject_name TEXT NOT NULL,
            department TEXT NOT NULL,
            branch TEXT,
            semester TEXT,
            credits INTEGER NOT NULL DEFAULT 3,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS faculty_subject_assignments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            faculty_id TEXT NOT NULL,
            subject_id TEXT NOT NULL,
            classroom_id TEXT,
            branch TEXT NOT NULL,
            semester TEXT NOT NULL,
            section TEXT NOT NULL,
            academic_year TEXT NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            FOREIGN KEY (faculty_id) REFERENCES faculty(faculty_id)
                ON UPDATE CASCADE ON DELETE CASCADE,
            FOREIGN KEY (subject_id) REFERENCES subjects(subject_id)
                ON UPDATE CASCADE ON DELETE CASCADE,
            FOREIGN KEY (classroom_id) REFERENCES classrooms(classroom_id)
                ON UPDATE CASCADE ON DELETE SET NULL,
            UNIQUE (faculty_id, subject_id, branch, semester, section, academic_year)
        )
    """)

    # 6. Extended 1:1 Student Academic Profiles (preserves 6-column students compatibility)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS student_academic_profiles (
            student_id TEXT PRIMARY KEY,
            roll_number TEXT,
            full_name TEXT NOT NULL,
            department TEXT NOT NULL,
            branch TEXT,
            academic_year TEXT,
            current_year TEXT,
            semester TEXT,
            section TEXT,
            email TEXT,
            phone TEXT,
            photo_path TEXT,
            consent_status TEXT NOT NULL DEFAULT 'yes',
            account_status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (student_id) REFERENCES students(student_id)
                ON UPDATE CASCADE ON DELETE CASCADE
        )
    """)

    cur.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS uq_student_roll_number
        ON student_academic_profiles (LOWER(roll_number))
        WHERE roll_number IS NOT NULL AND roll_number != ''
    """)
    cur.execute("""
        CREATE INDEX IF NOT EXISTS idx_student_cohort
        ON student_academic_profiles (branch, current_year, semester, section, account_status)
    """)

    # 7. Timetable Slots & Attendance Sessions
    cur.execute("""
        CREATE TABLE IF NOT EXISTS timetable_slots (
            slot_id TEXT PRIMARY KEY,
            day_of_week TEXT NOT NULL,
            start_time TEXT NOT NULL,
            end_time TEXT NOT NULL,
            classroom_id TEXT NOT NULL,
            subject_id TEXT NOT NULL,
            faculty_id TEXT NOT NULL,
            branch TEXT NOT NULL,
            current_year TEXT NOT NULL,
            semester TEXT NOT NULL,
            section TEXT NOT NULL,
            academic_year TEXT NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            FOREIGN KEY (classroom_id) REFERENCES classrooms(classroom_id)
                ON UPDATE CASCADE ON DELETE CASCADE,
            FOREIGN KEY (subject_id) REFERENCES subjects(subject_id)
                ON UPDATE CASCADE ON DELETE CASCADE,
            FOREIGN KEY (faculty_id) REFERENCES faculty(faculty_id)
                ON UPDATE CASCADE ON DELETE CASCADE
        )
    """)
    cur.execute("""
        CREATE INDEX IF NOT EXISTS idx_timetable_faculty_day
        ON timetable_slots (faculty_id, day_of_week, is_active)
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS attendance_sessions (
            session_id TEXT PRIMARY KEY,
            slot_id TEXT,
            classroom_id TEXT NOT NULL,
            subject_id TEXT NOT NULL,
            faculty_id TEXT NOT NULL,
            branch TEXT NOT NULL,
            current_year TEXT NOT NULL,
            semester TEXT NOT NULL,
            section TEXT NOT NULL,
            academic_year TEXT,
            session_date TEXT NOT NULL,
            start_time TEXT NOT NULL,
            end_time TEXT,
            started_by TEXT NOT NULL,
            closed_by TEXT,
            closed_at TEXT,
            status TEXT NOT NULL DEFAULT 'ACTIVE',
            notes TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY (slot_id) REFERENCES timetable_slots(slot_id)
                ON UPDATE CASCADE ON DELETE SET NULL,
            FOREIGN KEY (classroom_id) REFERENCES classrooms(classroom_id)
                ON UPDATE CASCADE ON DELETE RESTRICT,
            FOREIGN KEY (subject_id) REFERENCES subjects(subject_id)
                ON UPDATE CASCADE ON DELETE RESTRICT,
            FOREIGN KEY (faculty_id) REFERENCES faculty(faculty_id)
                ON UPDATE CASCADE ON DELETE RESTRICT
        )
    """)
    cur.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS uq_active_classroom_session
        ON attendance_sessions (classroom_id)
        WHERE status = 'ACTIVE'
    """)
    cur.execute("""
        CREATE INDEX IF NOT EXISTS idx_sessions_date_faculty
        ON attendance_sessions (session_date, faculty_id, status)
    """)

    # 8. Recognition Events (including Uncertain faculty review queue) & Corrections Audit
    cur.execute("""
        CREATE TABLE IF NOT EXISTS recognition_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            classroom_id TEXT,
            camera_id TEXT,
            event_time TEXT NOT NULL,
            candidate_student_id TEXT,
            second_student_id TEXT,
            similarity_score REAL NOT NULL,
            second_score REAL DEFAULT 0.0,
            score_margin REAL DEFAULT 0.0,
            event_status TEXT NOT NULL,
            review_status TEXT NOT NULL DEFAULT 'PENDING',
            reviewed_by TEXT,
            reviewed_at TEXT,
            notes TEXT,
            FOREIGN KEY (session_id) REFERENCES attendance_sessions(session_id)
                ON UPDATE CASCADE ON DELETE CASCADE,
            FOREIGN KEY (candidate_student_id) REFERENCES students(student_id)
                ON UPDATE CASCADE ON DELETE SET NULL
        )
    """)
    cur.execute("""
        CREATE INDEX IF NOT EXISTS idx_rec_events_session_review
        ON recognition_events (session_id, event_status, review_status)
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS attendance_corrections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            attendance_id INTEGER,
            session_id TEXT NOT NULL,
            student_id TEXT NOT NULL,
            original_status TEXT NOT NULL,
            new_status TEXT NOT NULL,
            reason TEXT NOT NULL,
            corrected_by TEXT NOT NULL,
            corrected_at TEXT NOT NULL,
            FOREIGN KEY (attendance_id) REFERENCES attendance(id)
                ON UPDATE CASCADE ON DELETE SET NULL,
            FOREIGN KEY (session_id) REFERENCES attendance_sessions(session_id)
                ON UPDATE CASCADE ON DELETE CASCADE,
            FOREIGN KEY (student_id) REFERENCES students(student_id)
                ON UPDATE CASCADE ON DELETE CASCADE
        )
    """)

    # Backfill cameras.classroom_id from legacy classrooms.camera_id assignments safely
    cur.execute("""
        UPDATE cameras
        SET classroom_id = (
            SELECT c.classroom_id FROM classrooms c
            WHERE c.camera_id = cameras.camera_id
            LIMIT 1
        )
        WHERE (classroom_id IS NULL OR classroom_id = '')
          AND EXISTS (SELECT 1 FROM classrooms c WHERE c.camera_id = cameras.camera_id)
    """)

    connection.commit()
