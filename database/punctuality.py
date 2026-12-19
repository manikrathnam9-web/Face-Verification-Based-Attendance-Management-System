import os
import sqlite3
from datetime import datetime, time as dt_time
from app.runtime_config import get_database_path

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DATABASE_PATH = get_database_path()

DEFAULT_ON_TIME_START = "09:00:00"
DEFAULT_ON_TIME_END = "09:30:00"
DEFAULT_LATE_END = "09:40:00"

ON_TIME_START = DEFAULT_ON_TIME_START
ON_TIME_END = DEFAULT_ON_TIME_END
LATE_END = DEFAULT_LATE_END


def _parse_time_str(value: str, fallback: str) -> tuple[str, dt_time]:
    """Parse HH:MM:SS (or HH:MM) string safely, falling back to default if invalid."""
    raw = str(value or "").strip()
    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            parsed = datetime.strptime(raw, fmt).time()
            return parsed.strftime("%H:%M:%S"), parsed
        except ValueError:
            continue
    fb_time = datetime.strptime(fallback, "%H:%M:%S").time()
    return fallback, fb_time


def get_punctuality_config() -> dict:
    """
    Return active punctuality cutoff configuration from environment variables
    (ATTENDANCE_START_TIME, ON_TIME_CUTOFF_TIME, LATE_CUTOFF_TIME),
    defaulting to 09:00:00 / 09:30:00 / 09:40:00.
    """
    start_str, start_t = _parse_time_str(os.getenv("ATTENDANCE_START_TIME", ON_TIME_START), DEFAULT_ON_TIME_START)
    on_time_str, on_time_t = _parse_time_str(os.getenv("ON_TIME_CUTOFF_TIME", ON_TIME_END), DEFAULT_ON_TIME_END)
    late_str, late_t = _parse_time_str(os.getenv("LATE_CUTOFF_TIME", LATE_END), DEFAULT_LATE_END)

    # Ensure ordering: late_cutoff >= on_time_cutoff
    if late_t < on_time_t:
        late_str, late_t = on_time_str, on_time_t

    return {
        "on_time_start": start_str,
        "on_time_end": on_time_str,
        "late_end": late_str,
        "start_time_obj": start_t,
        "on_time_end_obj": on_time_t,
        "late_end_obj": late_t,
    }


def _get_connection():
    conn = sqlite3.connect(DATABASE_PATH, timeout=10.0)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def classify_punctuality(
    entry_time: str,
    on_time_end: str = None,
    late_end: str = None,
) -> str:
    """
    Classify attendance based on entry time and configurable cutoff rules.
    Default rules:
        Entry <= 09:30:00 -> ON TIME
        09:30:01 - 09:39:59 -> LATE
        >= 09:40:00 -> VERY LATE
    """
    parsed_time = None
    for fmt in ("%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%H:%M"):
        try:
            parsed_time = datetime.strptime(str(entry_time).strip(), fmt).time()
            break
        except ValueError:
            continue
    if parsed_time is None:
        return "UNKNOWN"

    cfg = get_punctuality_config()
    _, on_time_end_t = _parse_time_str(on_time_end, cfg["on_time_end"]) if on_time_end else (cfg["on_time_end"], cfg["on_time_end_obj"])
    _, late_end_t = _parse_time_str(late_end, cfg["late_end"]) if late_end else (cfg["late_end"], cfg["late_end_obj"])
    if late_end_t < on_time_end_t:
        late_end_t = on_time_end_t

    if parsed_time <= on_time_end_t:
        return "ON TIME"
    elif parsed_time < late_end_t:
        return "LATE"
    else:
        return "VERY LATE"


def get_attendance_records():
    """Fetch all verified attendance records."""
    if not os.path.exists(DATABASE_PATH):
        return []

    conn = None
    try:
        conn = _get_connection()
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
            WHERE verification_status = 'VERIFIED'
            ORDER BY attendance_date DESC, entry_time ASC
        """)
        return cur.fetchall()
    except sqlite3.Error:
        return []
    finally:
        if conn is not None:
            conn.close()


def analyze_punctuality(on_time_end: str = None, late_end: str = None):
    """Analyze and tag each verified record with punctuality status."""
    records = get_attendance_records()
    results = []
    for r in records:
        entry_time = r[5]
        status = classify_punctuality(entry_time, on_time_end=on_time_end, late_end=late_end)
        results.append({
            "id": r[0],
            "student_id": r[1],
            "name": r[2],
            "department": r[3],
            "attendance_date": r[4],
            "entry_time": entry_time,
            "similarity_score": r[6],
            "verification_status": r[7],
            "punctuality_status": status
        })
    return results


def get_punctuality_summary(on_time_end: str = None, late_end: str = None):
    """Count totals in each punctuality category."""
    results = analyze_punctuality(on_time_end=on_time_end, late_end=late_end)
    summary = {"ON TIME": 0, "LATE": 0, "VERY LATE": 0}
    for item in results:
        st = item["punctuality_status"]
        if st in summary:
            summary[st] += 1
    return summary


def get_student_punctuality(on_time_end: str = None, late_end: str = None):
    """Compute punctuality breakdown per student."""
    results = analyze_punctuality(on_time_end=on_time_end, late_end=late_end)
    student_stats = {}

    for r in results:
        sid = r["student_id"]
        if sid not in student_stats:
            student_stats[sid] = {
                "student_id": sid,
                "name": r["name"],
                "department": r["department"],
                "total_attendance": 0,
                "on_time": 0,
                "late": 0,
                "very_late": 0
            }
        student_stats[sid]["total_attendance"] += 1
        st = r["punctuality_status"]
        if st == "ON TIME":
            student_stats[sid]["on_time"] += 1
        elif st == "LATE":
            student_stats[sid]["late"] += 1
        elif st == "VERY LATE":
            student_stats[sid]["very_late"] += 1

    for sid, st in student_stats.items():
        total = st["total_attendance"]
        st["punctuality_percentage"] = round((st["on_time"] / total) * 100, 2) if total > 0 else 0.0

    return list(student_stats.values())


def display_punctuality():
    """Command line display of punctuality analysis."""
    summary = get_punctuality_summary()
    cfg = get_punctuality_config()
    print("\n========================================")
    print("PUNCTUALITY ANALYSIS")
    print(f"Cutoffs: ON TIME <= {cfg['on_time_end']} | LATE < {cfg['late_end']}")
    print("========================================")
    print(f"ON TIME:   {summary['ON TIME']}")
    print(f"LATE:      {summary['LATE']}")
    print(f"VERY LATE: {summary['VERY LATE']}")
    print("========================================")


if __name__ == "__main__":
    display_punctuality()
