import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import app.attendance as attendance
import app.auth as auth
import database.attendance_queries as queries


class TestAuthRBACAndSecurity(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="auth_rbac_")
        self.tmp_db = os.path.join(self.tmp_dir, "attendance.db")
        self.patchers = [
            patch.object(auth, "DATABASE_PATH", self.tmp_db),
            patch.object(attendance, "DATABASE_DIR", self.tmp_dir),
            patch.object(attendance, "DATABASE_PATH", self.tmp_db),
            patch.object(queries, "DATABASE_PATH", self.tmp_db),
        ]
        for p in self.patchers:
            p.start()

        self.env_patch = patch.dict(os.environ, {
            "ADMIN_PASSWORD": "AdminTestPassword#2026",
            "KIOSK_PASSWORD": "KioskTestPassword#2026",
        })
        self.env_patch.start()
        auth.clear_login_attempts()
        attendance.create_database()

        conn = attendance.get_connection()
        conn.execute("INSERT INTO students VALUES ('STU001', 'Student Alpha', 'CSE-DS', '4', 'yes', '2026-08-16 04:06:26')")
        conn.execute("INSERT INTO students VALUES ('STU002', 'Student Beta', 'CSE-DS', '4', 'yes', '2026-08-16 19:04:58')")
        conn.commit()
        conn.close()
        attendance.record_attendance("STU001", "Student Alpha", "CSE-DS", 0.90, "VERIFIED", "2026-10-08", "09:10:00")
        attendance.record_attendance("STU002", "Student Beta", "CSE-DS", 0.92, "VERIFIED", "2026-10-08", "09:35:00")
        auth.init_auth_db()

    def tearDown(self):
        auth.clear_login_attempts()
        self.env_patch.stop()
        for p in reversed(self.patchers):
            p.stop()
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_01_init_does_not_overwrite_unchanged_password_hashes(self):
        """Calling init_auth_db() repeatedly must not re-salt/overwrite matching bootstrap hashes."""
        conn = sqlite3.connect(self.tmp_db)
        before = conn.execute("SELECT password_hash, salt FROM users WHERE username='admin'").fetchone()
        conn.close()

        auth.init_auth_db()
        conn = sqlite3.connect(self.tmp_db)
        after = conn.execute("SELECT password_hash, salt FROM users WHERE username='admin'").fetchone()
        conn.close()
        self.assertEqual(before, after)

    def test_02_rbac_permissions_and_navigation(self):
        """Verify permissions and allowed navigation options for all 4 roles."""
        self.assertTrue(auth.has_permission("admin", "manage_users"))
        self.assertTrue(auth.has_permission("admin", "delete_students"))

        self.assertTrue(auth.has_permission("faculty", "view_attendance_history"))
        self.assertTrue(auth.has_permission("faculty", "export_reports"))
        self.assertFalse(auth.has_permission("faculty", "manage_users"))
        self.assertFalse(auth.has_permission("faculty", "edit_students"))
        self.assertFalse(auth.has_permission("faculty", "delete_students"))

        self.assertTrue(auth.has_permission("kiosk", "live_attendance"))
        self.assertFalse(auth.has_permission("kiosk", "view_dashboard"))

        self.assertTrue(auth.has_permission("student", "view_personal_attendance"))
        self.assertFalse(auth.has_permission("student", "live_attendance"))

        self.assertEqual(auth.get_allowed_nav_options("kiosk"), ["📸 Live Attendance & Verification"])
        self.assertEqual(auth.get_allowed_nav_options("student"), ["🎓 My Attendance Portal"])
        self.assertEqual(len(auth.get_allowed_nav_options("admin")), 6)

    def test_03_user_crud_privilege_escalation_and_no_hash_exposure(self):
        """Verify admin-only user CRUD, faculty privilege-escalation block, and zero hash exposure."""
        # Faculty cannot create, list, edit, deactivate, or delete users
        res_esc = auth.create_user_account("evil_admin", "StrongPass1!", role="admin", actor_role="faculty")
        self.assertFalse(res_esc["success"])
        self.assertEqual(auth.list_users(actor_role="faculty"), [])
        self.assertFalse(auth.set_user_active("kiosk", False, actor_role="faculty")["success"])
        self.assertFalse(auth.update_user_password("admin", "NewPass123!", actor_role="faculty")["success"])
        self.assertFalse(auth.delete_user("kiosk", actor_role="faculty")["success"])

        # Weak password rejected
        res_weak = auth.create_user_account("prof_a", "short", role="faculty", full_name="Prof A", actor_role="admin")
        self.assertFalse(res_weak["success"])

        # Admin creates faculty and student accounts
        res_fac = auth.create_user_account("prof_a", "FacultyPass1!", role="faculty", full_name="Prof A", actor_role="admin")
        self.assertTrue(res_fac["success"], res_fac.get("message"))

        res_stu = auth.create_user_account(
            "stu_001", "StudentPass1!", role="student", full_name="Student Alpha", linked_student_id="STU001", actor_role="admin"
        )
        self.assertTrue(res_stu["success"], res_stu.get("message"))

        # Verify listed users never expose password_hash or salt
        users = auth.list_users(actor_role="admin")
        for u in users:
            self.assertNotIn("password_hash", u)
            self.assertNotIn("salt", u)

        # Edit user details & reset password
        self.assertTrue(auth.update_user_details("prof_a", "Professor Alice", "faculty", actor_role="admin")["success"])
        self.assertTrue(auth.update_user_password("prof_a", "FacultyNew2!", actor_role="admin")["success"])
        self.assertIsNone(auth.verify_user("prof_a", "FacultyPass1!"))
        self.assertIsNotNone(auth.verify_user("prof_a", "FacultyNew2!"))

        # Deactivate blocks login; cannot deactivate primary admin or delete built-in kiosk
        self.assertFalse(auth.set_user_active("admin", False, actor_role="admin")["success"])
        self.assertFalse(auth.delete_user("kiosk", actor_role="admin")["success"])
        self.assertTrue(auth.set_user_active("prof_a", False, actor_role="admin")["success"])
        self.assertIsNone(auth.verify_user("prof_a", "FacultyNew2!"))

    def test_04_login_rate_limiting_and_audit_logs(self):
        """Verify 5 failed attempts lock out the account and audit events are logged cleanly."""
        for _ in range(5):
            self.assertIsNone(auth.verify_user("admin", "WrongPassword123!"))

        rem = auth.get_login_lockout_remaining("admin")
        self.assertGreater(rem, 0)
        # Even valid password is blocked during active lockout
        self.assertIsNone(auth.verify_user("admin", "AdminTestPassword#2026"))

        auth.clear_login_attempts("admin")
        ok = auth.verify_user("admin", "AdminTestPassword#2026")
        self.assertIsNotNone(ok)

        logs = auth.get_auth_audit_logs(limit=20, actor_role="admin")
        event_types = {l["event_type"] for l in logs}
        self.assertIn("LOGIN_FAILED", event_types)
        self.assertIn("LOGIN_LOCKOUT", event_types)
        self.assertIn("LOGIN_SUCCESS", event_types)
        # Non-admins cannot read audit logs
        self.assertEqual(auth.get_auth_audit_logs(limit=20, actor_role="faculty"), [])

    def test_05_student_backend_data_isolation(self):
        """Enforce student ownership at backend query level: STU001 cannot view STU002 records."""
        data_own = queries.get_scoped_student_portal_data("student", "STU001", year=2026, month=10)
        self.assertTrue(data_own["found"])
        self.assertEqual(data_own["profile"]["student_id"], "STU001")
        self.assertEqual(len(data_own["history"]), 1)
        self.assertEqual(data_own["overall_summary"]["days_present"], 1)

        with self.assertRaises(PermissionError):
            queries.get_scoped_student_portal_data("student", "STU001", requested_student_id="STU002")

        with self.assertRaises(PermissionError):
            queries.get_scoped_student_portal_data("kiosk", "STU001")

        # Admin/faculty can view specific student when authorized
        admin_view = queries.get_scoped_student_portal_data("faculty", "", requested_student_id="STU002", year=2026, month=10)
        self.assertEqual(admin_view["profile"]["student_id"], "STU002")

    def test_06_sql_injection_and_input_validation_safety(self):
        """Verify SQL injection payloads in username or student queries fail safely."""
        self.assertIsNone(auth.verify_user("admin' OR '1'='1", "anything"))
        res_bad = auth.create_user_account("bad'; DROP TABLE users;--", "StrongPass1!", role="faculty", actor_role="admin")
        self.assertFalse(res_bad["success"])
        self.assertGreaterEqual(len(auth.list_users(actor_role="admin")), 2)

    def test_07_invalid_database_role_blocks_login(self):
        """Reject authentication when a stored account role is unsupported."""
        created = auth.create_user_account(
            "invalid_role",
            "StrongPass1!",
            role="faculty",
            full_name="Invalid Role User",
            actor_role="admin",
        )
        self.assertTrue(created["success"], created.get("message"))

        conn = sqlite3.connect(self.tmp_db)
        try:
            conn.execute(
                "UPDATE users SET role = ? WHERE username = ?",
                ("superadmin", "invalid_role"),
            )
            conn.commit()
        finally:
            conn.close()

        self.assertIsNone(auth.verify_user("invalid_role", "StrongPass1!"))


if __name__ == "__main__":
    suite = unittest.TestLoader().loadTestsFromTestCase(TestAuthRBACAndSecurity)
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
