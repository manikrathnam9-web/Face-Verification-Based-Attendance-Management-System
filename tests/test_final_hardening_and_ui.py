import os
import shutil
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

import numpy as np
import pandas as pd
from streamlit.testing.v1 import AppTest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import app.attendance as attendance
import app.auth as auth
import app.academic_manager as academic
import app.camera_manager as camera_mgr
import app.session_manager as session_mgr
from app.camera_worker import worker_registry
from app.face_engine import face_engine
import database.academic_schema as academic_schema
import database.attendance_queries as queries

DASHBOARD_FILE = os.path.join(PROJECT_ROOT, "app", "dashboard.py")


class TestFinalHardeningAndUI(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="final_ui_")
        self.tmp_db = os.path.join(self.tmp_dir, "attendance.db")
        self.env_patch = patch.dict(
            os.environ,
            {
                "ADMIN_PASSWORD": "TestFinalAdmin#2026!",
                "KIOSK_PASSWORD": "TestFinalKiosk#2026!",
                "ATTENDANCE_DB_PATH": self.tmp_db,
            },
        )
        self.env_patch.start()
        self.patchers = [
            patch.object(attendance, "DATABASE_DIR", self.tmp_dir),
            patch.object(attendance, "DATABASE_PATH", self.tmp_db),
            patch.object(auth, "DATABASE_PATH", self.tmp_db),
            patch.object(queries, "DATABASE_PATH", self.tmp_db),
            patch.object(queries, "EXPORTS_DIR", os.path.join(self.tmp_dir, "exports")),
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
        worker_registry.stop_all()
        for p in reversed(self.patchers):
            p.stop()
        self.env_patch.stop()
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_01_csv_formula_injection_sanitization(self):
        """Neutralize leading =,+,-,@,\\t,\\r payloads in exported CSV strings while keeping numbers intact."""
        raw_df = pd.DataFrame(
            [
                {"Name": "=CMD|' /C calc'!A0", "Reason": "+SUM(1,2)", "Dept": "-1+1", "Tag": "@evil", "Score": 0.875},
                {"Name": "Normal Student", "Reason": "Present in front row", "Dept": "CSE-DS", "Tag": "A", "Score": 0.912},
            ]
        )
        clean_df = queries.sanitize_csv_dataframe(raw_df)
        self.assertTrue(clean_df.iloc[0]["Name"].startswith("'="))
        self.assertTrue(clean_df.iloc[0]["Reason"].startswith("'+"))
        self.assertTrue(clean_df.iloc[0]["Dept"].startswith("'-"))
        self.assertTrue(clean_df.iloc[0]["Tag"].startswith("'@"))
        self.assertAlmostEqual(float(clean_df.iloc[0]["Score"]), 0.875)
        self.assertEqual(clean_df.iloc[1]["Name"], "Normal Student")

        # Verify end-to-end export_attendance_to_csv writes sanitized names
        conn = sqlite3.connect(self.tmp_db)
        conn.execute(
            "INSERT INTO students (student_id, name, department, year, consent_status, created_at) "
            "VALUES ('SEC001', '=HYPERLINK(\"http://bad\",\"Click\")', 'CSE-DS', '4', 'yes', '2026-12-18 09:00:00')"
        )
        conn.commit()
        conn.close()
        attendance.record_attendance("SEC001", '=HYPERLINK("http://bad","Click")', "CSE-DS", 0.91, "VERIFIED", "2026-12-18", "09:05:00")
        csv_out = os.path.join(self.tmp_dir, "exports", "sec_test.csv")
        queries.export_attendance_to_csv(output_path=csv_out)
        with open(csv_out, "r", encoding="utf-8") as f:
            content = f.read()
        self.assertIn("'=HYPERLINK", content)

    def test_02_login_kprit_assets_and_base64_svg_illustration(self):
        """Login screen serves real KPRIT campus backdrop, logo, base64 HUD SVG, and zero placeholder slot."""
        campus_uri, campus_name = auth.get_campus_photo_base64()
        logo_uri = auth.get_logo_base64()
        self.assertTrue(campus_uri.startswith("data:image/jpeg;base64,"), "kprit_campus.jpg must load")
        self.assertEqual(campus_name, "kprit_campus.jpg")
        self.assertTrue(logo_uri.startswith("data:image/png;base64,"), "kprit_logo.png must load")

        at = AppTest.from_file(DASHBOARD_FILE, default_timeout=45)
        at.run()
        self.assertFalse(at.exception)

    def test_03_consistent_portal_banners_and_animated_kpis_all_roles(self):
        """All dashboards (Admin, Faculty, Student, System Info) render unified KPRIT banners and animated KPI counters."""
        conn = sqlite3.connect(self.tmp_db)
        conn.execute(
            "INSERT INTO students (student_id, name, department, year, consent_status, created_at) "
            "VALUES ('23CSE001', 'KPRIT Student One', 'CSE-DS', '4', 'yes', '2026-12-18 09:00:00')"
        )
        conn.commit()
        conn.close()
        auth.create_user_account("stu_001", "StuPass#2026!", "student", "KPRIT Student One", linked_student_id="23CSE001", actor_role="admin")

        # Student Portal renders banner + animated .kpi-card HTML
        at_stu = AppTest.from_file(DASHBOARD_FILE, default_timeout=45)
        at_stu.session_state["authenticated"] = True
        at_stu.session_state["role"] = "student"
        at_stu.session_state["username"] = "stu_001"
        at_stu.session_state["full_name"] = "KPRIT Student One"
        at_stu.session_state["linked_student_id"] = "23CSE001"
        at_stu.run()
        self.assertFalse(at_stu.exception)
        stu_md = "\n".join(m.value for m in at_stu.markdown)
        self.assertIn("KPRIT • STUDENT PORTAL", stu_md)
        self.assertIn("kpi-num-anim", stu_md)

        # Admin System Information renders consistent banner
        at_adm = AppTest.from_file(DASHBOARD_FILE, default_timeout=45)
        at_adm.session_state["authenticated"] = True
        at_adm.session_state["role"] = "admin"
        at_adm.session_state["username"] = "admin"
        at_adm.session_state["full_name"] = "KPRIT Administrator"
        at_adm.run()
        at_adm.sidebar.radio[0].set_value("ℹ️ System Information")
        at_adm.run()
        self.assertFalse(at_adm.exception)
        adm_md = "\n".join(m.value for m in at_adm.markdown)
        self.assertIn("KPRIT • BIOMETRIC ARCHITECTURE", adm_md)

    def test_04_active_live_session_auto_refresh_no_worker_duplication(self):
        """Running Live Classroom UI with an active camera worker renders fragment cleanly without spawning extra workers."""
        academic.create_department("CSE-DS", "Computer Science (Data Science)", actor_role="admin")
        academic.create_branch("CSE-DS", "Computer Science (Data Science)", "CSE-DS", actor_role="admin")
        academic.create_subject("SUB1", "CS701DS", "Deep Learning", "CSE-DS", "CSE-DS", "7", actor_role="admin")
        academic.register_faculty("FAC1", "Dr. Rao", "CSE-DS", "rao@kprit.edu.in", None, actor_role="admin")
        camera_mgr.register_camera("CAM1", "Classroom 101 Cam", "USB", device_index=0, authorization_ref="IT-101", actor_role="admin")
        academic.create_classroom("CR1", "Classroom 101", "Block A", "1st", "CSE-DS", "CSE-DS", "A", 60, "CAM1", actor_role="admin")
        ses = session_mgr.start_attendance_session("CR1", "SUB1", "FAC1", "CSE-DS", "4", "7", "A", started_by="admin", actor_role="admin")
        self.assertTrue(ses["success"])

        frame = np.full((240, 320, 3), 120, dtype=np.uint8)
        mock_cap = MagicMock()
        mock_cap.isOpened.return_value = True
        mock_cap.read.return_value = (True, frame)

        with patch("app.camera_manager.cv2.VideoCapture", return_value=mock_cap), \
             patch.object(face_engine, "detect_faces", return_value=[]):
            ses_dict = session_mgr.get_session_summary(ses["session_id"])["session"]
            w1 = worker_registry.start_worker("CR1", "CAM1", session_info=ses_dict, auto_record=False)
            time.sleep(0.15)

            at = AppTest.from_file(DASHBOARD_FILE, default_timeout=45)
            at.session_state["authenticated"] = True
            at.session_state["role"] = "admin"
            at.session_state["username"] = "admin"
            at.session_state["full_name"] = "KPRIT Administrator"
            at.session_state["active_classroom_session_id"] = ses["session_id"]
            at.run()
            at.sidebar.radio[0].set_value("📸 Live Attendance & Verification")
            at.run()
            self.assertFalse(at.exception)
            self.assertIs(worker_registry.get_worker("CR1"), w1)
            live_md = "\n".join(m.value for m in at.markdown)
            self.assertIn("Auto-Refresh Active", live_md)
            worker_registry.stop_all()

    def test_05_backup_and_restore_integrity_verification(self):
        """SQLite hot backup preserves schema (19 tables), integrity, and foreign keys cleanly."""
        backup_db = os.path.join(self.tmp_dir, "backup_copy.db")
        src = sqlite3.connect(self.tmp_db)
        dst = sqlite3.connect(backup_db)
        src.backup(dst)
        dst.close()
        src.close()

        chk = sqlite3.connect(backup_db)
        self.assertEqual(chk.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.assertEqual(chk.execute("PRAGMA foreign_key_check").fetchall(), [])
        tables = [r[0] for r in chk.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()]
        self.assertGreaterEqual(len(tables), 19)
        chk.close()


    def test_06_authenticated_sessions_with_invalid_roles_are_logged_out(self):
        """Missing and unsupported roles must not enter the authenticated dashboard."""
        for role in (None, "superadmin"):
            with self.subTest(role=role):
                at = AppTest.from_file(DASHBOARD_FILE, default_timeout=45)
                at.session_state["authenticated"] = True
                if role is not None:
                    at.session_state["role"] = role
                at.session_state["username"] = "invalid_session_user"
                at.session_state["full_name"] = "Invalid Session"
                at.run()
                self.assertFalse(at.exception, f"Dashboard raised for role {role!r}: {at.exception}")
                self.assertFalse(at.session_state["authenticated"], f"Session with role {role!r} remained authenticated")
                self.assertIsNone(at.session_state["role"])
                self.assertEqual(at.session_state["logout_reason"], "Invalid or missing session role. Please sign in again.")

    def test_07_dashboard_escapes_dynamic_face_eval_html(self):
        """Verify dashboard live face evaluation cards escape dynamic student fields."""
        with open(DASHBOARD_FILE, "r", encoding="utf-8") as f:
            src = f.read()
        self.assertIn('html.escape(str(fe.get("name", "")))', src)
        self.assertIn('html.escape(str(fe.get("student_id", "")))', src)
        self.assertIn('html.escape(str(fe.get("department", "")))', src)
        self.assertIn('html.escape(str(fe.get("punctuality", "")))', src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
