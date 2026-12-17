import calendar
import os
import sqlite3
from datetime import datetime
import pandas as pd

from database.punctuality import classify_punctuality

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DATABASE_PATH = os.getenv("ATTENDANCE_DB_PATH") or os.path.join(PROJECT_ROOT, "database", "attendance.db")
EXPORTS_DIR = os.path.join(PROJECT_ROOT, "data", "exports")


def get_connection():
    """Returns a SQLite connection to attendance.db with foreign keys enabled."""
    os.makedirs(os.path.dirname(DATABASE_PATH), exist_ok=True)
    conn = sqlite3.connect(DATABASE_PATH, timeout=10.0)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def get_all_attendance():
    """Fetch all attendance entries sorted newest first."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT
                id,
                student_id,
                name,
                department,
                attendance_date,
                entry_time,
                similarity_score,
                verification_status
            FROM attendance
            ORDER BY attendance_date DESC, entry_time DESC
        """)
        return cur.fetchall()
    finally:
        conn.close()


def get_today_attendance(target_date: str = None):
    """Fetch attendance logged on target_date (defaults to today)."""
    if target_date is None:
        target_date = datetime.now().strftime("%Y-%m-%d")
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT
                id,
                student_id,
                name,
                department,
                attendance_date,
                entry_time,
                similarity_score,
                verification_status
            FROM attendance
            WHERE attendance_date = ?
            ORDER BY entry_time ASC
        """, (target_date,))
        return cur.fetchall()
    finally:
        conn.close()


def get_student_attendance(student_id: str):
    """Fetch attendance history for a single student."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT
                id,
                student_id,
                name,
                department,
                attendance_date,
                entry_time,
                similarity_score,
                verification_status
            FROM attendance
            WHERE student_id = ?
            ORDER BY attendance_date DESC, entry_time DESC
        """, (student_id,))
        return cur.fetchall()
    finally:
        conn.close()


def get_today_attendance_count(target_date: str = None):
    """Count unique students verified on target_date (defaults to today)."""
    if target_date is None:
        target_date = datetime.now().strftime("%Y-%m-%d")
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT COUNT(DISTINCT student_id)
            FROM attendance
            WHERE attendance_date = ?
            AND verification_status = 'VERIFIED'
        """, (target_date,))
        return cur.fetchone()[0]
    finally:
        conn.close()


