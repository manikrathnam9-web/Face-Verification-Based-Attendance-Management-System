import os
import re
import sqlite3
from datetime import datetime

import app.attendance as attendance
from app.demo_mode import demo_write_guard

CODE_PATTERN = re.compile(r"^[A-Za-z0-9_-]{2,32}$")


def _require_admin(actor_role: str) -> dict | None:
    if str(actor_role or "").strip().lower() != "admin":
        return {"success": False, "message": "Access denied: Administrator privileges required."}
    return demo_write_guard("academic infrastructure modification")


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _clean(val) -> str:
    return " ".join(str(val or "").strip().split())


# ------------------------------------------------------------------
# Departments, Branches, Academic Years, Semesters, Sections
# ------------------------------------------------------------------
def create_department(dept_code: str, dept_name: str, actor_role: str = "admin") -> dict:
    denied = _require_admin(actor_role)
    if denied:
        return denied
    code = _clean(dept_code).upper()
    name = _clean(dept_name)
    if not CODE_PATTERN.match(code) or not name:
        return {"success": False, "message": "Valid department code (2-32 alphanumeric) and name are required."}

    attendance.create_database()
    conn = attendance.get_connection()
    try:
        conn.execute(
            "INSERT INTO departments (dept_code, dept_name, created_at) VALUES (?, ?, ?)",
            (code, name, _now()),
        )
        conn.commit()
        return {"success": True, "dept_code": code, "dept_name": name, "message": f"Department '{code}' created."}
    except sqlite3.IntegrityError:
        return {"success": False, "message": f"Department '{code}' or name '{name}' already exists."}
    finally:
        conn.close()


def list_departments() -> list[dict]:
    attendance.create_database()
    conn = attendance.get_connection()
    try:
        rows = conn.execute("SELECT dept_code, dept_name, created_at FROM departments ORDER BY dept_code").fetchall()
        return [{"dept_code": r[0], "dept_name": r[1], "created_at": r[2]} for r in rows]
    finally:
        conn.close()


def create_branch(branch_code: str, branch_name: str, dept_code: str, actor_role: str = "admin") -> dict:
    denied = _require_admin(actor_role)
    if denied:
        return denied
    b_code = _clean(branch_code).upper()
    b_name = _clean(branch_name)
    d_code = _clean(dept_code).upper()
    if not CODE_PATTERN.match(b_code) or not b_name or not d_code:
        return {"success": False, "message": "Branch code, name, and department code are required."}

    attendance.create_database()
    conn = attendance.get_connection()
    try:
        conn.execute(
            "INSERT INTO branches (branch_code, branch_name, dept_code, created_at) VALUES (?, ?, ?, ?)",
            (b_code, b_name, d_code, _now()),
        )
        conn.commit()
        return {"success": True, "branch_code": b_code, "message": f"Branch '{b_code}' created."}
    except sqlite3.IntegrityError as exc:
        return {"success": False, "message": f"Branch creation failed (duplicate or invalid department): {exc}"}
    finally:
        conn.close()


