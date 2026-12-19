import math
import os
import sqlite3
from datetime import datetime

from database.academic_schema import ensure_academic_schema
from app.demo_mode import demo_write_guard
from app.runtime_config import get_database_path, get_storage_root

# Database path configuration (supports STORAGE_ROOT & ATTENDANCE_DB_PATH)
DATABASE_DIR = os.path.join(get_storage_root(), "database")
DATABASE_PATH = get_database_path()


def get_connection():
    """Returns a SQLite connection to attendance.db with foreign keys enabled."""
    db_dir = os.path.dirname(DATABASE_PATH) or DATABASE_DIR
    os.makedirs(db_dir, exist_ok=True)
    conn = sqlite3.connect(DATABASE_PATH, timeout=10.0)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    return conn


def backup_database(backup_path: str = None) -> str | None:
    """Create an online SQLite backup of DATABASE_PATH if it exists."""
    if not os.path.exists(DATABASE_PATH):
        return None
    if backup_path is None:
        db_dir = os.path.dirname(DATABASE_PATH) or DATABASE_DIR
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_path = os.path.join(db_dir, f"attendance_backup_{ts}.db")
    os.makedirs(os.path.dirname(backup_path) or ".", exist_ok=True)
    src = sqlite3.connect(DATABASE_PATH, timeout=10.0)
    dst = sqlite3.connect(backup_path)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return backup_path


def _ensure_attendance_extension_columns(cursor) -> None:
    """Safely add multi-classroom session columns to attendance if missing."""
    cursor.execute("PRAGMA table_info(attendance)")
    cols = {row[1] for row in cursor.fetchall()}
    additions = [
        ("session_id", "TEXT DEFAULT NULL"),
        ("classroom_id", "TEXT DEFAULT NULL"),
        ("subject_id", "TEXT DEFAULT NULL"),
        ("faculty_id", "TEXT DEFAULT NULL"),
        ("attendance_status", "TEXT DEFAULT NULL"),
        ("source", "TEXT DEFAULT 'FACE_RECOGNITION'"),
    ]
    for col_name, col_def in additions:
        if col_name not in cols:
            cursor.execute(f"ALTER TABLE attendance ADD COLUMN {col_name} {col_def}")


def _ensure_attendance_indexes(cursor) -> None:
    """Create lookup and DB-level uniqueness indexes for legacy and session attendance."""
    _ensure_attendance_extension_columns(cursor)

    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_attendance_student_date
        ON attendance (student_id, attendance_date, verification_status)
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_attendance_date
        ON attendance (attendance_date)
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_attendance_session
        ON attendance (session_id, attendance_status)
    """)

    # Preserve daily uniqueness strictly for legacy non-session records (session_id IS NULL)
    cursor.execute(
        "SELECT sql FROM sqlite_master WHERE type='index' AND name='uq_attendance_verified_student_date'"
    )
    row = cursor.fetchone()
    if row is None or not row[0] or "session_id IS NULL" not in row[0]:
        cursor.execute("DROP INDEX IF EXISTS uq_attendance_verified_student_date")
        cursor.execute("""
            CREATE UNIQUE INDEX uq_attendance_verified_student_date
            ON attendance (student_id, attendance_date)
            WHERE verification_status = 'VERIFIED' AND session_id IS NULL
        """)

    # Enforce per-session uniqueness when attendance belongs to a classroom session
    cursor.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS uq_attendance_student_session
        ON attendance (student_id, session_id)
        WHERE session_id IS NOT NULL
    """)