def get_total_students(department: str = None):
    """Count enrolled students with valid consent."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        if department and department != "All Departments":
            cur.execute("""
                SELECT COUNT(*)
                FROM students
                WHERE consent_status = 'yes' AND department = ?
            """, (department,))
        else:
            cur.execute("""
                SELECT COUNT(*)
                FROM students
                WHERE consent_status = 'yes'
            """)
        return cur.fetchone()[0]
    finally:
        conn.close()


def get_department_attendance():
    """Count verified attendance grouped by department."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT
                department,
                COUNT(*) AS attendance_count
            FROM attendance
            WHERE verification_status = 'VERIFIED'
            GROUP BY department
            ORDER BY attendance_count DESC
        """)
        return cur.fetchall()
    finally:
        conn.close()


def get_absent_students(target_date: str = None, department: str = None) -> list[dict]:
    """
    Identify registered students (consent='yes') with no VERIFIED attendance on target_date.
    """
    if target_date is None:
        target_date = datetime.now().strftime("%Y-%m-%d")

    conn = get_connection()
    try:
        cur = conn.cursor()
        query = """
            SELECT s.student_id, s.name, s.department, s.year
            FROM students s
            WHERE s.consent_status = 'yes'
              AND NOT EXISTS (
                  SELECT 1 FROM attendance a
                  WHERE a.student_id = s.student_id
                    AND a.attendance_date = ?
                    AND a.verification_status = 'VERIFIED'
              )
        """
        params = [target_date]
        if department and department != "All Departments":
            query += " AND s.department = ?"
            params.append(department)
        query += " ORDER BY s.student_id ASC"

        cur.execute(query, params)
        rows = cur.fetchall()
        return [
            {
                "student_id": r[0],
                "name": r[1],
                "department": r[2],
                "year": r[3],
            }
            for r in rows
        ]
    finally:
        conn.close()


def get_daily_attendance_summary(target_date: str = None, department: str = None) -> dict:
    """
    Compute daily attendance & punctuality summary for target_date (YYYY-MM-DD).
    Safely handles weekends and dates with zero attendance records.
    """
    if target_date is None:
        target_date = datetime.now().strftime("%Y-%m-%d")

    dt_obj = datetime.strptime(target_date, "%Y-%m-%d")
    is_weekend = dt_obj.weekday() >= 5
    weekday_name = dt_obj.strftime("%A")

    conn = get_connection()
    try:
        cur = conn.cursor()
        if department and department != "All Departments":
            cur.execute("""
                SELECT COUNT(*) FROM students
                WHERE consent_status = 'yes' AND department = ?
            """, (department,))
            total_students = cur.fetchone()[0]

            cur.execute("""
                SELECT id, student_id, name, department, attendance_date, entry_time, similarity_score, verification_status
                FROM attendance
                WHERE attendance_date = ? AND verification_status = 'VERIFIED' AND department = ?
                ORDER BY entry_time ASC
            """, (target_date, department))
        else:
            cur.execute("SELECT COUNT(*) FROM students WHERE consent_status = 'yes'")
            total_students = cur.fetchone()[0]

            cur.execute("""
                SELECT id, student_id, name, department, attendance_date, entry_time, similarity_score, verification_status
                FROM attendance
                WHERE attendance_date = ? AND verification_status = 'VERIFIED'
                ORDER BY entry_time ASC
            """, (target_date,))

        rows = cur.fetchall()
    finally:
        conn.close()

    present_ids = set()
    on_time = 0
    late = 0
    very_late = 0
    records = []

    for r in rows:
        sid = r[1]
        punc = classify_punctuality(r[5])
        if sid not in present_ids:
            present_ids.add(sid)
            if punc == "ON TIME":
                on_time += 1
            elif punc == "LATE":
                late += 1
            elif punc == "VERY LATE":
                very_late += 1

        records.append({
            "id": r[0],
            "student_id": sid,
            "name": r[2],
            "department": r[3],
            "attendance_date": r[4],
            "entry_time": r[5],
            "similarity_score": round(float(r[6]), 4),
            "verification_status": r[7],
            "punctuality_status": punc,
        })

    present_count = len(present_ids)
    absent_count = max(0, total_students - present_count)
    att_pct = round((present_count / total_students) * 100, 2) if total_students > 0 else 0.0

    return {
        "date": target_date,
        "weekday": weekday_name,
        "is_weekend": is_weekend,
        "department": department or "All Departments",
        "total_students": total_students,
        "present_count": present_count,
        "absent_count": absent_count,
        "attendance_percentage": att_pct,
        "on_time_count": on_time,
        "late_count": late,
        "very_late_count": very_late,
        "has_records": present_count > 0,
        "records": records,
    }


def get_student_attendance_summary(
    student_id: str = None,
    start_date: str = None,
    end_date: str = None,
    department: str = None,
) -> list[dict]:
    """
    Compute student-wise attendance percentage and punctuality breakdown
    across recorded session dates (dates having >= 1 VERIFIED attendance entry).
    """
    conn = get_connection()
    try:
        cur = conn.cursor()

        s_query = """
            SELECT student_id, name, department, year
            FROM students
            WHERE consent_status = 'yes'
        """
        s_params = []
        if student_id:
            s_query += " AND student_id = ?"
            s_params.append(student_id.strip())
        if department and department != "All Departments":
            s_query += " AND department = ?"
            s_params.append(department)
        s_query += " ORDER BY student_id ASC"
        cur.execute(s_query, s_params)
        students = cur.fetchall()

        a_where = ["verification_status = 'VERIFIED'"]
        a_params = []
        if start_date:
            a_where.append("attendance_date >= ?")
            a_params.append(start_date)
        if end_date:
            a_where.append("attendance_date <= ?")
            a_params.append(end_date)
        if department and department != "All Departments":
            a_where.append("department = ?")
            a_params.append(department)

        where_sql = " AND ".join(a_where)
        cur.execute(f"SELECT DISTINCT attendance_date FROM attendance WHERE {where_sql}", a_params)
        session_dates = [r[0] for r in cur.fetchall()]
        total_session_days = len(session_dates)

        cur.execute(f"""
            SELECT student_id, attendance_date, entry_time
            FROM attendance
            WHERE {where_sql}
            ORDER BY attendance_date ASC, entry_time ASC
        """, a_params)
        att_rows = cur.fetchall()
    finally:
        conn.close()

    per_student = {}
    for sid, att_date, entry_time in att_rows:
        bucket = per_student.setdefault(sid, {})
        if att_date not in bucket:
            bucket[att_date] = classify_punctuality(entry_time)

    summaries = []
    for sid, name, dept, year in students:
        date_map = per_student.get(sid, {})
        days_present = len(date_map)
        days_absent = max(0, total_session_days - days_present)
        att_pct = round((days_present / total_session_days) * 100, 2) if total_session_days > 0 else 0.0

        on_time = sum(1 for p in date_map.values() if p == "ON TIME")
        late = sum(1 for p in date_map.values() if p == "LATE")
        very_late = sum(1 for p in date_map.values() if p == "VERY LATE")
        punc_pct = round((on_time / days_present) * 100, 2) if days_present > 0 else 0.0

        summaries.append({
            "student_id": sid,
            "name": name,
            "department": dept,
            "year": year,
            "days_present": days_present,
            "total_session_days": total_session_days,
            "days_absent": days_absent,
            "attendance_percentage": att_pct,
            "on_time": on_time,
            "late": late,
            "very_late": very_late,
            "punctuality_percentage": punc_pct,
        })

    return summaries


def get_monthly_attendance_report(
    year: int = None,
    month: int = None,
    department: str = None,
) -> dict:
    """
    Generate a monthly attendance report covering daily breakdowns, student-wise percentages,
    absentee counts, punctuality totals, and weekend handling.
    """
    now = datetime.now()
    year = int(year) if year is not None else now.year
    month = int(month) if month is not None else now.month
    _, last_day = calendar.monthrange(year, month)

    start_date = f"{year:04d}-{month:02d}-01"
    end_date = f"{year:04d}-{month:02d}-{last_day:02d}"
    month_label = f"{year:04d}-{month:02d}"

    working_days = sum(
        1
        for d in range(1, last_day + 1)
        if datetime(year, month, d).weekday() < 5
    )

    total_students = get_total_students(department=department)
    student_breakdown = get_student_attendance_summary(
        start_date=start_date,
        end_date=end_date,
        department=department,
    )

    conn = get_connection()
    try:
        cur = conn.cursor()
        q = """
            SELECT DISTINCT attendance_date
            FROM attendance
            WHERE verification_status = 'VERIFIED'
              AND attendance_date >= ?
              AND attendance_date <= ?
        """
        params = [start_date, end_date]
        if department and department != "All Departments":
            q += " AND department = ?"
            params.append(department)
        q += " ORDER BY attendance_date ASC"
        cur.execute(q, params)
        active_dates = [r[0] for r in cur.fetchall()]
    finally:
        conn.close()

    daily_breakdown = []
    weekend_dates = []
    total_verified = 0
    on_time_total = 0
    late_total = 0
    very_late_total = 0

    for d_str in active_dates:
        day_sum = get_daily_attendance_summary(target_date=d_str, department=department)
        if day_sum["is_weekend"]:
            weekend_dates.append(d_str)
        total_verified += day_sum["present_count"]
        on_time_total += day_sum["on_time_count"]
        late_total += day_sum["late_count"]
        very_late_total += day_sum["very_late_count"]
        daily_breakdown.append({
            "date": day_sum["date"],
            "weekday": day_sum["weekday"],
            "is_weekend": day_sum["is_weekend"],
            "present_count": day_sum["present_count"],
            "absent_count": day_sum["absent_count"],
            "attendance_percentage": day_sum["attendance_percentage"],
            "on_time_count": day_sum["on_time_count"],
            "late_count": day_sum["late_count"],
            "very_late_count": day_sum["very_late_count"],
        })

    session_days = len(active_dates)
    avg_att_pct = (
        round(sum(d["attendance_percentage"] for d in daily_breakdown) / session_days, 2)
        if session_days > 0
        else 0.0
    )

    return {
        "year": year,
        "month": month,
        "month_label": month_label,
        "department": department or "All Departments",
        "total_students": total_students,
        "working_days_in_month": working_days,
        "session_days": session_days,
        "total_verified_records": total_verified,
        "on_time_total": on_time_total,
        "late_total": late_total,
        "very_late_total": very_late_total,
        "average_attendance_percentage": avg_att_pct,
        "weekend_dates_with_records": weekend_dates,
        "daily_breakdown": daily_breakdown,
        "student_breakdown": student_breakdown,
    }


def get_department_attendance_summary(target_date: str = None) -> list[dict]:
    """Compute per-department attendance and punctuality breakdown for target_date."""
    if target_date is None:
        target_date = datetime.now().strftime("%Y-%m-%d")

    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT DISTINCT department FROM students
            WHERE consent_status = 'yes'
            ORDER BY department ASC
        """)
        depts = [r[0] for r in cur.fetchall()]
    finally:
        conn.close()

    return [
        {
            "department": dept,
            **{
                k: v
                for k, v in get_daily_attendance_summary(target_date=target_date, department=dept).items()
                if k in (
                    "total_students",
                    "present_count",
                    "absent_count",
                    "attendance_percentage",
                    "on_time_count",
                    "late_count",
                    "very_late_count",
                )
            },
        }
        for dept in depts
    ]


