import os
import re
import sqlite3
import uuid
from datetime import datetime, timedelta

import app.attendance as attendance
import app.academic_manager as academic
from app.demo_mode import demo_write_guard

DAYS_OF_WEEK = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
TIME_PATTERN = re.compile(r"^\d{2}:\d{2}(:\d{2})?$")
MANUAL_STATUSES = ("PRESENT", "LATE", "ABSENT", "MANUALLY_VERIFIED")


def _clean(val) -> str:
    return " ".join(str(val or "").strip().split())


def _now_ts() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _norm_time(val: str) -> str | None:
    s = str(val or "").strip()
    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            return datetime.strptime(s, fmt).strftime("%H:%M:%S")
        except ValueError:
            continue
    return None


# ------------------------------------------------------------------
# Phase 9: Timetable Scheduling & Conflict Validation
# ------------------------------------------------------------------
def create_timetable_slot(
    day_of_week: str,
    start_time: str,
    end_time: str,
    classroom_id: str,
    subject_id: str,
    faculty_id: str,
    branch: str,
    current_year: str,
    semester: str,
    section: str,
    academic_year: str,
    slot_id: str = None,
    actor_role: str = "admin",
) -> dict:
    if str(actor_role or "").strip().lower() != "admin":
        return {"success": False, "message": "Access denied: Administrator privileges required."}

    day = _clean(day_of_week).title()
    if day not in DAYS_OF_WEEK:
        return {"success": False, "message": f"Invalid day_of_week '{day_of_week}'."}

    st_t = _norm_time(start_time)
    en_t = _norm_time(end_time)
    if not st_t or not en_t or en_t <= st_t:
        return {"success": False, "message": "Valid start_time and end_time (end_time > start_time) are required."}

    cid = _clean(classroom_id).upper()
    sid = _clean(subject_id).upper()
    fid = _clean(faculty_id).upper()
    br = _clean(branch)
    cy = _clean(current_year)
    sem = _clean(semester)
    sec = _clean(section)
    ay = _clean(academic_year)
    if not all((cid, sid, fid, br, cy, sem, sec, ay)):
        return {"success": False, "message": "Classroom, subject, faculty, branch, year, semester, section, and academic year are required."}

    slot_key = _clean(slot_id).upper() or f"SLOT_{uuid.uuid4().hex[:8].upper()}"
    attendance.create_database()
    conn = attendance.get_connection()
    try:
        cur = conn.cursor()
        # Check classroom schedule overlap
        cur.execute(
            """
            SELECT slot_id, start_time, end_time FROM timetable_slots
            WHERE classroom_id = ? AND day_of_week = ? AND is_active = 1
              AND NOT (end_time <= ? OR start_time >= ?)
            """,
            (cid, day, st_t, en_t),
        )
        c_conflict = cur.fetchone()
        if c_conflict:
            return {
                "success": False,
                "message": f"Classroom '{cid}' has a conflicting timetable slot ({c_conflict[0]}: {c_conflict[1]}-{c_conflict[2]}).",
            }

        # Check faculty schedule overlap
        cur.execute(
            """
            SELECT slot_id, start_time, end_time FROM timetable_slots
            WHERE faculty_id = ? AND day_of_week = ? AND is_active = 1
              AND NOT (end_time <= ? OR start_time >= ?)
            """,
            (fid, day, st_t, en_t),
        )
        f_conflict = cur.fetchone()
        if f_conflict:
            return {
                "success": False,
                "message": f"Faculty '{fid}' has a conflicting timetable slot ({f_conflict[0]}: {f_conflict[1]}-{f_conflict[2]}).",
            }

        cur.execute(
            """
            INSERT INTO timetable_slots (
                slot_id, day_of_week, start_time, end_time,
                classroom_id, subject_id, faculty_id,
                branch, current_year, semester, section, academic_year,
                is_active, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
            """,
            (slot_key, day, st_t, en_t, cid, sid, fid, br, cy, sem, sec, ay, _now_ts()),
        )
        conn.commit()
        return {"success": True, "slot_id": slot_key, "message": f"Timetable slot '{slot_key}' created ({day} {st_t}-{en_t})."}
    except sqlite3.IntegrityError as exc:
        return {"success": False, "message": f"Timetable creation failed (missing reference or duplicate): {exc}"}
    finally:
        conn.close()


