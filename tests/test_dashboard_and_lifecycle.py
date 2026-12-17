import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import cv2
import numpy as np
from streamlit.testing.v1 import AppTest
import app.attendance as attendance
import app.auth as auth
import app.enrollment as enrollment
from app.face_engine import face_engine
import database.attendance_queries as queries


def _unit_vec(index: int) -> np.ndarray:
    v = np.zeros((512,), dtype=np.float32)
    v[index] = 1.0
    return v


def _make_textured_frame(tag: int) -> np.ndarray:
    img = np.full((240, 240, 3), 120, dtype=np.uint8)
    for y in range(40, 180, 10):
        for x in range(40, 180, 10):
            if ((x + y) // 10) % 2 == 0:
                img[y:y + 10, x:x + 10] = 200
    img[0, 0] = [tag, 0, 0]
    return img

DASHBOARD_FILE = os.path.join(PROJECT_ROOT, "app", "dashboard.py")


class TestDashboardAndStudentLifecycle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("ADMIN_PASSWORD", "TestEnvAdminSecurePassword2026!")
        os.environ.setdefault("KIOSK_PASSWORD", "TestEnvKioskSecurePassword2026!")

    def test_01_student_lifecycle_edit_deactivate_safe_delete(self):
        """Verify student update, deactivation/reactivation, and safe delete policy in isolated DB."""
        tmp_dir = tempfile.mkdtemp(prefix="lifecycle_")
        try:
            tmp_db = os.path.join(tmp_dir, "attendance.db")
            tmp_prof = os.path.join(tmp_dir, "enrollment")
            tmp_emb = os.path.join(tmp_dir, "embeddings")
            os.makedirs(tmp_prof, exist_ok=True)
            os.makedirs(tmp_emb, exist_ok=True)

            img_b = _make_textured_frame(11)
            img_a = _make_textured_frame(22)
            face_b = type("Face", (), {"det_score": 0.99, "bbox": np.array([40, 40, 180, 180]), "embedding": _unit_vec(10)})()
            face_a = type("Face", (), {"det_score": 0.99, "bbox": np.array([40, 40, 180, 180]), "embedding": _unit_vec(20)})()

            def _mock_detect(frame):
                if frame is not None and frame.shape == (240, 240, 3) and int(frame[0, 0, 0]) == 11:
                    return [face_b]
                if frame is not None and frame.shape == (240, 240, 3) and int(frame[0, 0, 0]) == 22:
                    return [face_a]
                return []

            with patch.object(enrollment, "DATABASE_PATH", tmp_db), \
                 patch.object(enrollment, "DATABASE_DIR", tmp_dir), \
                 patch.object(enrollment, "PROFILE_DIR", tmp_prof), \
                 patch.object(enrollment, "EMBEDDING_DIR", tmp_emb), \
                 patch.object(attendance, "DATABASE_PATH", tmp_db), \
                 patch.object(attendance, "DATABASE_DIR", tmp_dir), \
                 patch.object(face_engine, "detect_faces", side_effect=_mock_detect):
                attendance.create_database()
                res = enrollment.enroll_student("ST501", "Initial Name", "CSE-DS", "3", img_b, "yes")
                self.assertTrue(res["success"], res.get("message"))

                # Update metadata
                upd = enrollment.update_student_details("ST501", "Updated Name", "CSE-AIML", "4")
                self.assertTrue(upd["success"], upd.get("message"))
                with open(os.path.join(tmp_prof, "ST501.json"), "r", encoding="utf-8") as f:
                    prof = json.load(f)
                self.assertEqual(prof["name"], "Updated Name")
                self.assertEqual(prof["department"], "CSE-AIML")
                self.assertEqual(prof["year"], "4")

                # Deactivate & reactivate
                deact = enrollment.set_student_active_status("ST501", False)
                self.assertTrue(deact["success"])
                conn = sqlite3.connect(tmp_db)
                self.assertEqual(
                    conn.execute("SELECT consent_status FROM students WHERE student_id='ST501'").fetchone()[0],
                    "inactive",
                )
                conn.close()
                self.assertTrue(enrollment.set_student_active_status("ST501", True)["success"])

                # Delete blocked once attendance exists
                att = attendance.record_attendance("ST501", "Updated Name", "CSE-AIML", 0.90, "VERIFIED", "2026-10-12", "09:10:00")
                self.assertTrue(att["success"])
                blocked_del = enrollment.delete_student("ST501")
                self.assertFalse(blocked_del["success"])
                self.assertIn("Cannot delete", blocked_del["message"])

                # Enroll ST502 with 0 attendance -> safe delete succeeds
                res2 = enrollment.enroll_student("ST502", "Temp Student", "CSE", "2", img_a, "yes")
                self.assertTrue(res2["success"])
                ok_del = enrollment.delete_student("ST502")
                self.assertTrue(ok_del["success"])
                self.assertFalse(os.path.exists(os.path.join(tmp_emb, "ST502.npy")))
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def test_02_faculty_role_dashboard_access_and_restrictions(self):
        """Verify faculty user sees authorized views and does not see admin user/edit controls."""
        at = AppTest.from_file(DASHBOARD_FILE, default_timeout=45)
        at.session_state["authenticated"] = True
        at.session_state["role"] = "faculty"
        at.session_state["full_name"] = "Faculty Member"
        at.session_state["username"] = "faculty_demo"
        at.run()

        self.assertFalse(at.exception, f"Faculty dashboard threw exception: {at.exception}")
        sidebar_md = "\n".join(m.value for m in at.sidebar.markdown)
        self.assertIn("FACULTY (faculty_demo)", sidebar_md)

        options = list(at.sidebar.radio[0].options)
        for option in options:
            at.sidebar.radio[0].set_value(option)
            at.run()
            self.assertFalse(at.exception, f"Faculty navigation to {option} failed: {at.exception}")

        # Navigate to Student Management and verify admin-only User Management tab is absent
        at.sidebar.radio[0].set_value("👥 Student Management")
        at.run()
        tab_labels = [t.label for t in at.tabs]
        self.assertNotIn("🔐 User & RBAC Management", tab_labels)
        self.assertNotIn("✍️ Enroll New Student", tab_labels)

    def test_03_student_role_portal_isolation(self):
        """Verify student role sees only My Attendance Portal with own data and no admin/kiosk views."""
        tmp_dir = tempfile.mkdtemp(prefix="stu_portal_")
        try:
            tmp_db = os.path.join(tmp_dir, "attendance.db")
            with patch.object(attendance, "DATABASE_PATH", tmp_db), \
                 patch.object(attendance, "DATABASE_DIR", tmp_dir), \
                 patch.object(queries, "DATABASE_PATH", tmp_db), \
                 patch.object(auth, "DATABASE_PATH", tmp_db):
                attendance.create_database()
                auth.init_auth_db()
                conn = sqlite3.connect(tmp_db)
                conn.execute("INSERT INTO students VALUES ('STU001', 'Student One', 'CSE-DS', '4', 'yes', '2026-10-01 09:00:00')")
                conn.execute("INSERT INTO students VALUES ('STU002', 'Student Two', 'CSE-DS', '4', 'yes', '2026-10-01 09:00:00')")
                conn.commit()
                conn.close()
                attendance.record_attendance("STU001", "Student One", "CSE-DS", 0.90, "VERIFIED", "2026-10-08", "09:10:00")
                attendance.record_attendance("STU002", "Student Two", "CSE-DS", 0.91, "VERIFIED", "2026-10-08", "09:15:00")

                at = AppTest.from_file(DASHBOARD_FILE, default_timeout=45)
                at.session_state["authenticated"] = True
                at.session_state["role"] = "student"
                at.session_state["full_name"] = "Student One"
                at.session_state["username"] = "stu_001"
                at.session_state["linked_student_id"] = "STU001"
                at.run()

                self.assertFalse(at.exception, f"Student portal threw exception: {at.exception}")
                nav_radio = at.sidebar.radio[0]
                self.assertEqual(nav_radio.options, ["🎓 My Attendance Portal"])

                all_md = "\n".join(m.value for m in at.markdown)
                self.assertIn("STU001", all_md)
                self.assertNotIn("Student Two", all_md)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def test_04_admin_tabs_and_punctuality_analytics(self):
        """Verify admin Student Management includes lifecycle & RBAC tabs and Punctuality has analytics tabs."""
        at = AppTest.from_file(DASHBOARD_FILE, default_timeout=45)
        at.session_state["authenticated"] = True
        at.session_state["role"] = "admin"
        at.session_state["full_name"] = "KPRIT Administrator"
        at.session_state["username"] = "admin"
        at.run()

        nav_radio = at.sidebar.radio[0]
        nav_radio.set_value("👥 Student Management")
        at.run()
        self.assertFalse(at.exception)
        sm_tab_labels = [t.label for t in at.tabs]
        self.assertIn("✏️ Edit / Deactivate Students", sm_tab_labels)
        self.assertIn("🔐 User & RBAC Management", sm_tab_labels)

        at.sidebar.radio[0].set_value("⏰ Punctuality Analytics")
        at.run()
        self.assertFalse(at.exception)
        p_tab_labels = [t.label for t in at.tabs]
        self.assertIn("📅 Daily Summary & Absentees", p_tab_labels)
        self.assertIn("🗓️ Monthly & Department Reports", p_tab_labels)

        at.sidebar.radio[0].set_value("📋 Attendance History")
        at.run()
        self.assertFalse(at.exception)
        # On a fresh empty DB, Attendance History displays the empty-state message cleanly
        if at.info and any("No attendance records" in i.value for i in at.info):
            tmp_dir = tempfile.mkdtemp(prefix="hist_dl_")
            try:
                tmp_db = os.path.join(tmp_dir, "attendance.db")
                with patch.object(attendance, "DATABASE_PATH", tmp_db), \
                     patch.object(attendance, "DATABASE_DIR", tmp_dir), \
                     patch.object(queries, "DATABASE_PATH", tmp_db), \
                     patch.object(auth, "DATABASE_PATH", tmp_db), \
                     patch.dict(os.environ, {"ATTENDANCE_DB_PATH": tmp_db}):
                    attendance.create_database()
                    auth.init_auth_db()
                    conn = sqlite3.connect(tmp_db)
                    conn.execute("INSERT INTO students VALUES ('STU001', 'Student One', 'CSE-DS', '4', 'yes', '2026-10-01 09:00:00')")
                    conn.commit()
                    conn.close()
                    attendance.record_attendance("STU001", "Student One", "CSE-DS", 0.90, "VERIFIED", "2026-10-08", "09:10:00")

                    at_pop = AppTest.from_file(DASHBOARD_FILE, default_timeout=45)
                    at_pop.session_state["authenticated"] = True
                    at_pop.session_state["role"] = "admin"
                    at_pop.session_state["full_name"] = "KPRIT Administrator"
                    at_pop.session_state["username"] = "admin"
                    at_pop.run()
                    at_pop.sidebar.radio[0].set_value("📋 Attendance History")
                    at_pop.run()
                    self.assertFalse(at_pop.exception)
                    self.assertTrue(len(at_pop.get("download_button")) >= 1)
            finally:
                shutil.rmtree(tmp_dir, ignore_errors=True)
        else:
            self.assertTrue(len(at.get("download_button")) >= 1)

    def test_05_main_cli_help_and_summary(self):
        """Verify main.py CLI entrypoint executes --help and --summary cleanly."""
        res_help = subprocess.run(
            [sys.executable, "main.py", "--help"],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(res_help.returncode, 0, res_help.stderr)

        res_sum = subprocess.run(
            [sys.executable, "main.py", "--summary"],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(res_sum.returncode, 0, res_sum.stderr)
        self.assertIn("ATTENDANCE SYSTEM METRICS SUMMARY", res_sum.stdout)


if __name__ == "__main__":
    suite = unittest.TestLoader().loadTestsFromTestCase(TestDashboardAndStudentLifecycle)
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