def get_scoped_student_portal_data(
    actor_role: str,
    linked_student_id: str,
    requested_student_id: str = None,
    year: int = None,
    month: int = None,
) -> dict:
    """
    Backend-enforced student-scoped attendance portal query.
    Students can ONLY retrieve records belonging to their linked_student_id.
    Raises PermissionError on any cross-student access attempt or unauthorized role.
    """
    role_norm = str(actor_role or "").strip().lower()
    linked_id = str(linked_student_id or "").strip()

    if role_norm == "student":
        if not linked_id:
            raise PermissionError("Student account has no linked Student ID.")
        if requested_student_id and str(requested_student_id).strip() != linked_id:
            raise PermissionError("Access denied: Students may only view their own attendance records.")
        target_sid = linked_id
    elif role_norm in ("admin", "faculty"):
        target_sid = str(requested_student_id or linked_id).strip()
        if not target_sid:
            raise ValueError("Student ID is required.")
    else:
        raise PermissionError(f"Role '{actor_role}' is not authorized to access student portal records.")

    now = datetime.now()
    year = int(year) if year is not None else now.year
    month = int(month) if month is not None else now.month
    _, last_day = calendar.monthrange(year, month)
    start_date = f"{year:04d}-{month:02d}-01"
    end_date = f"{year:04d}-{month:02d}-{last_day:02d}"

    conn = get_connection()
    subject_summary = []
    try:
        cur = conn.cursor()
        has_profiles = cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='student_academic_profiles'"
        ).fetchone() is not None
        has_sessions = cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='attendance_sessions'"
        ).fetchone() is not None

        if has_profiles:
            cur.execute("""
                SELECT s.student_id, s.name, s.department, s.year, s.consent_status, s.created_at,
                       COALESCE(p.roll_number, s.student_id), COALESCE(p.branch, s.department),
                       COALESCE(p.semester, ''), COALESCE(p.section, ''), COALESCE(p.academic_year, '')
                FROM students s
                LEFT JOIN student_academic_profiles p ON s.student_id = p.student_id
                WHERE s.student_id = ?
            """, (target_sid,))
            s_row = cur.fetchone()
        else:
            cur.execute("""
                SELECT student_id, name, department, year, consent_status, created_at
                FROM students
                WHERE student_id = ?
            """, (target_sid,))
            base = cur.fetchone()
            s_row = (*base, base[0], base[2], "", "", "") if base else None

        if s_row is None:
            return {"found": False, "student_id": target_sid}

        if has_sessions:
            cur.execute("""
                SELECT a.id, a.attendance_date, a.entry_time, a.similarity_score, a.verification_status,
                       COALESCE(a.session_id, ''), COALESCE(a.classroom_id, ''),
                       COALESCE(sub.subject_code, a.subject_id, ''), COALESCE(sub.subject_name, ''),
                       COALESCE(a.attendance_status, a.verification_status)
                FROM attendance a
                LEFT JOIN subjects sub ON a.subject_id = sub.subject_id
                WHERE a.student_id = ?
                ORDER BY a.attendance_date DESC, a.entry_time DESC
            """, (target_sid,))
            hist_rows = cur.fetchall()

            cur.execute("""
                SELECT sub.subject_code, sub.subject_name,
                       COUNT(*) AS conducted,
                       SUM(CASE WHEN COALESCE(a.attendance_status, a.verification_status) IN ('PRESENT', 'LATE', 'MANUALLY_VERIFIED', 'VERIFIED') THEN 1 ELSE 0 END) AS attended,
                       SUM(CASE WHEN COALESCE(a.attendance_status, a.verification_status) = 'ABSENT' THEN 1 ELSE 0 END) AS absent_cnt
                FROM attendance a
                JOIN subjects sub ON a.subject_id = sub.subject_id
                WHERE a.student_id = ? AND a.session_id IS NOT NULL
                GROUP BY sub.subject_id, sub.subject_code, sub.subject_name
                ORDER BY sub.subject_code
            """, (target_sid,))
            for sr in cur.fetchall():
                cond = int(sr[2] or 0)
                att = int(sr[3] or 0)
                abs_c = int(sr[4] or 0)
                subject_summary.append({
                    "subject_code": sr[0],
                    "subject_name": sr[1],
                    "classes_conducted": cond,
                    "classes_attended": att,
                    "classes_absent": abs_c,
                    "attendance_percentage": round((att / cond) * 100.0, 2) if cond > 0 else 0.0,
                })
        else:
            cur.execute("""
                SELECT id, attendance_date, entry_time, similarity_score, verification_status
                FROM attendance
                WHERE student_id = ?
                ORDER BY attendance_date DESC, entry_time DESC
            """, (target_sid,))
            hist_rows = [(*r, "", "", "", "", r[4]) for r in cur.fetchall()]
    finally:
        conn.close()

    history = []
    for r in hist_rows:
        history.append({
            "id": r[0],
            "attendance_date": r[1],
            "entry_time": r[2],
            "similarity_score": round(float(r[3]), 4),
            "verification_status": r[4],
            "session_id": r[5],
            "classroom_id": r[6],
            "subject_code": r[7],
            "subject_name": r[8],
            "attendance_status": r[9],
            "punctuality_status": classify_punctuality(r[2]) if r[9] != "ABSENT" else "ABSENT",
        })

    overall_list = get_student_attendance_summary(student_id=target_sid)
    overall_summary = overall_list[0] if overall_list else {
        "student_id": s_row[0],
        "name": s_row[1],
        "department": s_row[2],
        "year": s_row[3],
        "days_present": 0,
        "total_session_days": 0,
        "days_absent": 0,
        "attendance_percentage": 0.0,
        "on_time": 0,
        "late": 0,
        "very_late": 0,
        "punctuality_percentage": 0.0,
    }

    monthly_list = get_student_attendance_summary(
        student_id=target_sid,
        start_date=start_date,
        end_date=end_date,
    )
    monthly_summary = monthly_list[0] if monthly_list else {
        "student_id": s_row[0],
        "name": s_row[1],
        "department": s_row[2],
        "year": s_row[3],
        "days_present": 0,
        "total_session_days": 0,
        "days_absent": 0,
        "attendance_percentage": 0.0,
        "on_time": 0,
        "late": 0,
        "very_late": 0,
        "punctuality_percentage": 0.0,
    }

    return {
        "found": True,
        "profile": {
            "student_id": s_row[0],
            "name": s_row[1],
            "department": s_row[2],
            "year": s_row[3],
            "consent_status": s_row[4],
            "created_at": s_row[5],
            "roll_number": s_row[6],
            "branch": s_row[7],
            "semester": s_row[8],
            "section": s_row[9],
            "academic_year": s_row[10],
        },
        "overall_summary": overall_summary,
        "monthly_summary": monthly_summary,
        "subject_summary": subject_summary,
        "month_label": f"{year:04d}-{month:02d}",
        "history": history,
    }


