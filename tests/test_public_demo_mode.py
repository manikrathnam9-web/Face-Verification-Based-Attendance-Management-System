import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import app.attendance as attendance
import app.auth as auth
import app.demo_mode as demo_mode
import app.enrollment as enrollment
import app.session_manager as session_mgr
import database.academic_schema as academic_schema


class TestPublicDemoMode(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="demo_mode_")
        self.tmp_db = os.path.join(self.tmp_dir, "demo_attendance.db")
        self.env_patch = patch.dict(
            os.environ,
            {
                "PUBLIC_DEMO_MODE": "true",
                "ATTENDANCE_DB_PATH": self.tmp_db,
                "ADMIN_PASSWORD": "DemoAdminPassword#2026",
                "KIOSK_PASSWORD": "DemoKioskPassword#2026",
                "DEMO_FACULTY_PASSWORD": "DemoFacultyPassword#2026",
                "DEMO_STUDENT_PASSWORD": "DemoStudentPassword#2026",
            },
        )
        self.env_patch.start()
        self.patchers = [
            patch.object(attendance, "DATABASE_DIR", self.tmp_dir),
            patch.object(attendance, "DATABASE_PATH", self.tmp_db),
            patch.object(auth, "DATABASE_PATH", self.tmp_db),
            patch.object(enrollment, "DATABASE_DIR", self.tmp_dir),
            patch.object(enrollment, "DATABASE_PATH", self.tmp_db),
        ]
        for p in self.patchers:
            p.start()

        attendance.create_database()
        conn = sqlite3.connect(self.tmp_db)
        academic_schema.ensure_academic_schema(conn)
        conn.commit()
        conn.close()
        auth.init_auth_db()

    def tearDown(self):
        for p in reversed(self.patchers):
            p.stop()
        self.env_patch.stop()
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_synthetic_seed_and_read_only_write_guards(self):
        self.assertTrue(demo_mode.is_public_demo_mode())
        demo_mode.seed_synthetic_demo_dataset(self.tmp_db)
        # Idempotent second call
        demo_mode.seed_synthetic_demo_dataset(self.tmp_db)

        conn = sqlite3.connect(self.tmp_db)
        stu_rows = conn.execute("SELECT student_id, name FROM students ORDER BY student_id").fetchall()
        att_cnt = conn.execute("SELECT COUNT(*) FROM attendance").fetchone()[0]
        conn.close()

        self.assertEqual(len(stu_rows), 3)
        self.assertEqual(stu_rows[0][0], "DEMO_01")
        self.assertIn("Synthetic", stu_rows[0][1])
        self.assertEqual(att_cnt, 3)

        # Persistent mutations must be safely blocked
        enr_res = enrollment.enroll_student("REAL_99", "Real Person", "CSE", "4", np.zeros((100, 100, 3), dtype=np.uint8), "yes")
        att_res = attendance.record_attendance("DEMO_01", "Aarav Demo", "CSE-DS", 0.9, "VERIFIED")
        ses_res = session_mgr.start_attendance_session("CR_DEMO_101", "SUB_DEMO_AI", "FAC_DEMO_01", "CSE-DS", "4", "7", "A")
        usr_res = auth.create_user_account("evil_admin", "StrongPass#2026", role="admin", actor_role="admin")

        for r in (enr_res, att_res, ses_res, usr_res):
            self.assertFalse(r["success"])
            self.assertTrue(r.get("demo_blocked"))

        # Verify env-provisioned demo_faculty and demo_student accounts authenticate cleanly
        fac_user = auth.verify_user("demo_faculty", "DemoFacultyPassword#2026")
        stu_user = auth.verify_user("demo_student", "DemoStudentPassword#2026")
        self.assertIsNotNone(fac_user)
        self.assertEqual(fac_user["role"], "faculty")
        self.assertIsNotNone(stu_user)
        self.assertEqual(stu_user["role"], "student")
        self.assertEqual(stu_user["linked_student_id"], "DEMO_01")


if __name__ == "__main__":
    unittest.main(verbosity=2)