def list_timetable_slots(
    faculty_id: str = None,
    classroom_id: str = None,
    day_of_week: str = None,
    branch: str = None,
    section: str = None,
) -> list[dict]:
    attendance.create_database()
    conn = attendance.get_connection()
    try:
        clauses, params = ["t.is_active = 1"], []
        if faculty_id:
            clauses.append("t.faculty_id = ?")
            params.append(_clean(faculty_id).upper())
        if classroom_id:
            clauses.append("t.classroom_id = ?")
            params.append(_clean(classroom_id).upper())
        if day_of_week:
            clauses.append("t.day_of_week = ?")
            params.append(_clean(day_of_week).title())
        if branch and branch != "All":
            clauses.append("t.branch = ?")
            params.append(branch)
        if section and section != "All":
            clauses.append("t.section = ?")
            params.append(section)

        where_sql = f"WHERE {' AND '.join(clauses)}"
        rows = conn.execute(
            f"""
            SELECT t.slot_id, t.day_of_week, t.start_time, t.end_time,
                   t.classroom_id, c.classroom_name, COALESCE(c.camera_id, ''),
                   t.subject_id, s.subject_code, s.subject_name,
                   t.faculty_id, f.full_name,
                   t.branch, t.current_year, t.semester, t.section, t.academic_year
            FROM timetable_slots t
            JOIN classrooms c ON t.classroom_id = c.classroom_id
            JOIN subjects s ON t.subject_id = s.subject_id
            JOIN faculty f ON t.faculty_id = f.faculty_id
            {where_sql}
            ORDER BY t.day_of_week, t.start_time
            """,
            params,
        ).fetchall()
        return [
            {
                "slot_id": r[0], "day_of_week": r[1], "start_time": r[2], "end_time": r[3],
                "classroom_id": r[4], "classroom_name": r[5], "camera_id": r[6],
                "subject_id": r[7], "subject_code": r[8], "subject_name": r[9],
                "faculty_id": r[10], "faculty_name": r[11],
                "branch": r[12], "current_year": r[13], "semester": r[14],
                "section": r[15], "academic_year": r[16],
            }
            for r in rows
        ]
    finally:
        conn.close()


def get_today_timetable(faculty_id: str = None, target_date: datetime = None) -> list[dict]:
    dt = target_date or datetime.now()
    day_name = dt.strftime("%A")
    return list_timetable_slots(faculty_id=faculty_id, day_of_week=day_name)