def _session_breakdown_query(group_select: str, join_sql: str, group_by: str, filters: dict) -> list[tuple]:
    """Shared safe SQL builder for subject/faculty/classroom/section analytics."""
    conn = get_connection()
    try:
        has_sessions = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='attendance_sessions'"
        ).fetchone() is not None
        if not has_sessions:
            return []

        clauses = ["a.session_id IS NOT NULL"]
        params = []
        if filters.get("start_date"):
            clauses.append("a.attendance_date >= ?")
            params.append(filters["start_date"])
        if filters.get("end_date"):
            clauses.append("a.attendance_date <= ?")
            params.append(filters["end_date"])
        if filters.get("department") and filters["department"] != "All":
            clauses.append("s.department = ?")
            params.append(filters["department"])
        if filters.get("branch") and filters["branch"] != "All":
            clauses.append("ses.branch = ?")
            params.append(filters["branch"])
        if filters.get("section") and filters["section"] != "All":
            clauses.append("ses.section = ?")
            params.append(filters["section"])
        if filters.get("faculty_id") and filters["faculty_id"] != "All":
            clauses.append("ses.faculty_id = ?")
            params.append(filters["faculty_id"])
        if filters.get("classroom_id") and filters["classroom_id"] != "All":
            clauses.append("ses.classroom_id = ?")
            params.append(filters["classroom_id"])

        where_sql = f"WHERE {' AND '.join(clauses)}"
        sql = f"""
            SELECT {group_select},
                   COUNT(DISTINCT a.session_id) AS sessions_count,
                   COUNT(*) AS total_records,
                   SUM(CASE WHEN COALESCE(a.attendance_status, a.verification_status) IN ('PRESENT', 'LATE', 'MANUALLY_VERIFIED', 'VERIFIED') THEN 1 ELSE 0 END) AS present_cnt,
                   SUM(CASE WHEN COALESCE(a.attendance_status, a.verification_status) = 'LATE' THEN 1 ELSE 0 END) AS late_cnt,
                   SUM(CASE WHEN COALESCE(a.attendance_status, a.verification_status) = 'ABSENT' THEN 1 ELSE 0 END) AS absent_cnt
            FROM attendance a
            JOIN attendance_sessions ses ON a.session_id = ses.session_id
            JOIN students s ON a.student_id = s.student_id
            {join_sql}
            {where_sql}
            GROUP BY {group_by}
            ORDER BY sessions_count DESC, present_cnt DESC
        """
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def get_subject_attendance_summary(**filters) -> list[dict]:
    rows = _session_breakdown_query(
        "sub.subject_id, sub.subject_code, sub.subject_name",
        "JOIN subjects sub ON ses.subject_id = sub.subject_id",
        "sub.subject_id, sub.subject_code, sub.subject_name",
        filters,
    )
    return [
        {
            "subject_id": r[0], "subject_code": r[1], "subject_name": r[2],
            "sessions": r[3], "total_records": r[4], "present": r[5], "late": r[6], "absent": r[7],
            "attendance_percentage": round((r[5] / r[4]) * 100.0, 2) if r[4] else 0.0,
        }
        for r in rows
    ]


