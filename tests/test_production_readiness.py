import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from streamlit.testing.v1 import AppTest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import app.academic_manager as academic
import app.attendance as attendance
import app.attendance_runner as attendance_runner
import app.auth as auth
import app.camera_manager as camera_mgr
import app.enrollment as enrollment
import app.runtime_config as runtime_config
import app.session_manager as session_mgr
from app.face_engine import face_engine
import database.academic_schema as academic_schema
import database.attendance_queries as queries


def _unit_vec(idx: int) -> np.ndarray:
    v = np.zeros((512,), dtype=np.float32)
    v[idx] = 1.0
    return v


def _textured_bgr(tag: int, width: int = 240, height: int = 240) -> np.ndarray:
    img = np.full((height, width, 3), 125, dtype=np.uint8)
    for y in range(25, height - 25, 12):
        for x in range(25, width - 25, 12):
            if ((x + y) // 12) % 2 == 0:
                img[y:y + 12, x:x + 12] = 205
    img[0, 0] = [tag, 15, 25]
    return img


class TestProductionReadiness(unittest.TestCase):
    def setUp(self):
        self.storage_root = tempfile.mkdtemp(prefix="prod_disk_")
        self.db_path = os.path.join(self.storage_root, "database", "attendance.db")
        self.prof_dir = os.path.join(self.storage_root, "data", "enrollment")
        self.emb_dir = os.path.join(self.storage_root, "data", "embeddings")
        self.photo_dir = os.path.join(self.storage_root, "data", "photos")

    def tearDown(self):
        shutil.rmtree(self.storage_root, ignore_errors=True)

    def test_01_runtime_config_storage_root_and_env_modes(self):
        with patch.dict(os.environ, {"APP_ENV": "production", "PUBLIC_DEMO_MODE": "false", "STORAGE_ROOT": self.storage_root}, clear=False):
            os.environ.pop("ATTENDANCE_DB_PATH", None)
            self.assertEqual(runtime_config.get_app_env(), "production")
            self.assertEqual(runtime_config.get_storage_root(), os.path.abspath(self.storage_root))
            self.assertEqual(runtime_config.get_database_path(), os.path.abspath(self.db_path))
            self.assertEqual(runtime_config.get_data_dir("embeddings"), os.path.abspath(self.emb_dir))

        with patch.dict(os.environ, {"APP_ENV": "production", "PUBLIC_DEMO_MODE": "true"}, clear=False):
            self.assertEqual(runtime_config.get_app_env(), "public_demo")

    def test_02_full_production_e2e_roles_enrollment_browser_capture_and_persistence(self):
        """End-to-end production test: env auth (4 roles) -> enroll -> browser capture -> SQLite persist -> portal."""
        env = {
            "APP_ENV": "production",
            "PUBLIC_DEMO_MODE": "false",
            "STORAGE_ROOT": self.storage_root,
            "ATTENDANCE_DB_PATH": self.db_path,
            "ADMIN_USERNAME": "prod_admin",
            "ADMIN_PASSWORD": "ProdAdminPassword#2026",
            "KIOSK_USERNAME": "prod_kiosk",
            "KIOSK_PASSWORD": "ProdKioskPassword#2026",
            "FACULTY_USERNAME": "prod_faculty",
            "FACULTY_PASSWORD": "ProdFacultyPassword#2026",
            "STUDENT_USERNAME": "prod_student",
            "STUDENT_PASSWORD": "ProdStudentPassword#2026",
            "STUDENT_LINKED_ID": "PROD_S01",
        }
        with patch.dict(os.environ, env), \
             patch.object(attendance, "DATABASE_DIR", os.path.dirname(self.db_path)), \
             patch.object(attendance, "DATABASE_PATH", self.db_path), \
             patch.object(auth, "DATABASE_PATH", self.db_path), \
             patch.object(enrollment, "DATABASE_DIR", os.path.dirname(self.db_path)), \
             patch.object(enrollment, "DATABASE_PATH", self.db_path), \
             patch.object(enrollment, "PROFILE_DIR", self.prof_dir), \
             patch.object(enrollment, "EMBEDDING_DIR", self.emb_dir), \
             patch.object(enrollment, "PHOTO_DIR", self.photo_dir), \
             patch.object(attendance_runner, "DATABASE_PATH", self.db_path), \
             patch.object(attendance_runner, "EMBEDDINGS_DIR", self.emb_dir), \
             patch.object(queries, "DATABASE_PATH", self.db_path):

            attendance.create_database()
            conn = sqlite3.connect(self.db_path)
            academic_schema.ensure_academic_schema(conn)
            conn.commit()
            conn.close()
            auth.init_auth_db()

            # 1. Verify all 4 independent production accounts authenticate
            u_adm = auth.verify_user("prod_admin", "ProdAdminPassword#2026")
            u_fac = auth.verify_user("prod_faculty", "ProdFacultyPassword#2026")
            u_kio = auth.verify_user("prod_kiosk", "ProdKioskPassword#2026")
            u_stu = auth.verify_user("prod_student", "ProdStudentPassword#2026")
            self.assertEqual(u_adm["role"], "admin")
            self.assertEqual(u_fac["role"], "faculty")
            self.assertEqual(u_kio["role"], "kiosk")
            self.assertEqual(u_stu["role"], "student")
            self.assertEqual(u_stu["linked_student_id"], "PROD_S01")

            # 2. Setup academic room, subject, faculty link, and real student enrollment
            self.assertTrue(academic.create_department("CSE-DS", "CSE Data Science", actor_role="admin")["success"])
            self.assertTrue(academic.create_branch("CSE-DS", "CSE Data Science", "CSE-DS", actor_role="admin")["success"])
            self.assertTrue(academic.create_subject("SUB_AI", "CS701", "AI Systems", "CSE-DS", "CSE-DS", "7", actor_role="admin")["success"])
            self.assertTrue(academic.register_faculty("FAC_P1", "Dr. Prod Faculty", "CSE-DS", "fac@kprit.edu.in", linked_username="prod_faculty", actor_role="admin")["success"])
            self.assertTrue(camera_mgr.register_camera("CAM_P1", "Room 101", "USB", device_index=0, classroom_id="CR_P1", actor_role="admin")["success"])
            self.assertTrue(academic.create_classroom("CR_P1", "Prod Room 101", "Block A", "1", "CSE-DS", "CSE-DS", "A", 60, "CAM_P1", actor_role="admin")["success"])
            self.assertTrue(academic.assign_faculty_subject("FAC_P1", "SUB_AI", "CR_P1", "CSE-DS", "7", "A", "2023-2027", actor_role="admin")["success"])

            vec = _unit_vec(42)
            with patch.object(face_engine, "detect_faces", return_value=[SimpleNamespace(det_score=0.99, bbox=np.array([30, 30, 200, 200]), embedding=vec)]):
                enr = enrollment.enroll_student(
                    "PROD_S01", "Kiran Prod", "CSE-DS", "4", _textured_bgr(1), "yes",
                    roll_number="23PROD01", branch="CSE-DS", academic_year="2023-2027",
                    current_year="4", semester="7", section="A",
                )
            self.assertTrue(enr["success"], enr.get("message"))
            self.assertTrue(os.path.isfile(os.path.join(self.emb_dir, "PROD_S01.npy")))

            # 3. Faculty starts session & captures browser camera frame -> marks persistent attendance
            ses = session_mgr.start_attendance_session(
                "CR_P1", "SUB_AI", "FAC_P1", "CSE-DS", "4", "7", "A",
                started_by="prod_faculty", actor_role="faculty",
            )
            self.assertTrue(ses["success"], ses.get("message"))

            tracker = attendance_runner.LiveAttendanceTracker(
                consecutive_required=1,
                session_id=ses["session_id"],
                classroom_id="CR_P1",
                subject_id="SUB_AI",
                faculty_id="FAC_P1",
                camera_id="BROWSER_WEBCAM",
                branch="CSE-DS",
                current_year="4",
                semester="7",
                section="A",
                session_start_time=ses["start_time"],
            )
            with patch.object(face_engine, "detect_faces", return_value=[SimpleNamespace(det_score=0.99, bbox=np.array([30, 30, 200, 200]), embedding=vec)]):
                _, evals, rec = tracker.process_frame(_textured_bgr(2), auto_record=True, quality_filter=True)

            self.assertEqual(len(rec), 1)
            self.assertEqual(evals[0]["result_code"], "RECOGNIZED")

            # 4. Verify persistence & student-scoped portal view
            portal = queries.get_scoped_student_portal_data("student", "PROD_S01")
            self.assertEqual(len(portal["history"]), 1)
            self.assertEqual(portal["history"][0]["attendance_status"], "PRESENT")

            # 5. Verify Faculty UI renders Remote Browser Camera Attendance expander
            at = AppTest.from_file(os.path.join(PROJECT_ROOT, "app", "dashboard.py"), default_timeout=45)
            at.session_state["authenticated"] = True
            at.session_state["role"] = "faculty"
            at.session_state["username"] = "prod_faculty"
            at.session_state["full_name"] = "Dr. Prod Faculty"
            at.session_state["active_classroom_session_id"] = ses["session_id"]
            at.run()
            at.sidebar.radio[0].set_value("📸 Live Attendance & Verification")
            at.run()
            self.assertFalse(at.exception)
            exp_labels = [e.label for e in at.expander]
            self.assertTrue(any("Remote Browser Camera Attendance" in lbl for lbl in exp_labels), exp_labels)


if __name__ == "__main__":
    unittest.main(verbosity=2)