def migrate_database(connection: sqlite3.Connection) -> bool:
    """
    Safely migrate a legacy attendance table lacking FOREIGN KEY constraints
    without deleting or altering existing student or attendance records.
    Returns True if migration was executed, False if schema was already current.
    """
    cur = connection.cursor()
    cur.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='attendance'"
    )
    if cur.fetchone() is None:
        return False

    cur.execute("PRAGMA foreign_key_list(attendance)")
    fk_rows = cur.fetchall()
    if fk_rows:
        _ensure_attendance_indexes(cur)
        connection.commit()
        return False

    # Verify existing data integrity before swapping table
    cur.execute("""
        SELECT COUNT(*) FROM attendance
        WHERE student_id NOT IN (SELECT student_id FROM students)
    """)
    orphan_count = cur.fetchone()[0]
    if orphan_count > 0:
        raise RuntimeError(
            f"Migration aborted: found {orphan_count} orphan attendance row(s) referencing missing students."
        )

    cur.execute("""
        SELECT student_id, attendance_date, COUNT(*) AS cnt
        FROM attendance
        WHERE verification_status = 'VERIFIED'
        GROUP BY student_id, attendance_date
        HAVING cnt > 1
    """)
    dup_rows = cur.fetchall()
    if dup_rows:
        raise RuntimeError(
            f"Migration aborted: found duplicate VERIFIED attendance rows for {dup_rows}."
        )

    connection.execute("PRAGMA foreign_keys = OFF")
    try:
        connection.execute("BEGIN IMMEDIATE")
        cur = connection.cursor()

        cur.execute("""
            CREATE TABLE attendance_migrated (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id TEXT NOT NULL,
                name TEXT NOT NULL,
                department TEXT NOT NULL,
                attendance_date TEXT NOT NULL,
                entry_time TEXT NOT NULL,
                similarity_score REAL NOT NULL,
                verification_status TEXT NOT NULL,
                FOREIGN KEY (student_id) REFERENCES students(student_id)
                    ON UPDATE CASCADE ON DELETE RESTRICT
            )
        """)

        cur.execute("""
            INSERT INTO attendance_migrated (
                id, student_id, name, department, attendance_date,
                entry_time, similarity_score, verification_status
            )
            SELECT
                id, student_id, name, department, attendance_date,
                entry_time, similarity_score, verification_status
            FROM attendance
        """)

        cur.execute("DROP TABLE attendance")
        cur.execute("ALTER TABLE attendance_migrated RENAME TO attendance")
        _ensure_attendance_indexes(cur)

        cur.execute("PRAGMA foreign_key_check(attendance)")
        fk_violations = cur.fetchall()
        if fk_violations:
            raise RuntimeError(f"Foreign key check failed during migration: {fk_violations}")

        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.execute("PRAGMA foreign_keys = ON")

    return True