def get_faculty_attendance_summary(**filters) -> list[dict]:
    rows = _session_breakdown_query(
        "f.faculty_id, f.full_name, f.department",
        "JOIN faculty f ON ses.faculty_id = f.faculty_id",
        "f.faculty_id, f.full_name, f.department",
        filters,
    )
    return [
        {
            "faculty_id": r[0], "faculty_name": r[1], "department": r[2],
            "sessions": r[3], "total_records": r[4], "present": r[5], "late": r[6], "absent": r[7],
            "attendance_percentage": round((r[5] / r[4]) * 100.0, 2) if r[4] else 0.0,
        }
        for r in rows
    ]


def get_classroom_attendance_summary(**filters) -> list[dict]:
    rows = _session_breakdown_query(
        "c.classroom_id, c.classroom_name, c.building",
        "JOIN classrooms c ON ses.classroom_id = c.classroom_id",
        "c.classroom_id, c.classroom_name, c.building",
        filters,
    )
    return [
        {
            "classroom_id": r[0], "classroom_name": r[1], "building": r[2],
            "sessions": r[3], "total_records": r[4], "present": r[5], "late": r[6], "absent": r[7],
            "attendance_percentage": round((r[5] / r[4]) * 100.0, 2) if r[4] else 0.0,
        }
        for r in rows
    ]


