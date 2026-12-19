import os
import sqlite3
from datetime import datetime, timedelta


def is_public_demo_mode() -> bool:
    """Return True when PUBLIC_DEMO_MODE is enabled for read-only public cloud hosting."""
    return os.getenv("PUBLIC_DEMO_MODE", "false").strip().lower() in ("true", "1", "yes")


def demo_write_guard(action_name: str) -> dict | None:
    """Block persistent biometric, attendance, or user mutations in public demo mode."""
    if not is_public_demo_mode():
        return None
    return {
        "success": False,
        "demo_blocked": True,
        "status": "DEMO_READ_ONLY",
        "message": (
            f"Public Demo Mode: '{action_name}' is disabled in the read-only synthetic sandbox. "
            "Run the project locally for live webcam enrollment, camera streaming, and database writes."
        ),
    }


def seed_synthetic_demo_dataset(db_path: str) -> None:
    """
    Populate clearly labeled synthetic demonstration records when PUBLIC_DEMO_MODE=true.
    Idempotent: runs only if the target database has zero students and zero classrooms.
    Never writes real student information or real facial photographs.
    """
    if not is_public_demo_mode() or not db_path:
        return

    conn = sqlite3.connect(db_path, timeout=10.0)
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        cur = conn.cursor()
        stu_cnt = cur.execute("SELECT COUNT(*) FROM students").fetchone()[0]
        cls_cnt = cur.execute("SELECT COUNT(*) FROM classrooms").fetchone()[0]
        if stu_cnt > 0 or cls_cnt > 0:
            return

        now_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        today_str = datetime.now().strftime("%Y-%m-%d")
        yesterday_str = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")

        cur.execute(
            "INSERT OR IGNORE INTO departments (dept_code, dept_name, created_at) VALUES (?, ?, ?)",
            ("CSE", "Computer Science & Engineering", now_ts),
        )
        cur.execute(
            "INSERT OR IGNORE INTO branches (branch_code, branch_name, dept_code, created_at) VALUES (?, ?, ?, ?)",
            ("CSE-DS", "CSE (Data Science)", "CSE", now_ts),
        )
        cur.execute(
            "INSERT OR IGNORE INTO academic_years (academic_year, start_year, end_year, is_active) VALUES (?, ?, ?, 1)",
            ("2023-2027", 2023, 2027),
        )
        cur.execute(
            "INSERT OR IGNORE INTO semesters (semester_code, semester_name, year_number, is_active) VALUES (?, ?, ?, 1)",
            ("7", "Semester 7", 4),
        )
        cur.execute(
            "INSERT OR IGNORE INTO sections (section_id, section_name, branch_code, semester_code, is_active) VALUES (?, ?, ?, ?, 1)",
            ("A", "Section A", "CSE-DS", "7"),
        )
        cur.execute(
            """
            INSERT OR IGNORE INTO cameras (
                camera_id, camera_name, source_type, classroom_id, stream_url,
                resolution_width, resolution_height, sample_interval_sec,
                authorization_ref, is_active, health_status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, 640, 480, 0.5, ?, 1, 'UNKNOWN', ?, ?)
            """,
            (
                "CAM_DEMO_101",
                "Demo Virtual Classroom Stream",
                "RTSP",
                "CR_DEMO_101",
                "rtsp://demo-sandbox.invalid:554/stream1",
                "DEMO-SANDBOX-ONLY",
                now_ts,
                now_ts,
            ),
        )
        cur.execute(
            """
            INSERT OR IGNORE INTO classrooms (
                classroom_id, classroom_name, building, floor, capacity,
                department, branch, section, camera_id, is_active, created_at, updated_at
            ) VALUES (?, ?, ?, ?, 60, ?, ?, ?, ?, 1, ?, ?)
            """,
            ("CR_DEMO_101", "Demo Smart Classroom 101", "Demo Block", "1st Floor", "CSE", "CSE-DS", "A", "CAM_DEMO_101", now_ts, now_ts),
        )
        demo_fac_user = os.getenv("DEMO_FACULTY_USERNAME", "demo_faculty").strip().lower() or "demo_faculty"
        cur.execute(
            """
            INSERT OR IGNORE INTO faculty (
                faculty_id, full_name, email, department, designation, linked_username, is_active, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)
            """,
            ("FAC_DEMO_01", "Dr. A. Demo (Synthetic)", "faculty.demo@example.invalid", "CSE-DS", "Professor", demo_fac_user, now_ts, now_ts),
        )
        cur.execute(
            """
            INSERT OR IGNORE INTO subjects (
                subject_id, subject_code, subject_name, department, branch, semester, credits, is_active, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, 4, 1, ?)
            """,
            ("SUB_DEMO_AI", "CS701D", "Applied AI & Computer Vision (Demo)", "CSE", "CSE-DS", "7", now_ts),
        )
        cur.execute(
            """
            INSERT OR IGNORE INTO faculty_subject_assignments (
                faculty_id, subject_id, classroom_id, branch, semester, section, academic_year, is_active, created_at
            ) VALUES ('FAC_DEMO_01', 'SUB_DEMO_AI', 'CR_DEMO_101', 'CSE-DS', '7', 'A', '2023-2027', 1, ?)
            """,
            (now_ts,),
        )

        demo_students = [
            ("DEMO_01", "23DEMO01", "Aarav Demo (Synthetic)"),
            ("DEMO_02", "23DEMO02", "Diya Demo (Synthetic)"),
            ("DEMO_03", "23DEMO03", "Rohan Demo (Synthetic)"),
        ]
        for sid, roll, sname in demo_students:
            cur.execute(
                "INSERT OR IGNORE INTO students (student_id, name, department, year, consent_status, created_at) VALUES (?, ?, ?, ?, 'yes', ?)",
                (sid, sname, "CSE-DS", "4", now_ts),
            )
            cur.execute(
                """
                INSERT OR IGNORE INTO student_academic_profiles (
                    student_id, roll_number, full_name, department, branch,
                    academic_year, current_year, semester, section,
                    consent_status, account_status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, '2023-2027', '4', '7', 'A', 'yes', 'active', ?, ?)
                """,
                (sid, roll, sname, "CSE-DS", "CSE-DS", now_ts, now_ts),
            )

        ses_id = "SES_DEMO_SANDBOX_01"
        cur.execute(
            """
            INSERT OR IGNORE INTO attendance_sessions (
                session_id, classroom_id, subject_id, faculty_id,
                branch, current_year, semester, section, academic_year,
                session_date, start_time, end_time, started_by, closed_by, closed_at,
                status, notes, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '09:00:00', '09:50:00', 'demo', 'demo', ?, 'CLOSED', ?, ?)
            """,
            (
                ses_id, "CR_DEMO_101", "SUB_DEMO_AI", "FAC_DEMO_01",
                "CSE-DS", "4", "7", "A", "2023-2027",
                yesterday_str, now_ts, "Synthetic public demo session", now_ts,
            ),
        )

        sample_rows = [
            ("DEMO_01", "Aarav Demo (Synthetic)", 0.89, "VERIFIED", yesterday_str, "09:04:12", "PRESENT"),
            ("DEMO_02", "Diya Demo (Synthetic)", 0.84, "VERIFIED", yesterday_str, "09:22:40", "LATE"),
            ("DEMO_03", "Rohan Demo (Synthetic)", 0.0, "ABSENT", yesterday_str, "09:50:00", "ABSENT"),
        ]
        for sid, sname, score, vstat, adate, etime, astat in sample_rows:
            cur.execute(
                """
                INSERT OR IGNORE INTO attendance (
                    student_id, name, department, similarity_score, verification_status,
                    attendance_date, entry_time, session_id, classroom_id, subject_id,
                    faculty_id, attendance_status, source
                ) VALUES (?, ?, 'CSE-DS', ?, ?, ?, ?, ?, 'CR_DEMO_101', 'SUB_DEMO_AI', 'FAC_DEMO_01', ?, 'DEMO_SYNTHETIC')
                """,
                (sid, sname, score, vstat, adate, etime, ses_id, astat),
            )

        conn.commit()
    finally:
        conn.close()