# ------------------------------------------------------------------
# Phase 10: Session-Based Automated Attendance Lifecycle
# ------------------------------------------------------------------
def start_attendance_session(
    classroom_id: str,
    subject_id: str,
    faculty_id: str,
    branch: str,
    current_year: str,
    semester: str,
    section: str,
    academic_year: str = None,
    slot_id: str = None,
    session_date: str = None,
    start_time: str = None,
    started_by: str = "admin",
    actor_role: str = "admin",
    require_assignment_check: bool = True,
) -> dict:
    role = _clean(actor_role).lower()
    if role not in ("admin", "faculty"):
        return {"success": False, "message": "Access denied: Only faculty or administrators may start sessions."}
    demo_blocked = demo_write_guard("start attendance session")
    if demo_blocked is not None:
        return demo_blocked

    cid = _clean(classroom_id).upper()
    sid = _clean(subject_id).upper()
    fid = _clean(faculty_id).upper()
    br = _clean(branch)
    cy = _clean(current_year)
    sem = _clean(semester)
    sec = _clean(section)
    ay = _clean(academic_year) or None
    sl_id = _clean(slot_id).upper() or None
    actor = _clean(started_by).lower() or role

    if not all((cid, sid, fid, br, cy, sem, sec)):
        return {"success": False, "message": "Classroom, subject, faculty, branch, year, semester, and section are required."}

    now = datetime.now()
    s_date = session_date or now.strftime("%Y-%m-%d")
    s_time = _norm_time(start_time) if start_time else now.strftime("%H:%M:%S")
    session_id = f"SES_{now.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6].upper()}"

    attendance.create_database()
    conn = attendance.get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.cursor()

        # Verify classroom exists & active
        cur.execute("SELECT is_active, camera_id FROM classrooms WHERE classroom_id = ?", (cid,))
        c_row = cur.fetchone()
        if c_row is None or not c_row[0]:
            conn.rollback()
            return {"success": False, "message": f"Classroom '{cid}' is missing or inactive."}

        # Faculty isolation / timetable & assignment validation
        if role == "faculty" or require_assignment_check:
            cur.execute("SELECT linked_username, is_active FROM faculty WHERE faculty_id = ?", (fid,))
            f_row = cur.fetchone()
            if f_row is None or not f_row[1]:
                conn.rollback()
                return {"success": False, "message": f"Faculty '{fid}' not found or inactive."}
            if role == "faculty" and f_row[0] and f_row[0].lower() != actor:
                conn.rollback()
                return {"success": False, "message": "Access denied: Faculty cannot start a session for another faculty member."}

            if role == "faculty":
                cur.execute(
                    """
                    SELECT COUNT(*) FROM faculty_subject_assignments
                    WHERE faculty_id = ? AND subject_id = ? AND (classroom_id IS NULL OR classroom_id = ?) AND is_active = 1
                    """,
                    (fid, sid, cid),
                )
                has_assign = cur.fetchone()[0] > 0
                cur.execute(
                    """
                    SELECT COUNT(*) FROM timetable_slots
                    WHERE faculty_id = ? AND subject_id = ? AND classroom_id = ? AND is_active = 1
                    """,
                    (fid, sid, cid),
                )
                has_slot = cur.fetchone()[0] > 0
                if not has_assign and not has_slot:
                    conn.rollback()
                    return {
                        "success": False,
                        "message": f"Faculty '{fid}' is not assigned to classroom '{cid}' and subject '{sid}'.",
                    }

        # Check active session conflict in same classroom
        cur.execute(
            "SELECT session_id FROM attendance_sessions WHERE classroom_id = ? AND status = 'ACTIVE'",
            (cid,),
        )
        active_row = cur.fetchone()
        if active_row is not None:
            conn.rollback()
            return {
                "success": False,
                "message": f"Classroom '{cid}' already has an ACTIVE session ({active_row[0]}). Close it first.",
            }

        cur.execute(
            """
            INSERT INTO attendance_sessions (
                session_id, slot_id, classroom_id, subject_id, faculty_id,
                branch, current_year, semester, section, academic_year,
                session_date, start_time, started_by, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ACTIVE', ?)
            """,
            (session_id, sl_id, cid, sid, fid, br, cy, sem, sec, ay, s_date, s_time, actor, _now_ts()),
        )
        conn.commit()
    except sqlite3.IntegrityError as exc:
        conn.rollback()
        return {"success": False, "message": f"Could not start session (conflict or missing reference): {exc}"}
    finally:
        conn.close()

    return {
        "success": True,
        "session_id": session_id,
        "classroom_id": cid,
        "camera_id": c_row[1],
        "subject_id": sid,
        "faculty_id": fid,
        "branch": br,
        "current_year": cy,
        "semester": sem,
        "section": sec,
        "session_date": s_date,
        "start_time": s_time,
        "status": "ACTIVE",
        "message": f"Attendance session '{session_id}' started in '{cid}'.",
    }


def get_session(session_id: str) -> dict | None:
    sid = _clean(session_id)
    if not sid:
        return None
    attendance.create_database()
    conn = attendance.get_connection()
    try:
        r = conn.execute(
            """
            SELECT s.session_id, s.slot_id, s.classroom_id, c.classroom_name, COALESCE(c.camera_id, ''),
                   s.subject_id, sub.subject_code, sub.subject_name,
                   s.faculty_id, f.full_name, COALESCE(f.linked_username, ''),
                   s.branch, s.current_year, s.semester, s.section, s.academic_year,
                   s.session_date, s.start_time, s.end_time, s.started_by, s.closed_by, s.closed_at, s.status
            FROM attendance_sessions s
            JOIN classrooms c ON s.classroom_id = c.classroom_id
            JOIN subjects sub ON s.subject_id = sub.subject_id
            JOIN faculty f ON s.faculty_id = f.faculty_id
            WHERE s.session_id = ?
            """,
            (sid,),
        ).fetchone()
        if r is None:
            return None
        return {
            "session_id": r[0], "slot_id": r[1] or "",
            "classroom_id": r[2], "classroom_name": r[3], "camera_id": r[4],
            "subject_id": r[5], "subject_code": r[6], "subject_name": r[7],
            "faculty_id": r[8], "faculty_name": r[9], "faculty_username": r[10],
            "branch": r[11], "current_year": r[12], "semester": r[13], "section": r[14],
            "academic_year": r[15] or "",
            "session_date": r[16], "start_time": r[17], "end_time": r[18] or "",
            "started_by": r[19], "closed_by": r[20] or "", "closed_at": r[21] or "", "status": r[22],
        }
    finally:
        conn.close()