def create_database():
    """Initializes and migrates SQLite schema for students and attendance tables."""
    connection = get_connection()
    try:
        cursor = connection.cursor()

        # Students registry table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS students (
                student_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                department TEXT NOT NULL,
                year TEXT NOT NULL,
                consent_status TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)

        # Attendance logs table with Foreign Key constraint
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS attendance (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id TEXT NOT NULL,
                name TEXT NOT NULL,
                department TEXT NOT NULL,
                attendance_date TEXT NOT NULL,
                entry_time TEXT NOT NULL,
                similarity_score REAL NOT NULL,
                verification_status TEXT NOT NULL,
                FOREIGN KEY (student_id) REFERENCES students(student_id)
                    ON UPDATE CASCADE ON DELETE RESTRICT
            )
        """)
        connection.commit()

        # Migrate legacy table if needed and ensure all indexes / unique constraint exist
        migrated = migrate_database(connection)
        if not migrated:
            _ensure_attendance_indexes(connection.cursor())
            connection.commit()

        # Initialize normalized academic, classroom, camera, timetable, and session schema
        ensure_academic_schema(connection)
    finally:
        connection.close()


def has_attended_today(student_id: str, target_date: str = None) -> bool:
    """
    Check if a student already has a VERIFIED attendance record for the specified date.
    Defaults to today's local date.
    """
    if not student_id or not str(student_id).strip():
        return False
    if target_date is None:
        target_date = datetime.now().strftime("%Y-%m-%d")

    connection = None
    try:
        connection = get_connection()
        cursor = connection.cursor()
        cols = {row[1] for row in cursor.execute("PRAGMA table_info(attendance)").fetchall()}
        if "session_id" in cols:
            cursor.execute("""
                SELECT id FROM attendance
                WHERE student_id = ?
                AND attendance_date = ?
                AND verification_status = 'VERIFIED'
                AND session_id IS NULL
            """, (str(student_id).strip(), target_date))
        else:
            cursor.execute("""
                SELECT id FROM attendance
                WHERE student_id = ?
                AND attendance_date = ?
                AND verification_status = 'VERIFIED'
            """, (str(student_id).strip(), target_date))
        record = cursor.fetchone()
        return record is not None
    except sqlite3.Error as exc:
        print(f"[Attendance] Database error in has_attended_today: {exc}")
        return False
    finally:
        if connection is not None:
            connection.close()


def has_attended_session(student_id: str, session_id: str) -> bool:
    """Check if a student already has an attendance entry for a specific classroom session."""
    if not student_id or not str(student_id).strip() or not session_id or not str(session_id).strip():
        return False
    connection = None
    try:
        connection = get_connection()
        cursor = connection.cursor()
        cursor.execute("""
            SELECT id FROM attendance
            WHERE student_id = ? AND session_id = ?
        """, (str(student_id).strip(), str(session_id).strip()))
        return cursor.fetchone() is not None
    except sqlite3.Error as exc:
        print(f"[Attendance] Database error in has_attended_session: {exc}")
        return False
    finally:
        if connection is not None:
            connection.close()


def record_attendance(
    student_id,
    name,
    department,
    similarity_score,
    verification_status="VERIFIED",
    attendance_date: str = None,
    entry_time: str = None,
    session_id: str = None,
    classroom_id: str = None,
    subject_id: str = None,
    faculty_id: str = None,
    attendance_status: str = None,
    source: str = "FACE_RECOGNITION",
):
    """
    Record attendance into the database atomically.
    - For legacy daily mode (session_id is None): strictly requires verification_status='VERIFIED'
      and enforces unique (student_id, attendance_date).
    - For classroom session mode (session_id is provided): accepts verified automated recognition
      or explicit session finalization/manual statuses ('VERIFIED', 'MANUALLY_VERIFIED', 'ABSENT'),
      enforcing unique (student_id, session_id) so students can attend multiple classes per day.
    - Rejects REJECTED / UNCERTAIN / FAILED checks from creating attendance rows.
    """
    demo_blocked = demo_write_guard("attendance recording")
    if demo_blocked is not None:
        return demo_blocked

    status_norm = str(verification_status or "").strip().upper()
    session_clean = str(session_id).strip() if session_id is not None and str(session_id).strip() else None

    if session_clean is None:
        if status_norm != "VERIFIED":
            return {
                "success": False,
                "status": "REJECTED",
                "message": f"Only VERIFIED verifications may record attendance (got '{status_norm}').",
                "student_id": student_id,
            }
        att_status_final = str(attendance_status or "PRESENT").strip().upper()
    else:
        if status_norm not in ("VERIFIED", "MANUALLY_VERIFIED", "ABSENT"):
            return {
                "success": False,
                "status": "REJECTED",
                "message": f"Invalid verification status for session attendance: '{status_norm}'.",
                "student_id": student_id,
            }
        default_att_status = "ABSENT" if status_norm == "ABSENT" else ("MANUALLY_VERIFIED" if status_norm == "MANUALLY_VERIFIED" else "PRESENT")
        att_status_final = str(attendance_status or default_att_status).strip().upper()
        if att_status_final not in ("PRESENT", "LATE", "ABSENT", "MANUALLY_VERIFIED"):
            return {
                "success": False,
                "status": "ERROR",
                "message": f"Invalid attendance_status '{att_status_final}'.",
                "student_id": student_id,
            }

    student_id = "" if student_id is None else str(student_id).strip()
    name = "" if name is None else str(name).strip()
    department = "" if department is None else str(department).strip()

    if not student_id or not name or not department:
        return {
            "success": False,
            "status": "ERROR",
            "message": "Invalid attendance payload: student_id, name, and department are required.",
        }

    try:
        score_val = float(similarity_score)
    except (TypeError, ValueError):
        return {
            "success": False,
            "status": "ERROR",
            "message": "Invalid similarity_score: must be a finite number.",
        }
    if not math.isfinite(score_val):
        return {
            "success": False,
            "status": "ERROR",
            "message": "Invalid similarity_score: NaN or infinite score rejected.",
        }

    now = datetime.now()
    if attendance_date is None:
        attendance_date = now.strftime("%Y-%m-%d")
    else:
        try:
            datetime.strptime(attendance_date, "%Y-%m-%d")
        except ValueError:
            return {
                "success": False,
                "status": "ERROR",
                "message": f"Invalid attendance_date '{attendance_date}': expected YYYY-MM-DD.",
            }

    if entry_time is None:
        entry_time = now.strftime("%H:%M:%S")
    else:
        try:
            datetime.strptime(entry_time, "%H:%M:%S")
        except ValueError:
            return {
                "success": False,
                "status": "ERROR",
                "message": f"Invalid entry_time '{entry_time}': expected HH:MM:SS.",
            }

    try:
        create_database()
    except Exception as exc:
        print(f"[Attendance] Database initialization/migration error: {exc}")
        return {
            "success": False,
            "status": "ERROR",
            "message": f"Database initialization error: {exc}",
            "student_id": student_id,
        }

    connection = None
    try:
        connection = get_connection()
        connection.execute("BEGIN IMMEDIATE")
        cursor = connection.cursor()

        # Verify student exists in registry (FK enforcement + clear error message)
        cursor.execute(
            "SELECT student_id FROM students WHERE student_id = ?",
            (student_id,),
        )
        if cursor.fetchone() is None:
            connection.rollback()
            return {
                "success": False,
                "status": "ERROR",
                "message": f"Student '{student_id}' does not exist in students registry.",
                "student_id": student_id,
            }

        # Atomic duplicate check inside BEGIN IMMEDIATE transaction
        if session_clean is not None:
            cursor.execute("""
                SELECT id FROM attendance
                WHERE student_id = ? AND session_id = ?
            """, (student_id, session_clean))
        else:
            cursor.execute("""
                SELECT id FROM attendance
                WHERE student_id = ?
                AND attendance_date = ?
                AND verification_status = 'VERIFIED'
                AND session_id IS NULL
            """, (student_id, attendance_date))
        if cursor.fetchone() is not None:
            connection.rollback()
            msg = (
                f"Attendance already logged for {student_id} in session {session_clean}."
                if session_clean else
                f"Attendance already logged for {student_id} on {attendance_date}."
            )
            print(f"[Attendance] {msg}")
            return {
                "success": False,
                "status": "DUPLICATE",
                "message": msg,
                "student_id": student_id,
                "name": name,
                "date": attendance_date,
                "time": entry_time,
                "session_id": session_clean,
            }

        cursor.execute("""
            INSERT INTO attendance (
                student_id,
                name,
                department,
                attendance_date,
                entry_time,
                similarity_score,
                verification_status,
                session_id,
                classroom_id,
                subject_id,
                faculty_id,
                attendance_status,
                source
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            student_id,
            name,
            department,
            attendance_date,
            entry_time,
            score_val,
            status_norm,
            session_clean,
            classroom_id,
            subject_id,
            faculty_id,
            att_status_final,
            str(source or "FACE_RECOGNITION").strip().upper(),
        ))

        connection.commit()
        inserted_id = cursor.lastrowid
    except sqlite3.IntegrityError as exc:
        if connection is not None:
            try:
                connection.rollback()
            except sqlite3.Error:
                pass
        # Check if integrity error came from unique index collision
        if session_clean is not None or has_attended_today(student_id, attendance_date):
            return {
                "success": False,
                "status": "DUPLICATE",
                "message": (
                    f"Attendance already logged for {student_id} in session {session_clean}."
                    if session_clean else
                    f"Attendance already logged for {student_id} on {attendance_date}."
                ),
                "student_id": student_id,
                "name": name,
                "date": attendance_date,
                "time": entry_time,
                "session_id": session_clean,
            }
        print(f"[Attendance] Integrity error recording attendance for {student_id}: {exc}")
        return {
            "success": False,
            "status": "ERROR",
            "message": f"Database integrity error: {exc}",
            "student_id": student_id,
        }
    except sqlite3.Error as exc:
        if connection is not None:
            try:
                connection.rollback()
            except sqlite3.Error:
                pass
        print(f"[Attendance] Database error recording attendance for {student_id}: {exc}")
        return {
            "success": False,
            "status": "ERROR",
            "message": f"Database error: {exc}",
            "student_id": student_id,
        }
    finally:
        if connection is not None:
            connection.close()

    print(f"[Attendance] Successfully recorded VERIFIED for {student_id} ({name}) at {entry_time}.")
    return {
        "success": True,
        "status": "RECORDED",
        "record_id": inserted_id,
        "student_id": student_id,
        "name": name,
        "department": department,
        "date": attendance_date,
        "time": entry_time,
        "similarity_score": round(score_val, 4),
        "verification_status": status_norm,
        "attendance_status": att_status_final,
        "session_id": session_clean,
        "classroom_id": classroom_id,
        "subject_id": subject_id,
        "faculty_id": faculty_id,
    }


def get_all_registered_students():
    """Retrieve all students registered in the database."""
    create_database()
    connection = get_connection()
    try:
        cursor = connection.cursor()
        cursor.execute("""
            SELECT student_id, name, department, year, consent_status, created_at
            FROM students
            ORDER BY student_id ASC
        """)
        return cursor.fetchall()
    finally:
        connection.close()


def get_all_attendance_records():
    """Retrieve all attendance entries ordered chronologically."""
    create_database()
    connection = get_connection()
    try:
        cursor = connection.cursor()
        cursor.execute("""
            SELECT id, student_id, name, department, attendance_date, entry_time, similarity_score, verification_status
            FROM attendance
            ORDER BY attendance_date DESC, entry_time DESC
        """)
        return cursor.fetchall()
    finally:
        connection.close()


if __name__ == "__main__":
    create_database()
    students = get_all_registered_students()
    print("Registered students:", len(students))
    records = get_all_attendance_records()
    print("Attendance records:", len(records))