def get_section_attendance_summary(**filters) -> list[dict]:
    rows = _session_breakdown_query(
        "ses.branch, ses.current_year, ses.semester, ses.section",
        "",
        "ses.branch, ses.current_year, ses.semester, ses.section",
        filters,
    )
    return [
        {
            "branch": r[0], "current_year": r[1], "semester": r[2], "section": r[3],
            "sessions": r[4], "total_records": r[5], "present": r[6], "late": r[7], "absent": r[8],
            "attendance_percentage": round((r[6] / r[5]) * 100.0, 2) if r[5] else 0.0,
        }
        for r in rows
    ]


_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def sanitize_csv_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    """
    Neutralize spreadsheet formula injection payloads (=, +, -, @, tab, CR)
    across string/object columns before exporting DataFrames to CSV.
    """
    if df is None or df.empty:
        return df
    safe_df = df.copy()
    for col in safe_df.columns:
        if safe_df[col].dtype == object or pd.api.types.is_string_dtype(safe_df[col]):
            safe_df[col] = safe_df[col].apply(
                lambda v: (f"'{v}" if isinstance(v, str) and v.startswith(_CSV_FORMULA_PREFIXES) else v)
            )
    return safe_df


def export_attendance_to_csv(output_path: str = None) -> str:
    """Exports attendance records to a CSV file in data/exports/ without exposing sensitive credentials or embeddings."""
    os.makedirs(EXPORTS_DIR, exist_ok=True)
    if output_path is None:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        output_path = os.path.join(EXPORTS_DIR, f"attendance_report_{timestamp}.csv")

    conn = get_connection()
    try:
        df = pd.read_sql_query("""
            SELECT
                id AS Record_ID,
                student_id AS Student_ID,
                name AS Name,
                department AS Department,
                attendance_date AS Date,
                entry_time AS Entry_Time,
                similarity_score AS Similarity_Score,
                verification_status AS Status
            FROM attendance
            ORDER BY attendance_date DESC, entry_time DESC
        """, conn)
    finally:
        conn.close()

    sanitize_csv_dataframe(df).to_csv(output_path, index=False)
    print(f"[Export] Saved {len(df)} records to: {output_path}")
    return output_path


def display_summary():
    """Print command-line summary of system metrics."""
    total_students = get_total_students()
    today_count = get_today_attendance_count()
    dept_data = get_department_attendance()

    print("\n========================================")
    print("ATTENDANCE SYSTEM METRICS SUMMARY")
    print("========================================")
    print(f"Total Registered Students: {total_students}")
    print(f"Today's Present Students:   {today_count}")
    print(f"Today's Absent Students:    {max(0, total_students - today_count)}")
    if total_students > 0:
        att_rate = (today_count / total_students) * 100
        print(f"Attendance Rate:           {att_rate:.1f}%")

    print("\nDepartment-wise Breakdown:")
    if not dept_data:
        print("  No records yet.")
    else:
        for dept, count in dept_data:
            print(f"  - {dept}: {count} attendance event(s)")
    print("========================================")


if __name__ == "__main__":
    display_summary()