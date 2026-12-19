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

import app.academic_manager as academic
import app.attendance as attendance
import app.auth as auth
import app.camera_manager as camera_mgr
import app.demo_mode as demo_mode
import app.enrollment as enrollment
import app.session_manager as session_mgr
import database.academic_schema as academic_schema


class TestPublicDemoModeAndSeparation(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="demo_sep_")
        self.demo_db = os.path.join(self.tmp_dir, "demo_attendance.db")
        self.local_db = os.path.join(self.tmp_dir, "local_attendance.db")

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _init_db_at(self, db_path: str):
        with patch.object(attendance, "DATABASE_DIR", self.tmp_dir), \
             patch.object(attendance, "DATABASE_PATH", db_path), \
             patch.object(auth, "DATABASE_PATH", db_path):
            attendance.create_database()
            conn = sqlite3.connect(db_path)
            academic_schema.ensure_academic_schema(conn)
            conn.commit()
            conn.close()
            auth.init_auth_db()

    def test_01_public_demo_seed_auth_and_write_guards(self):
        """Public demo provisions demo_admin/demo_faculty/demo_student, rejects local admin/kiosk, and blocks all mutations."""
        env = {
            "PUBLIC_DEMO_MODE": "true",
            "ATTENDANCE_DB_PATH": self.demo_db,
            "ADMIN_PASSWORD": "LocalAdminPassword#2026",
            "KIOSK_PASSWORD": "LocalKioskPassword#2026",
            "DEMO_ADMIN_USERNAME": "demo_admin",
            "DEMO_ADMIN_PASSWORD": "DemoAdminPassword#2026",
            "DEMO_FACULTY_USERNAME": "demo_faculty",
            "DEMO_FACULTY_PASSWORD": "DemoFacultyPassword#2026",
            "DEMO_STUDENT_USERNAME": "demo_student",
            "DEMO_STUDENT_PASSWORD": "DemoStudentPassword#2026",
        }
        with patch.dict(os.environ, env), \
             patch.object(attendance, "DATABASE_DIR", self.tmp_dir), \
             patch.object(attendance, "DATABASE_PATH", self.demo_db), \
             patch.object(auth, "DATABASE_PATH", self.demo_db), \
             patch.object(enrollment, "DATABASE_DIR", self.tmp_dir), \
             patch.object(enrollment, "DATABASE_PATH", self.demo_db):
            self._init_db_at(self.demo_db)
            demo_mode.seed_synthetic_demo_dataset(self.demo_db)
            demo_mode.seed_synthetic_demo_dataset(self.demo_db)

            # Synthetic dataset verified
            conn = sqlite3.connect(self.demo_db)
            stu_rows = conn.execute("SELECT student_id, name FROM students ORDER BY student_id").fetchall()
            att_cnt = conn.execute("SELECT COUNT(*) FROM attendance").fetchone()[0]
            conn.close()
            self.assertEqual(len(stu_rows), 3)
            self.assertEqual(stu_rows[0][0], "DEMO_01")
            self.assertIn("Synthetic", stu_rows[0][1])
            self.assertEqual(att_cnt, 3)

            # Demo accounts authenticate cleanly
            adm_user = auth.verify_user("demo_admin", "DemoAdminPassword#2026")
            fac_user = auth.verify_user("demo_faculty", "DemoFacultyPassword#2026")
            stu_user = auth.verify_user("demo_student", "DemoStudentPassword#2026")
            self.assertIsNotNone(adm_user)
            self.assertEqual(adm_user["role"], "admin")
            self.assertIsNotNone(fac_user)
            self.assertEqual(fac_user["role"], "faculty")
            self.assertIsNotNone(stu_user)
            self.assertEqual(stu_user["role"], "student")
            self.assertEqual(stu_user["linked_student_id"], "DEMO_01")

            # Local credentials MUST be rejected in public demo
            self.assertIsNone(auth.verify_user("admin", "LocalAdminPassword#2026"))
            self.assertIsNone(auth.verify_user("kiosk", "LocalKioskPassword#2026"))

            # All persistent mutations blocked even for demo_admin
            for res in (
                enrollment.enroll_student("REAL_99", "Real Person", "CSE", "4", np.zeros((100, 100, 3), dtype=np.uint8), "yes"),
                attendance.record_attendance("DEMO_01", "Aarav Demo", "CSE-DS", 0.9, "VERIFIED"),
                session_mgr.start_attendance_session("CR_DEMO_101", "SUB_DEMO_AI", "FAC_DEMO_01", "CSE-DS", "4", "7", "A"),
                auth.create_user_account("evil_admin", "StrongPass#2026", role="admin", actor_role="admin"),
                academic.create_department("NEWDEPT", "New Dept", actor_role="admin"),
                camera_mgr.register_camera("CAM_NEW", "New Cam", "USB", device_index=0, actor_role="admin"),
            ):
                self.assertFalse(res["success"])
                self.assertTrue(res.get("demo_blocked"))

    def test_02_local_mode_provisions_local_roles_and_rejects_demo_accounts(self):
        """Local production mode provisions admin/kiosk/optional faculty and rejects all demo accounts."""
        env = {
            "PUBLIC_DEMO_MODE": "false",
            "ATTENDANCE_DB_PATH": self.local_db,
            "ADMIN_USERNAME": "admin",
            "ADMIN_PASSWORD": "LocalAdminPassword#2026",
            "KIOSK_USERNAME": "kiosk",
            "KIOSK_PASSWORD": "LocalKioskPassword#2026",
            "FACULTY_USERNAME": "local_faculty",
            "FACULTY_PASSWORD": "LocalFacultyPassword#2026",
            "DEMO_ADMIN_PASSWORD": "DemoAdminPassword#2026",
            "DEMO_FACULTY_PASSWORD": "DemoFacultyPassword#2026",
            "DEMO_STUDENT_PASSWORD": "DemoStudentPassword#2026",
        }
        with patch.dict(os.environ, env), \
             patch.object(attendance, "DATABASE_DIR", self.tmp_dir), \
             patch.object(attendance, "DATABASE_PATH", self.local_db), \
             patch.object(auth, "DATABASE_PATH", self.local_db):
            self._init_db_at(self.local_db)

            self.assertEqual(auth.verify_user("admin", "LocalAdminPassword#2026")["role"], "admin")
            self.assertEqual(auth.verify_user("kiosk", "LocalKioskPassword#2026")["role"], "kiosk")
            self.assertEqual(auth.verify_user("local_faculty", "LocalFacultyPassword#2026")["role"], "faculty")

            # Demo accounts MUST NOT exist or authenticate in local production mode
            self.assertIsNone(auth.verify_user("demo_admin", "DemoAdminPassword#2026"))
            self.assertIsNone(auth.verify_user("demo_faculty", "DemoFacultyPassword#2026"))
            self.assertIsNone(auth.verify_user("demo_student", "DemoStudentPassword#2026"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