def list_branches(dept_code: str = None) -> list[dict]:
    attendance.create_database()
    conn = attendance.get_connection()
    try:
        if dept_code and dept_code != "All":
            rows = conn.execute(
                "SELECT branch_code, branch_name, dept_code, created_at FROM branches WHERE dept_code=? ORDER BY branch_code",
                (dept_code,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT branch_code, branch_name, dept_code, created_at FROM branches ORDER BY branch_code"
            ).fetchall()
        return [{"branch_code": r[0], "branch_name": r[1], "dept_code": r[2], "created_at": r[3]} for r in rows]
    finally:
        conn.close()


def create_academic_year(academic_year: str, actor_role: str = "admin") -> dict:
    denied = _require_admin(actor_role)
    if denied:
        return denied
    ay = _clean(academic_year)
    if len(ay) < 4 or len(ay) > 20:
        return {"success": False, "message": "Academic year must be 4-20 characters (e.g., 2023-2027)."}
    parts = [int(p) for p in re.findall(r"\d{4}", ay)]
    start_y = parts[0] if len(parts) >= 1 else None
    end_y = parts[1] if len(parts) >= 2 else None

    attendance.create_database()
    conn = attendance.get_connection()
    try:
        conn.execute(
            "INSERT INTO academic_years (academic_year, start_year, end_year, is_active) VALUES (?, ?, ?, 1)",
            (ay, start_y, end_y),
        )
        conn.commit()
        return {"success": True, "academic_year": ay, "message": f"Academic year '{ay}' added."}
    except sqlite3.IntegrityError:
        return {"success": False, "message": f"Academic year '{ay}' already exists."}
    finally:
        conn.close()


def list_academic_years() -> list[dict]:
    attendance.create_database()
    conn = attendance.get_connection()
    try:
        rows = conn.execute("SELECT academic_year, start_year, end_year, is_active FROM academic_years ORDER BY academic_year DESC").fetchall()
        return [{"academic_year": r[0], "start_year": r[1], "end_year": r[2], "is_active": bool(r[3])} for r in rows]
    finally:
        conn.close()


def create_semester(semester_code: str, semester_name: str, year_number: int = 1, actor_role: str = "admin") -> dict:
    denied = _require_admin(actor_role)
    if denied:
        return denied
    code = _clean(semester_code)
    name = _clean(semester_name)
    if not code or not name:
        return {"success": False, "message": "Semester code and name are required."}

    attendance.create_database()
    conn = attendance.get_connection()
    try:
        conn.execute(
            "INSERT INTO semesters (semester_code, semester_name, year_number, is_active) VALUES (?, ?, ?, 1)",
            (code, name, int(year_number)),
        )
        conn.commit()
        return {"success": True, "semester_code": code, "message": f"Semester '{code}' added."}
    except sqlite3.IntegrityError:
        return {"success": False, "message": f"Semester '{code}' already exists."}
    finally:
        conn.close()


def list_semesters() -> list[dict]:
    attendance.create_database()
    conn = attendance.get_connection()
    try:
        rows = conn.execute("SELECT semester_code, semester_name, year_number, is_active FROM semesters ORDER BY semester_code").fetchall()
        return [{"semester_code": r[0], "semester_name": r[1], "year_number": r[2], "is_active": bool(r[3])} for r in rows]
    finally:
        conn.close()


def create_section(section_id: str, section_name: str, branch_code: str = None, semester_code: str = None, actor_role: str = "admin") -> dict:
    denied = _require_admin(actor_role)
    if denied:
        return denied
    sid = _clean(section_id).upper()
    sname = _clean(section_name)
    if not sid or not sname:
        return {"success": False, "message": "Section ID and name are required."}

    attendance.create_database()
    conn = attendance.get_connection()
    try:
        conn.execute(
            "INSERT INTO sections (section_id, section_name, branch_code, semester_code, is_active) VALUES (?, ?, ?, ?, 1)",
            (sid, sname, _clean(branch_code).upper() or None, _clean(semester_code) or None),
        )
        conn.commit()
        return {"success": True, "section_id": sid, "message": f"Section '{sid}' created."}
    except sqlite3.IntegrityError as exc:
        return {"success": False, "message": f"Section creation failed: {exc}"}
    finally:
        conn.close()


def list_sections() -> list[dict]:
    attendance.create_database()
    conn = attendance.get_connection()
    try:
        rows = conn.execute("SELECT section_id, section_name, branch_code, semester_code, is_active FROM sections ORDER BY section_id").fetchall()
        return [{"section_id": r[0], "section_name": r[1], "branch_code": r[2], "semester_code": r[3], "is_active": bool(r[4])} for r in rows]
    finally:
        conn.close()


# ------------------------------------------------------------------
# Subjects Management
# ------------------------------------------------------------------
def create_subject(
    subject_id: str,
    subject_code: str,
    subject_name: str,
    department: str,
    branch: str = None,
    semester: str = None,
    credits: int = 3,
    actor_role: str = "admin",
) -> dict:
    denied = _require_admin(actor_role)
    if denied:
        return denied
    sid = _clean(subject_id).upper()
    scode = _clean(subject_code).upper()
    sname = _clean(subject_name)
    dept = _clean(department)
    if not CODE_PATTERN.match(sid) or not scode or not sname or not dept:
        return {"success": False, "message": "Subject ID, code, name, and department are required."}

    attendance.create_database()
    conn = attendance.get_connection()
    try:
        conn.execute(
            """
            INSERT INTO subjects (subject_id, subject_code, subject_name, department, branch, semester, credits, is_active, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
            """,
            (sid, scode, sname, dept, _clean(branch) or dept, _clean(semester) or None, int(credits), _now()),
        )
        conn.commit()
        return {"success": True, "subject_id": sid, "message": f"Subject '{scode} - {sname}' registered."}
    except sqlite3.IntegrityError:
        return {"success": False, "message": f"Subject ID '{sid}' or code '{scode}' already exists."}
    finally:
        conn.close()


def list_subjects(department: str = None, active_only: bool = False) -> list[dict]:
    attendance.create_database()
    conn = attendance.get_connection()
    try:
        clauses, params = [], []
        if department and department != "All":
            clauses.append("department = ?")
            params.append(department)
        if active_only:
            clauses.append("is_active = 1")
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = conn.execute(
            f"SELECT subject_id, subject_code, subject_name, department, branch, semester, credits, is_active, created_at FROM subjects {where_sql} ORDER BY subject_code",
            params,
        ).fetchall()
        return [
            {
                "subject_id": r[0], "subject_code": r[1], "subject_name": r[2],
                "department": r[3], "branch": r[4], "semester": r[5],
                "credits": r[6], "is_active": bool(r[7]), "created_at": r[8],
            }
            for r in rows
        ]
    finally:
        conn.close()


# ------------------------------------------------------------------
# Faculty Registration & Subject/Classroom Assignments
# ------------------------------------------------------------------
def register_faculty(
    faculty_id: str,
    full_name: str,
    department: str,
    email: str = None,
    phone: str = None,
    designation: str = "Assistant Professor",
    linked_username: str = None,
    actor_role: str = "admin",
) -> dict:
    denied = _require_admin(actor_role)
    if denied:
        return denied
    fid = _clean(faculty_id).upper()
    fname = _clean(full_name)
    dept = _clean(department)
    uname = _clean(linked_username).lower() or None
    if not CODE_PATTERN.match(fid) or len(fname) < 2 or not dept:
        return {"success": False, "message": "Valid Faculty ID, full name, and department are required."}

    attendance.create_database()
    conn = attendance.get_connection()
    try:
        if uname is not None:
            u_row = conn.execute("SELECT role FROM users WHERE username = ?", (uname,)).fetchone()
            if u_row is None or str(u_row[0]).lower() != "faculty":
                return {"success": False, "message": f"Linked username '{uname}' must exist with role 'faculty'."}

        ts = _now()
        conn.execute(
            """
            INSERT INTO faculty (faculty_id, full_name, email, phone, department, designation, linked_username, is_active, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
            """,
            (fid, fname, _clean(email).lower() or None, _clean(phone) or None, dept, _clean(designation) or "Assistant Professor", uname, ts, ts),
        )
        conn.commit()
        return {"success": True, "faculty_id": fid, "message": f"Faculty '{fname}' ({fid}) registered."}
    except sqlite3.IntegrityError:
        return {"success": False, "message": f"Faculty ID '{fid}' already exists."}
    finally:
        conn.close()


def list_faculty(department: str = None, active_only: bool = False) -> list[dict]:
    attendance.create_database()
    conn = attendance.get_connection()
    try:
        clauses, params = [], []
        if department and department != "All":
            clauses.append("department = ?")
            params.append(department)
        if active_only:
            clauses.append("is_active = 1")
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = conn.execute(
            f"SELECT faculty_id, full_name, email, phone, department, designation, linked_username, is_active, created_at FROM faculty {where_sql} ORDER BY faculty_id",
            params,
        ).fetchall()
        return [
            {
                "faculty_id": r[0], "full_name": r[1], "email": r[2] or "", "phone": r[3] or "",
                "department": r[4], "designation": r[5] or "", "linked_username": r[6] or "",
                "is_active": bool(r[7]), "created_at": r[8],
            }
            for r in rows
        ]
    finally:
        conn.close()


def get_faculty_by_username(username: str) -> dict | None:
    uname = _clean(username).lower()
    if not uname:
        return None
    attendance.create_database()
    conn = attendance.get_connection()
    try:
        r = conn.execute(
            "SELECT faculty_id, full_name, email, department, designation, linked_username, is_active FROM faculty WHERE linked_username = ? AND is_active = 1",
            (uname,),
        ).fetchone()
        if r is None:
            return None
        return {
            "faculty_id": r[0], "full_name": r[1], "email": r[2] or "",
            "department": r[3], "designation": r[4] or "", "linked_username": r[5], "is_active": bool(r[6]),
        }
    finally:
        conn.close()


def assign_faculty_subject(
    faculty_id: str,
    subject_id: str,
    classroom_id: str,
    branch: str,
    semester: str,
    section: str,
    academic_year: str,
    actor_role: str = "admin",
) -> dict:
    denied = _require_admin(actor_role)
    if denied:
        return denied
    fid = _clean(faculty_id).upper()
    sid = _clean(subject_id).upper()
    cid = _clean(classroom_id).upper() or None
    br = _clean(branch)
    sem = _clean(semester)
    sec = _clean(section)
    ay = _clean(academic_year)
    if not fid or not sid or not br or not sem or not sec or not ay:
        return {"success": False, "message": "Faculty, subject, branch, semester, section, and academic year are required."}

    attendance.create_database()
    conn = attendance.get_connection()
    try:
        conn.execute(
            """
            INSERT INTO faculty_subject_assignments (faculty_id, subject_id, classroom_id, branch, semester, section, academic_year, is_active, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
            """,
            (fid, sid, cid, br, sem, sec, ay, _now()),
        )
        conn.commit()
        return {"success": True, "message": f"Assigned {fid} -> {sid} ({br} / {sem} / {sec})."}
    except sqlite3.IntegrityError as exc:
        return {"success": False, "message": f"Assignment failed (duplicate or missing reference): {exc}"}
    finally:
        conn.close()


def list_faculty_assignments(faculty_id: str = None) -> list[dict]:
    attendance.create_database()
    conn = attendance.get_connection()
    try:
        where_sql = "WHERE a.faculty_id = ? AND a.is_active = 1" if faculty_id else "WHERE a.is_active = 1"
        params = (faculty_id,) if faculty_id else ()
        rows = conn.execute(
            f"""
            SELECT a.id, a.faculty_id, f.full_name, a.subject_id, s.subject_code, s.subject_name,
                   a.classroom_id, COALESCE(c.classroom_name, ''), a.branch, a.semester, a.section, a.academic_year
            FROM faculty_subject_assignments a
            JOIN faculty f ON a.faculty_id = f.faculty_id
            JOIN subjects s ON a.subject_id = s.subject_id
            LEFT JOIN classrooms c ON a.classroom_id = c.classroom_id
            {where_sql}
            ORDER BY a.faculty_id, s.subject_code
            """,
            params,
        ).fetchall()
        return [
            {
                "id": r[0], "faculty_id": r[1], "faculty_name": r[2],
                "subject_id": r[3], "subject_code": r[4], "subject_name": r[5],
                "classroom_id": r[6] or "", "classroom_name": r[7],
                "branch": r[8], "semester": r[9], "section": r[10], "academic_year": r[11],
            }
            for r in rows
        ]
    finally:
        conn.close()


# ------------------------------------------------------------------
# Phase 5: Classroom Management & Isolation Helpers
# ------------------------------------------------------------------
def create_classroom(
    classroom_id: str,
    classroom_name: str,
    building: str,
    floor: str,
    department: str,
    branch: str = None,
    section: str = None,
    capacity: int = 60,
    camera_id: str = None,
    actor_role: str = "admin",
) -> dict:
    denied = _require_admin(actor_role)
    if denied:
        return denied
    cid = _clean(classroom_id).upper()
    cname = _clean(classroom_name)
    bldg = _clean(building)
    flr = _clean(floor)
    dept = _clean(department)
    cam = _clean(camera_id).upper() or None
    if not CODE_PATTERN.match(cid) or not cname or not bldg or not flr or not dept:
        return {"success": False, "message": "Classroom ID, name, building, floor, and department are required."}
    cap_val = max(1, int(capacity))

    attendance.create_database()
    conn = attendance.get_connection()
    try:
        ts = _now()
        conn.execute(
            """
            INSERT INTO classrooms (classroom_id, classroom_name, building, floor, capacity, department, branch, section, camera_id, is_active, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
            """,
            (cid, cname, bldg, flr, cap_val, dept, _clean(branch) or dept, _clean(section) or None, cam, ts, ts),
        )
        if cam:
            conn.execute(
                "UPDATE cameras SET classroom_id = ?, updated_at = ? WHERE camera_id = ? AND (classroom_id IS NULL OR classroom_id = '')",
                (cid, ts, cam),
            )
        conn.commit()
        return {"success": True, "classroom_id": cid, "message": f"Classroom '{cname}' ({cid}) created."}
    except sqlite3.IntegrityError as exc:
        return {"success": False, "message": f"Classroom creation failed (duplicate ID/name or invalid camera): {exc}"}
    finally:
        conn.close()


def update_classroom(
    classroom_id: str,
    classroom_name: str,
    building: str,
    floor: str,
    department: str,
    branch: str = None,
    section: str = None,
    capacity: int = 60,
    camera_id: str = None,
    is_active: bool = True,
    actor_role: str = "admin",
) -> dict:
    denied = _require_admin(actor_role)
    if denied:
        return denied
    cid = _clean(classroom_id).upper()
    cname = _clean(classroom_name)
    if not cid or not cname:
        return {"success": False, "message": "Classroom ID and name are required."}

    attendance.create_database()
    conn = attendance.get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT classroom_id FROM classrooms WHERE classroom_id = ?", (cid,))
        if cur.fetchone() is None:
            return {"success": False, "message": f"Classroom '{cid}' not found."}
        new_cam = _clean(camera_id).upper() or None
        cur.execute(
            """
            UPDATE classrooms
            SET classroom_name=?, building=?, floor=?, capacity=?, department=?, branch=?, section=?, camera_id=?, is_active=?, updated_at=?
            WHERE classroom_id=?
            """,
            (
                cname, _clean(building), _clean(floor), max(1, int(capacity)),
                _clean(department), _clean(branch) or _clean(department),
                _clean(section) or None, new_cam,
                1 if is_active else 0, _now(), cid,
            ),
        )
        if new_cam:
            cur.execute(
                "UPDATE cameras SET classroom_id = ?, updated_at = ? WHERE camera_id = ? AND (classroom_id IS NULL OR classroom_id = '')",
                (cid, _now(), new_cam),
            )
        conn.commit()
        return {"success": True, "message": f"Classroom '{cid}' updated."}
    except sqlite3.IntegrityError as exc:
        return {"success": False, "message": f"Update failed: {exc}"}
    finally:
        conn.close()


def list_classrooms(department: str = None, active_only: bool = False) -> list[dict]:
    attendance.create_database()
    conn = attendance.get_connection()
    try:
        clauses, params = [], []
        if department and department != "All":
            clauses.append("c.department = ?")
            params.append(department)
        if active_only:
            clauses.append("c.is_active = 1")
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = conn.execute(
            f"""
            SELECT c.classroom_id, c.classroom_name, c.building, c.floor, c.capacity,
                   c.department, c.branch, c.section, c.camera_id, c.is_active,
                   COALESCE(cam.camera_name, ''), COALESCE(cam.health_status, 'UNASSIGNED')
            FROM classrooms c
            LEFT JOIN cameras cam ON c.camera_id = cam.camera_id
            {where_sql}
            ORDER BY c.classroom_id
            """,
            params,
        ).fetchall()
        return [
            {
                "classroom_id": r[0], "classroom_name": r[1], "building": r[2], "floor": r[3],
                "capacity": r[4], "department": r[5], "branch": r[6] or "", "section": r[7] or "",
                "camera_id": r[8] or "", "is_active": bool(r[9]),
                "camera_name": r[10], "camera_health": r[11],
            }
            for r in rows
        ]
    finally:
        conn.close()


def get_authorized_classrooms_for_user(actor_role: str, username: str) -> list[dict]:
    """
    Prevent unauthorized cross-classroom access:
    - Admins can view all active classrooms.
    - Faculty only see classrooms linked via faculty_subject_assignments or timetable_slots.
    """
    role = _clean(actor_role).lower()
    if role == "admin":
        return list_classrooms(active_only=True)
    if role != "faculty":
        return []

    fac = get_faculty_by_username(username)
    if not fac:
        return []

    attendance.create_database()
    conn = attendance.get_connection()
    try:
        rows = conn.execute(
            """
            SELECT DISTINCT c.classroom_id, c.classroom_name, c.building, c.floor, c.capacity,
                            c.department, COALESCE(c.branch, ''), COALESCE(c.section, ''),
                            COALESCE(c.camera_id, ''), c.is_active,
                            COALESCE(cam.camera_name, ''), COALESCE(cam.health_status, 'UNASSIGNED')
            FROM classrooms c
            LEFT JOIN cameras cam ON c.camera_id = cam.camera_id
            WHERE c.is_active = 1 AND (
                c.classroom_id IN (SELECT classroom_id FROM faculty_subject_assignments WHERE faculty_id = ? AND is_active = 1 AND classroom_id IS NOT NULL)
                OR c.classroom_id IN (SELECT classroom_id FROM timetable_slots WHERE faculty_id = ? AND is_active = 1)
            )
            ORDER BY c.classroom_id
            """,
            (fac["faculty_id"], fac["faculty_id"]),
        ).fetchall()
        return [
            {
                "classroom_id": r[0], "classroom_name": r[1], "building": r[2], "floor": r[3],
                "capacity": r[4], "department": r[5], "branch": r[6], "section": r[7],
                "camera_id": r[8], "is_active": bool(r[9]),
                "camera_name": r[10], "camera_health": r[11],
            }
            for r in rows
        ]
    finally:
        conn.close()