def list_sessions(
    faculty_id: str = None,
    classroom_id: str = None,
    status: str = None,
    session_date: str = None,
) -> list[dict]:
    attendance.create_database()
    conn = attendance.get_connection()
    try:
        clauses, params = [], []
        if faculty_id:
            clauses.append("s.faculty_id = ?")
            params.append(_clean(faculty_id).upper())
        if classroom_id:
            clauses.append("s.classroom_id = ?")
            params.append(_clean(classroom_id).upper())
        if status and status != "All":
            clauses.append("s.status = ?")
            params.append(_clean(status).upper())
        if session_date:
            clauses.append("s.session_date = ?")
            params.append(session_date)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = conn.execute(
            f"""
            SELECT s.session_id, s.classroom_id, c.classroom_name, COALESCE(c.camera_id, ''),
                   s.subject_id, sub.subject_code, sub.subject_name,
                   s.faculty_id, f.full_name,
                   s.branch, s.current_year, s.semester, s.section,
                   s.session_date, s.start_time, s.end_time, s.status
            FROM attendance_sessions s
            JOIN classrooms c ON s.classroom_id = c.classroom_id
            JOIN subjects sub ON s.subject_id = sub.subject_id
            JOIN faculty f ON s.faculty_id = f.faculty_id
            {where_sql}
            ORDER BY s.session_date DESC, s.start_time DESC
            """,
            params,
        ).fetchall()
        return [
            {
                "session_id": r[0], "classroom_id": r[1], "classroom_name": r[2], "camera_id": r[3],
                "subject_id": r[4], "subject_code": r[5], "subject_name": r[6],
                "faculty_id": r[7], "faculty_name": r[8],
                "branch": r[9], "current_year": r[10], "semester": r[11], "section": r[12],
                "session_date": r[13], "start_time": r[14], "end_time": r[15] or "", "status": r[16],
            }
            for r in rows
        ]
    finally:
        conn.close()


def get_eligible_students_for_session(session_id: str) -> list[dict]:
    """Return active consented students belonging to the session's exact academic cohort."""
    ses = get_session(session_id)
    if ses is None:
        return []
    conn = attendance.get_connection()
    try:
        rows = conn.execute(
            """
            SELECT s.student_id, COALESCE(p.roll_number, s.student_id), s.name, s.department,
                   COALESCE(p.branch, s.department), COALESCE(p.current_year, s.year),
                   COALESCE(p.semester, ''), COALESCE(p.section, '')
            FROM students s
            LEFT JOIN student_academic_profiles p ON s.student_id = p.student_id
            WHERE s.consent_status = 'yes'
              AND COALESCE(p.account_status, 'active') = 'active'
              AND LOWER(COALESCE(p.branch, s.department)) = LOWER(?)
              AND LOWER(COALESCE(p.current_year, s.year)) = LOWER(?)
              AND (COALESCE(p.semester, '') = '' OR LOWER(p.semester) = LOWER(?))
              AND (COALESCE(p.section, '') = '' OR LOWER(p.section) = LOWER(?))
            ORDER BY COALESCE(p.roll_number, s.student_id), s.student_id
            """,
            (ses["branch"], ses["current_year"], ses["semester"], ses["section"]),
        ).fetchall()
        return [
            {
                "student_id": r[0], "roll_number": r[1], "name": r[2], "department": r[3],
                "branch": r[4], "current_year": r[5], "semester": r[6], "section": r[7],
            }
            for r in rows
        ]
    finally:
        conn.close()


