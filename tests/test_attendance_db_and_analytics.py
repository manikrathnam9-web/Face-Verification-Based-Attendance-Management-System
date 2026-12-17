import csv
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import app.attendance as attendance
import database.attendance_queries as queries
import database.punctuality as punctuality


class TestAttendanceDBAndAnalytics(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="att_phase6_")
        self.tmp_db = os.path.join(self.tmp_dir, "attendance.db")
        self.patchers = [
            patch.object(attendance, "DATABASE_DIR", self.tmp_dir),
            patch.object(attendance, "DATABASE_PATH", self.tmp_db),
            patch.object(queries, "DATABASE_PATH", self.tmp_db),
            patch.object(punctuality, "DATABASE_PATH", self.tmp_db),
        ]
        for p in self.patchers:
            p.start()

        attendance.create_database()
        conn = attendance.get_connection()
        conn.execute(
            "INSERT INTO students VALUES ('S001', 'Alice', 'CSE-DS', '4', 'yes', '2026-08-01 09:00:00')"
        )
        conn.execute(
            "INSERT INTO students VALUES ('S002', 'Bob', 'CSE-DS', '4', 'yes', '2026-08-01 09:00:00')"
        )
        conn.execute(
            "INSERT INTO students VALUES ('S003', 'Charlie', 'CSE', '3', 'yes', '2026-08-01 09:00:00')"
        )
        conn.commit()
        conn.close()

    def tearDown(self):
        for p in reversed(self.patchers):
            p.stop()
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_01_duplicate_and_non_verified_rejection(self):
        """Reject non-VERIFIED records and prevent duplicates at both app and SQLite index levels."""
        for bad_status in ("REJECTED", "UNCERTAIN", "FAILED", ""):
            res = attendance.record_attendance("S001", "Alice", "CSE-DS", 0.20, verification_status=bad_status)
            self.assertFalse(res["success"])
            self.assertEqual(res["status"], "REJECTED")

        res_nan = attendance.record_attendance("S001", "Alice", "CSE-DS", float("nan"), verification_status="VERIFIED")
        self.assertFalse(res_nan["success"])
        self.assertEqual(res_nan["status"], "ERROR")

        r1 = attendance.record_attendance(
            "S001", "Alice", "CSE-DS", 0.88,
            verification_status="VERIFIED",
            attendance_date="2026-10-05",
            entry_time="09:10:00",
        )
        self.assertTrue(r1["success"])
        self.assertEqual(r1["status"], "RECORDED")

        # Duplicate via record_attendance
        r2 = attendance.record_attendance(
            "S001", "Alice", "CSE-DS", 0.91,
            verification_status="VERIFIED",
            attendance_date="2026-10-05",
            entry_time="09:12:00",
        )
        self.assertFalse(r2["success"])
        self.assertEqual(r2["status"], "DUPLICATE")

        # Duplicate directly via SQLite must fail UNIQUE INDEX
        conn = attendance.get_connection()
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO attendance (student_id, name, department, attendance_date, entry_time, similarity_score, verification_status)
                VALUES ('S001', 'Alice', 'CSE-DS', '2026-10-05', '09:15:00', 0.90, 'VERIFIED')
                """
            )
        conn.close()

    def test_02_concurrent_attendance_attempts(self):
        """Ensure concurrent threads cannot insert duplicate attendance for the same student and date."""
        results = []
        barrier = threading.Barrier(8)
        lock = threading.Lock()

        def worker():
            barrier.wait()
            res = attendance.record_attendance(
                "S001", "Alice", "CSE-DS", 0.87,
                verification_status="VERIFIED",
                attendance_date="2026-10-06",
                entry_time="09:05:00",
            )
            with lock:
                results.append(res)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=15)

        recorded = [r for r in results if r["status"] == "RECORDED"]
        duplicates = [r for r in results if r["status"] == "DUPLICATE"]
        self.assertEqual(len(recorded), 1, f"Expected 1 RECORDED, got {results}")
        self.assertEqual(len(duplicates), 7, f"Expected 7 DUPLICATE, got {results}")

        conn = attendance.get_connection()
        cnt = conn.execute(
            "SELECT COUNT(*) FROM attendance WHERE student_id='S001' AND attendance_date='2026-10-06'"
        ).fetchone()[0]
        conn.close()
        self.assertEqual(cnt, 1)

    def test_03_foreign_key_enforcement(self):
        """Enforce FOREIGN KEY on attendance.student_id -> students.student_id."""
        res = attendance.record_attendance("UNKNOWN_99", "Ghost", "CSE", 0.90, verification_status="VERIFIED")
        self.assertFalse(res["success"])
        self.assertEqual(res["status"], "ERROR")

        conn = attendance.get_connection()
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO attendance (student_id, name, department, attendance_date, entry_time, similarity_score, verification_status)
                VALUES ('UNKNOWN_99', 'Ghost', 'CSE', '2026-10-06', '09:00:00', 0.90, 'VERIFIED')
                """
            )
        conn.close()

    def test_04_transaction_rollback_on_db_error(self):
        """Verify failed commit rolls back cleanly and returns ERROR without crashing."""
        real_connect = sqlite3.connect

        class FailingCommitConn:
            def __init__(self, inner):
                self._inner = inner

            def execute(self, *args, **kwargs):
                return self._inner.execute(*args, **kwargs)

            def cursor(self):
                return self._inner.cursor()

            def commit(self):
                raise sqlite3.OperationalError("Simulated disk error during commit")

            def rollback(self):
                return self._inner.rollback()

            def close(self):
                return self._inner.close()

        with patch.object(attendance, "create_database"), \
             patch("app.attendance.sqlite3.connect", side_effect=lambda *a, **kw: FailingCommitConn(real_connect(*a, **kw))):
            res = attendance.record_attendance(
                "S002", "Bob", "CSE-DS", 0.85,
                verification_status="VERIFIED",
                attendance_date="2026-10-07",
                entry_time="09:00:00",
            )
        self.assertFalse(res["success"])
        self.assertEqual(res["status"], "ERROR")
        self.assertFalse(attendance.has_attended_today("S002", "2026-10-07"))

    def test_05_existing_database_migration_on_copy(self):
        """Test migration on a copy of the pre-Phase-6 production database preserves all rows and adds constraints."""
        backup_src = os.path.join(PROJECT_ROOT, "database", "attendance_pre_phase6_backup.db")
        self.assertTrue(os.path.exists(backup_src), "Pre-Phase 6 backup database must exist.")

        mig_db = os.path.join(self.tmp_dir, "legacy_copy.db")
        shutil.copyfile(backup_src, mig_db)

        with patch.object(attendance, "DATABASE_PATH", mig_db):
            attendance.create_database()
            conn = attendance.get_connection()
            students_cnt = conn.execute("SELECT COUNT(*) FROM students").fetchone()[0]
            att_rows = conn.execute("SELECT id, student_id, attendance_date FROM attendance ORDER BY id").fetchall()
            users_cnt = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            fk_list = conn.execute("PRAGMA foreign_key_list(attendance)").fetchall()
            idx_list = conn.execute("PRAGMA index_list(attendance)").fetchall()

            self.assertEqual(students_cnt, 2)
            self.assertEqual(len(att_rows), 5)
            self.assertEqual(users_cnt, 2)
            self.assertTrue(len(fk_list) >= 1, "Expected FOREIGN KEY constraint on migrated attendance table")
            idx_names = {r[1] for r in idx_list}
            self.assertIn("uq_attendance_verified_student_date", idx_names)

            # Verify FK rejects invalid student_id on migrated DB
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO attendance (student_id, name, department, attendance_date, entry_time, similarity_score, verification_status) "
                    "VALUES ('GHOST', 'Ghost', 'CSE', '2026-12-16', '09:00:00', 0.9, 'VERIFIED')"
                )
            conn.close()

    def test_06_configurable_punctuality_boundaries(self):
        """Verify default and env-configured punctuality windows."""
        # Defaults: <=09:30:00 ON TIME, 09:30:01-09:39:59 LATE, >=09:40:00 VERY LATE
        self.assertEqual(punctuality.classify_punctuality("09:30:00"), "ON TIME")
        self.assertEqual(punctuality.classify_punctuality("09:30:01"), "LATE")
        self.assertEqual(punctuality.classify_punctuality("09:40:00"), "VERY LATE")

        with patch.dict(os.environ, {
            "ATTENDANCE_START_TIME": "08:30:00",
            "ON_TIME_CUTOFF_TIME": "08:45:00",
            "LATE_CUTOFF_TIME": "09:00:00",
        }):
            cfg = punctuality.get_punctuality_config()
            self.assertEqual(cfg["on_time_end"], "08:45:00")
            self.assertEqual(cfg["late_end"], "09:00:00")
            self.assertEqual(punctuality.classify_punctuality("08:45:00"), "ON TIME")
            self.assertEqual(punctuality.classify_punctuality("08:50:00"), "LATE")
            self.assertEqual(punctuality.classify_punctuality("09:00:00"), "VERY LATE")

        # Invalid env values safely fall back to defaults
        with patch.dict(os.environ, {"ON_TIME_CUTOFF_TIME": "bad-time", "LATE_CUTOFF_TIME": "99:99:99"}):
            cfg_fb = punctuality.get_punctuality_config()
            self.assertEqual(cfg_fb["on_time_end"], "09:30:00")
            self.assertEqual(cfg_fb["late_end"], "09:40:00")

    def test_07_daily_absentee_student_pct_and_monthly_reports(self):
        """Verify daily summaries, absentees, student percentages, monthly reports, and weekend/empty dates."""
        # Session 1: 2026-10-08 (Thursday) - S001 ON TIME, S002 LATE, S003 absent
        attendance.record_attendance("S001", "Alice", "CSE-DS", 0.90, "VERIFIED", "2026-10-08", "09:15:00")
        attendance.record_attendance("S002", "Bob", "CSE-DS", 0.85, "VERIFIED", "2026-10-08", "09:35:00")
        # Session 2: 2026-10-09 (Friday) - S001 VERY LATE, S003 ON TIME, S002 absent
        attendance.record_attendance("S001", "Alice", "CSE-DS", 0.91, "VERIFIED", "2026-10-09", "09:45:00")
        attendance.record_attendance("S003", "Charlie", "CSE", 0.88, "VERIFIED", "2026-10-09", "08:55:00")
        # Session 3: 2026-10-10 (Saturday - weekend session) - S001 ON TIME
        attendance.record_attendance("S001", "Alice", "CSE-DS", 0.92, "VERIFIED", "2026-10-10", "09:05:00")

        daily_thu = queries.get_daily_attendance_summary("2026-10-08")
        self.assertEqual(daily_thu["present_count"], 2)
        self.assertEqual(daily_thu["absent_count"], 1)
        self.assertAlmostEqual(daily_thu["attendance_percentage"], 66.67, places=2)
        self.assertEqual(daily_thu["on_time_count"], 1)
        self.assertEqual(daily_thu["late_count"], 1)
        self.assertFalse(daily_thu["is_weekend"])

        abs_thu = queries.get_absent_students("2026-10-08")
        self.assertEqual([a["student_id"] for a in abs_thu], ["S003"])
        self.assertEqual(queries.get_absent_students("2026-10-08", department="CSE-DS"), [])

        # Empty weekend date (Sunday 2026-10-11)
        daily_sun = queries.get_daily_attendance_summary("2026-10-11")
        self.assertTrue(daily_sun["is_weekend"])
        self.assertFalse(daily_sun["has_records"])
        self.assertEqual(daily_sun["present_count"], 0)
        self.assertEqual(daily_sun["absent_count"], 3)

        # Student percentages across 3 session dates
        stud_stats = {s["student_id"]: s for s in queries.get_student_attendance_summary()}
        self.assertEqual(stud_stats["S001"]["days_present"], 3)
        self.assertEqual(stud_stats["S001"]["total_session_days"], 3)
        self.assertEqual(stud_stats["S001"]["attendance_percentage"], 100.0)
        self.assertEqual(stud_stats["S002"]["days_present"], 1)
        self.assertEqual(stud_stats["S002"]["days_absent"], 2)
        self.assertAlmostEqual(stud_stats["S002"]["attendance_percentage"], 33.33, places=2)

        # Monthly report (October 2026)
        rep = queries.get_monthly_attendance_report(2026, 10)
        self.assertEqual(rep["session_days"], 3)
        self.assertEqual(rep["total_verified_records"], 5)
        self.assertEqual(rep["weekend_dates_with_records"], ["2026-10-10"])
        self.assertEqual(len(rep["daily_breakdown"]), 3)

        # Empty month (January 2026)
        rep_empty = queries.get_monthly_attendance_report(2026, 1)
        self.assertEqual(rep_empty["session_days"], 0)
        self.assertEqual(rep_empty["average_attendance_percentage"], 0.0)
        self.assertEqual(rep_empty["daily_breakdown"], [])

    def test_08_csv_export_regression_and_no_sensitive_fields(self):
        """Verify CSV export format and ensure no credentials or embeddings appear."""
        attendance.record_attendance("S001", "Alice", "CSE-DS", 0.90, "VERIFIED", "2026-10-08", "09:15:00")
        csv_path = os.path.join(self.tmp_dir, "export_test.csv")
        out_path = queries.export_attendance_to_csv(output_path=csv_path)
        self.assertTrue(os.path.exists(out_path))

        with open(out_path, "r", encoding="utf-8") as f:
            rows = list(csv.reader(f))
        self.assertEqual(
            rows[0],
            ["Record_ID", "Student_ID", "Name", "Department", "Date", "Entry_Time", "Similarity_Score", "Status"],
        )
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1][1], "S001")
        header_lower = [c.lower() for c in rows[0]]
        for forbidden in ("password", "password_hash", "salt", "embedding"):
            self.assertNotIn(forbidden, header_lower)


if __name__ == "__main__":
    suite = unittest.TestLoader().loadTestsFromTestCase(TestAttendanceDBAndAnalytics)
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