def log_recognition_event(
    session_id: str,
    classroom_id: str,
    camera_id: str,
    candidate_student_id: str | None,
    second_student_id: str | None,
    similarity_score: float,
    second_score: float,
    score_margin: float,
    event_status: str = "UNCERTAIN",
    notes: str = "",
) -> int | None:
    """Persist recognition diagnostic / uncertain event for faculty review (no raw embeddings)."""
    if not session_id:
        return None
    conn = attendance.get_connection()
    try:
        review_st = "PENDING" if event_status == "UNCERTAIN" else "LOGGED"
        cur = conn.cursor()
        if event_status == "UNCERTAIN" and candidate_student_id:
            existing = cur.execute(
                """
                SELECT id FROM recognition_events
                WHERE session_id = ? AND event_status = 'UNCERTAIN' AND review_status = 'PENDING'
                  AND (
                    (candidate_student_id = ? AND COALESCE(second_student_id, '') = COALESCE(?, ''))
                    OR (candidate_student_id = ? AND COALESCE(second_student_id, '') = COALESCE(?, ''))
                  )
                LIMIT 1
                """,
                (session_id, candidate_student_id, second_student_id, second_student_id, candidate_student_id),
            ).fetchone()
            if existing is not None:
                return existing[0]
        cur.execute(
            """
            INSERT INTO recognition_events (
                session_id, classroom_id, camera_id, event_time,
                candidate_student_id, second_student_id,
                similarity_score, second_score, score_margin,
                event_status, review_status, notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_id, classroom_id, camera_id, _now_ts(),
                candidate_student_id, second_student_id,
                round(float(similarity_score), 4),
                round(float(second_score), 4),
                round(float(score_margin), 4),
                event_status, review_st, notes[:240],
            ),
        )
        conn.commit()
        return cur.lastrowid
    except sqlite3.Error:
        return None
    finally:
        conn.close()


def list_pending_uncertain_events(session_id: str) -> list[dict]:
    attendance.create_database()
    conn = attendance.get_connection()
    try:
        rows = conn.execute(
            """
            SELECT r.id, r.session_id, r.event_time, r.candidate_student_id, COALESCE(s1.name, ''),
                   r.second_student_id, COALESCE(s2.name, ''),
                   r.similarity_score, r.second_score, r.score_margin, r.event_status, r.review_status, r.notes
            FROM recognition_events r
            LEFT JOIN students s1 ON r.candidate_student_id = s1.student_id
            LEFT JOIN students s2 ON r.second_student_id = s2.student_id
            WHERE r.session_id = ? AND r.event_status = 'UNCERTAIN' AND r.review_status = 'PENDING'
            ORDER BY r.id DESC
            """,
            (session_id,),
        ).fetchall()
        return [
            {
                "event_id": r[0], "session_id": r[1], "event_time": r[2],
                "candidate_student_id": r[3] or "", "candidate_name": r[4],
                "second_student_id": r[5] or "", "second_name": r[6],
                "similarity_score": r[7], "second_score": r[8], "score_margin": r[9],
                "event_status": r[10], "review_status": r[11], "notes": r[12] or "",
            }
            for r in rows
        ]
    finally:
        conn.close()


def review_uncertain_event(
    event_id: int,
    decision_action: str,
    decision_student_id: str = None,
    reason: str = "",
    actor_username: str = "faculty",
    actor_role: str = "faculty",
) -> dict:
    """Resolve a PENDING UNCERTAIN recognition event via faculty approval or dismissal."""
    demo_blocked = demo_write_guard("uncertain recognition review")
    if demo_blocked is not None:
        return demo_blocked
    role = _clean(actor_role).lower()
    if role not in ("admin", "faculty"):
        return {"success": False, "message": "Access denied: Only faculty or admin can review uncertain events."}
    reason_clean = _clean(reason)
    if len(reason_clean) < 3:
        return {"success": False, "message": "Mandatory audit reason (at least 3 characters) is required."}

    action = _clean(decision_action).upper()
    if action not in ("APPROVE", "DISMISS"):
        return {"success": False, "message": "Invalid review decision; use APPROVE or DISMISS."}

    conn = attendance.get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.cursor()
        cur.execute(
            "SELECT session_id, candidate_student_id, similarity_score, review_status FROM recognition_events WHERE id = ?",
            (int(event_id),),
        )
        ev = cur.fetchone()
        if ev is None:
            conn.rollback()
            return {"success": False, "message": f"Recognition event {event_id} not found."}
        if ev[3] != "PENDING":
            conn.rollback()
            return {"success": False, "message": f"Recognition event {event_id} is already '{ev[3]}'."}

        ses_id = ev[0]
        target_sid = _clean(decision_student_id) or (ev[1] or "")
        sim = float(ev[2])

        if action == "DISMISS":
            cur.execute(
                "UPDATE recognition_events SET review_status='DISMISSED', reviewed_by=?, reviewed_at=?, notes=? WHERE id=?",
                (actor_username, _now_ts(), reason_clean[:240], int(event_id)),
            )
            conn.commit()
            return {"success": True, "status": "DISMISSED", "message": f"Uncertain event #{event_id} dismissed."}

        if not target_sid:
            conn.rollback()
            return {"success": False, "message": "Student ID must be selected to approve an uncertain match."}
        conn.commit()
    except sqlite3.Error as exc:
        conn.rollback()
        return {"success": False, "message": f"Database error during review: {exc}"}
    finally:
        conn.close()

    # Apply manual attendance verification for approved student
    corr = apply_manual_attendance_correction(
        session_id=ses_id,
        student_id=target_sid,
        new_status="MANUALLY_VERIFIED",
        reason=f"Uncertain match approved (event #{event_id}, score={sim:.4f}): {reason_clean}",
        actor_username=actor_username,
        actor_role=role,
        original_status_override="UNCERTAIN",
    )
    if not corr["success"]:
        return corr

    conn = attendance.get_connection()
    try:
        conn.execute(
            "UPDATE recognition_events SET review_status='APPROVED', reviewed_by=?, reviewed_at=?, notes=? WHERE id=?",
            (actor_username, _now_ts(), reason_clean[:240], int(event_id)),
        )
        conn.commit()
    finally:
        conn.close()
    return corr


def apply_manual_attendance_correction(
    session_id: str,
    student_id: str,
    new_status: str,
    reason: str,
    actor_username: str,
    actor_role: str = "faculty",
    original_status_override: str = None,
) -> dict:
    """
    Create or update a student's attendance status in a session with a mandatory
    reason and full audit record in attendance_corrections.
    """
    demo_blocked = demo_write_guard("manual attendance correction")
    if demo_blocked is not None:
        return demo_blocked
    role = _clean(actor_role).lower()
    if role not in ("admin", "faculty"):
        return {"success": False, "message": "Access denied: Only faculty or admin can correct attendance."}

    st_norm = _clean(new_status).upper()
    if st_norm not in MANUAL_STATUSES:
        return {"success": False, "message": f"Invalid status '{new_status}'. Use {MANUAL_STATUSES}."}

    reason_clean = _clean(reason)
    if len(reason_clean) < 3:
        return {"success": False, "message": "Mandatory reason (at least 3 characters) is required for every correction."}

    ses = get_session(session_id)
    if ses is None:
        return {"success": False, "message": f"Session '{session_id}' not found."}
    if role == "faculty" and ses["faculty_username"] and ses["faculty_username"].lower() != _clean(actor_username).lower():
        return {"success": False, "message": "Access denied: Faculty may only modify their own sessions."}

    conn = attendance.get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.cursor()
        cur.execute("SELECT name, department FROM students WHERE student_id = ?", (student_id,))
        s_row = cur.fetchone()
        if s_row is None:
            conn.rollback()
            return {"success": False, "message": f"Student '{student_id}' not found."}

        cur.execute(
            "SELECT id, attendance_status, verification_status FROM attendance WHERE student_id = ? AND session_id = ?",
            (student_id, ses["session_id"]),
        )
        existing = cur.fetchone()
        now_ts = _now_ts()
        entry_t = datetime.now().strftime("%H:%M:%S")
        ver_status = "ABSENT" if st_norm == "ABSENT" else "MANUALLY_VERIFIED"

        if existing is None:
            orig_status = original_status_override or "NONE"
            cur.execute(
                """
                INSERT INTO attendance (
                    student_id, name, department, attendance_date, entry_time,
                    similarity_score, verification_status, session_id, classroom_id,
                    subject_id, faculty_id, attendance_status, source
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'MANUAL_CORRECTION')
                """,
                (
                    student_id, s_row[0], s_row[1], ses["session_date"], entry_t,
                    1.0 if st_norm != "ABSENT" else 0.0, ver_status,
                    ses["session_id"], ses["classroom_id"], ses["subject_id"], ses["faculty_id"], st_norm,
                ),
            )
            att_id = cur.lastrowid
        else:
            att_id = existing[0]
            orig_status = original_status_override or (existing[1] or existing[2])
            cur.execute(
                """
                UPDATE attendance
                SET attendance_status = ?, verification_status = ?, source = 'MANUAL_CORRECTION'
                WHERE id = ?
                """,
                (st_norm, ver_status, att_id),
            )

        cur.execute(
            """
            INSERT INTO attendance_corrections (
                attendance_id, session_id, student_id, original_status, new_status,
                reason, corrected_by, corrected_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (att_id, ses["session_id"], student_id, orig_status, st_norm, reason_clean, _clean(actor_username), now_ts),
        )
        conn.commit()
        return {
            "success": True,
            "attendance_id": att_id,
            "student_id": student_id,
            "original_status": orig_status,
            "new_status": st_norm,
            "message": f"Updated {student_id} ({orig_status} -> {st_norm}).",
        }
    except sqlite3.Error as exc:
        conn.rollback()
        return {"success": False, "message": f"Database error saving correction: {exc}"}
    finally:
        conn.close()


def close_attendance_session(session_id: str, closed_by: str = "admin", actor_role: str = "admin") -> dict:
    """
    Close an ACTIVE session and finalize all unrecognized eligible cohort students as ABSENT.
    """
    demo_blocked = demo_write_guard("close attendance session")
    if demo_blocked is not None:
        return demo_blocked
    role = _clean(actor_role).lower()
    if role not in ("admin", "faculty"):
        return {"success": False, "message": "Access denied: Only faculty or admin can close sessions."}

    ses = get_session(session_id)
    if ses is None:
        return {"success": False, "message": f"Session '{session_id}' not found."}
    if ses["status"] == "CLOSED":
        return {"success": False, "message": f"Session '{session_id}' is already CLOSED."}
    if role == "faculty" and ses["faculty_username"] and ses["faculty_username"].lower() != _clean(closed_by).lower():
        return {"success": False, "message": "Access denied: Faculty may only close their own sessions."}

    eligible = get_eligible_students_for_session(session_id)
    now = datetime.now()
    now_ts = now.strftime("%Y-%m-%d %H:%M:%S")
    end_t = now.strftime("%H:%M:%S")
    absent_added = 0

    conn = attendance.get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.cursor()
        cur.execute("SELECT status FROM attendance_sessions WHERE session_id = ?", (session_id,))
        st = cur.fetchone()
        if st is None or st[0] != "ACTIVE":
            conn.rollback()
            return {"success": False, "message": f"Session '{session_id}' is no longer ACTIVE."}

        cur.execute("SELECT student_id FROM attendance WHERE session_id = ?", (session_id,))
        already_recorded = {r[0] for r in cur.fetchall()}

        for stu in eligible:
            sid = stu["student_id"]
            if sid in already_recorded:
                continue
            cur.execute(
                """
                INSERT INTO attendance (
                    student_id, name, department, attendance_date, entry_time,
                    similarity_score, verification_status, session_id, classroom_id,
                    subject_id, faculty_id, attendance_status, source
                ) VALUES (?, ?, ?, ?, ?, 0.0, 'ABSENT', ?, ?, ?, ?, 'ABSENT', 'SESSION_FINALIZATION')
                """,
                (
                    sid, stu["name"], stu["department"], ses["session_date"], end_t,
                    session_id, ses["classroom_id"], ses["subject_id"], ses["faculty_id"],
                ),
            )
            absent_added += 1

        cur.execute(
            """
            UPDATE attendance_sessions
            SET status = 'CLOSED', end_time = COALESCE(end_time, ?), closed_by = ?, closed_at = ?
            WHERE session_id = ?
            """,
            (end_t, _clean(closed_by), now_ts, session_id),
        )
        conn.commit()
    except sqlite3.Error as exc:
        conn.rollback()
        return {"success": False, "message": f"Failed closing session '{session_id}': {exc}"}
    finally:
        conn.close()

    summary = get_session_summary(session_id)
    return {
        "success": True,
        "session_id": session_id,
        "status": "CLOSED",
        "absent_finalized": absent_added,
        "summary": summary,
        "message": f"Session '{session_id}' closed. Finalized {absent_added} absent student(s).",
    }


def get_session_summary(session_id: str) -> dict:
    """Compute real DB-backed counts & attendance list for a classroom session."""
    ses = get_session(session_id)
    if ses is None:
        return {}
    eligible = get_eligible_students_for_session(session_id)
    conn = attendance.get_connection()
    try:
        rows = conn.execute(
            """
            SELECT a.id, a.student_id, COALESCE(p.roll_number, a.student_id), a.name,
                   COALESCE(a.attendance_status, 'PRESENT'), a.verification_status,
                   a.similarity_score, a.entry_time, COALESCE(a.source, 'FACE_RECOGNITION')
            FROM attendance a
            LEFT JOIN student_academic_profiles p ON a.student_id = p.student_id
            WHERE a.session_id = ?
            ORDER BY COALESCE(p.roll_number, a.student_id), a.student_id
            """,
            (session_id,),
        ).fetchall()
        pending_uncertain = conn.execute(
            "SELECT COUNT(*) FROM recognition_events WHERE session_id = ? AND event_status = 'UNCERTAIN' AND review_status = 'PENDING'",
            (session_id,),
        ).fetchone()[0]
    finally:
        conn.close()

    records = [
        {
            "attendance_id": r[0], "student_id": r[1], "roll_number": r[2], "name": r[3],
            "attendance_status": r[4], "verification_status": r[5],
            "similarity_score": r[6], "entry_time": r[7], "source": r[8],
        }
        for r in rows
    ]
    present_cnt = sum(1 for rec in records if rec["attendance_status"] in ("PRESENT", "MANUALLY_VERIFIED"))
    late_cnt = sum(1 for rec in records if rec["attendance_status"] == "LATE")
    manual_cnt = sum(1 for rec in records if rec["attendance_status"] == "MANUALLY_VERIFIED")
    absent_cnt = sum(1 for rec in records if rec["attendance_status"] == "ABSENT")
    total_eligible = max(len(eligible), len(records))
    attended_total = present_cnt + late_cnt
    pct = round((attended_total / total_eligible) * 100.0, 2) if total_eligible > 0 else 0.0

    return {
        "session": ses,
        "total_eligible": total_eligible,
        "present_count": present_cnt,
        "late_count": late_cnt,
        "manually_verified_count": manual_cnt,
        "absent_count": absent_cnt,
        "uncertain_pending_count": pending_uncertain,
        "attended_total": attended_total,
        "attendance_percentage": pct,
        "records": records,
    }


def list_corrections(session_id: str = None) -> list[dict]:
    attendance.create_database()
    conn = attendance.get_connection()
    try:
        where_sql = "WHERE c.session_id = ?" if session_id else ""
        params = (session_id,) if session_id else ()
        rows = conn.execute(
            f"""
            SELECT c.id, c.session_id, c.student_id, COALESCE(s.name, ''),
                   c.original_status, c.new_status, c.reason, c.corrected_by, c.corrected_at
            FROM attendance_corrections c
            LEFT JOIN students s ON c.student_id = s.student_id
            {where_sql}
            ORDER BY c.id DESC
            """,
            params,
        ).fetchall()
        return [
            {
                "id": r[0], "session_id": r[1], "student_id": r[2], "student_name": r[3],
                "original_status": r[4], "new_status": r[5], "reason": r[6],
                "corrected_by": r[7], "corrected_at": r[8],
            }
            for r in rows
        ]
    finally:
        conn.close()
