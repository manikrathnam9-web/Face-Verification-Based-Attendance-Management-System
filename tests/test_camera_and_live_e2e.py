import os
import shutil
import sqlite3
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import cv2
import numpy as np

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import app.attendance as attendance
import app.auth as auth
import app.enrollment as enrollment
import app.academic_manager as academic
import app.camera_manager as camera_mgr
import app.session_manager as session_mgr
import app.attendance_runner as attendance_runner
from app.camera_worker import ClassroomCameraWorker, WorkerRegistry
from app.face_engine import face_engine
import database.academic_schema as academic_schema
import database.attendance_queries as queries


def _unit_vec(index: int) -> np.ndarray:
    v = np.zeros((512,), dtype=np.float32)
    v[index] = 1.0
    return v


def _angle_vec(primary_idx: int, tilt_idx: int, tilt_weight: float = 0.65) -> np.ndarray:
    v = np.zeros((512,), dtype=np.float32)
    v[primary_idx] = 1.0
    v[tilt_idx] = tilt_weight
    v /= np.linalg.norm(v)
    return v


def _make_textured_frame(tag: int, luma_base: int = 120) -> np.ndarray:
    img = np.full((240, 240, 3), luma_base, dtype=np.uint8)
    hi = min(250, luma_base + 80)
    for y in range(40, 180, 10):
        for x in range(40, 180, 10):
            if ((x + y) // 10) % 2 == 0:
                img[y:y + 10, x:x + 10] = hi
    img[0, 0] = [tag, 0, 0]
    return img


class TestCameraAndLiveE2E(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="cam_e2e_")
        self.tmp_db = os.path.join(self.tmp_dir, "attendance.db")
        self.tmp_prof = os.path.join(self.tmp_dir, "enrollment")
        self.tmp_emb = os.path.join(self.tmp_dir, "embeddings")
        self.tmp_photos = os.path.join(self.tmp_dir, "photos")
        for d in (self.tmp_prof, self.tmp_emb, self.tmp_photos):
            os.makedirs(d, exist_ok=True)

        self.env_patch = patch.dict(
            os.environ,
            {
                "ADMIN_PASSWORD": "CamTestAdmin#2026!",
                "KIOSK_PASSWORD": "CamTestKiosk#2026!",
                "ATTENDANCE_DB_PATH": self.tmp_db,
            },
        )
        self.env_patch.start()

        self.patchers = [
            patch.object(attendance, "DATABASE_DIR", self.tmp_dir),
            patch.object(attendance, "DATABASE_PATH", self.tmp_db),
            patch.object(auth, "DATABASE_PATH", self.tmp_db),
            patch.object(enrollment, "DATABASE_DIR", self.tmp_dir),
            patch.object(enrollment, "DATABASE_PATH", self.tmp_db),
            patch.object(enrollment, "PROFILE_DIR", self.tmp_prof),
            patch.object(enrollment, "EMBEDDING_DIR", self.tmp_emb),
            patch.object(enrollment, "PHOTO_DIR", self.tmp_photos),
            patch.object(attendance_runner, "DATABASE_PATH", self.tmp_db),
            patch.object(attendance_runner, "EMBEDDINGS_DIR", self.tmp_emb),
            patch.object(queries, "DATABASE_PATH", self.tmp_db),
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

    def test_01_camera_detection_failure_states_and_device_lock(self):
        """Verify USB probe order, unavailable/permission failures, standardized states, and device lock."""
        good_cap = MagicMock()
        good_cap.isOpened.return_value = True
        good_cap.read.return_value = (True, _make_textured_frame(1))

        with patch("app.camera_manager.cv2.VideoCapture", return_value=good_cap):
            found = camera_mgr.detect_available_cameras(max_index=2, require_all=False)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["device_index"], 0)
        good_cap.release.assert_called()

        # Unavailable / permission-denied camera fails gracefully
        bad_cap = MagicMock()
        bad_cap.isOpened.return_value = False
        with patch("app.camera_manager.cv2.VideoCapture", return_value=bad_cap):
            cap_res, err = camera_mgr.open_camera_with_backoff({"source_type": "USB", "device_index": 0}, max_retries=2, base_delay_sec=0.01)
            self.assertIsNone(cap_res)
            self.assertIsNotNone(err)

        # Device lock prevents two classrooms opening USB index 0 simultaneously
        reg = WorkerRegistry()
        with patch("app.camera_manager.cv2.VideoCapture", return_value=good_cap), \
             patch.object(face_engine, "detect_faces", return_value=[]):
            w = reg.start_worker("CR_101", device_index=0, auto_record=False)
            time.sleep(0.15)
            self.assertEqual(w.connection_state, "CONNECTED")
            with self.assertRaises(RuntimeError):
                reg.start_worker("CR_102", device_index=0, auto_record=False)
            reg.stop_all()
            self.assertEqual(w.connection_state, "DISCONNECTED")

    def test_02_quality_brightness_and_multiangle_enrollment_matching(self):
        """Verify dark-frame rejection, multi-angle enrollment summary, and multi-template recognition."""
        dark_img = np.full((240, 240, 3), 5, dtype=np.uint8)
        dark_face = SimpleNamespace(det_score=0.95, bbox=np.array([40, 40, 180, 180]), embedding=_unit_vec(1))
        ok_dark, msg_dark = face_engine.check_quality(dark_img, dark_face)
        self.assertFalse(ok_dark)
        self.assertIn("dark", msg_dark.lower())

        f_front = _make_textured_frame(10)
        f_left = _make_textured_frame(11)
        f_right = _make_textured_frame(12)
        f_bad_noface = _make_textured_frame(13)

        v_front = _unit_vec(5)
        v_left = _angle_vec(5, 6, 0.72)
        v_right = _angle_vec(5, 7, 0.72)

        def _detect(img):
            t = int(img[0, 0, 0])
            if t == 10:
                return [SimpleNamespace(det_score=0.99, bbox=np.array([40, 40, 180, 180]), embedding=v_front)]
            if t == 11:
                return [SimpleNamespace(det_score=0.97, bbox=np.array([40, 40, 180, 180]), embedding=v_left)]
            if t == 12:
                return [SimpleNamespace(det_score=0.96, bbox=np.array([40, 40, 180, 180]), embedding=v_right)]
            return []

        with patch.object(face_engine, "detect_faces", side_effect=_detect):
            res = enrollment.enroll_student(
                "ST_MA_01", "Priya Sharma", "CSE-DS", "4", f_front, "yes",
                roll_number="23CSE101", branch="CSE-DS", academic_year="2023-2027",
                current_year="4", semester="7", section="A",
                angle_images={"left": f_left, "right": f_right, "up": f_bad_noface},
            )
        self.assertTrue(res["success"], res.get("message"))
        self.assertEqual(res["accepted_angles"], ["front", "left", "right"])
        rejected_items = [x for x in res["sample_summary"] if not x["accepted"]]
        self.assertEqual(len(rejected_items), 1)
        self.assertEqual(rejected_items[0]["angle"], "up")

        # Multi-template matching identifies slightly turned angle confidently without intra-student margin penalty
        loaded = attendance_runner.load_enrolled_students(branch="CSE-DS", current_year="4", semester="7", section="A")
        self.assertEqual(len(loaded), 1)
        self.assertEqual(len(loaded[0]["embeddings"]), 3)

        query_left_turn = _angle_vec(5, 6, 0.75)
        match_res = face_engine.identify_1_to_n(query_left_turn, loaded, threshold=0.58, min_margin=0.05)
        self.assertTrue(match_res["verified"])
        self.assertEqual(match_res["best_student"]["student_id"], "ST_MA_01")
        self.assertGreater(match_res["best_score"], 0.99)

    def test_03_db_lookup_section_guard_closed_session_and_e2e_workflow(self):
        """End-to-end: enroll -> live frame stabilization -> DB lookup -> attendance -> review -> close."""
        academic.create_department("CSE-DS", "CSE (Data Science)", actor_role="admin")
        academic.create_branch("CSE-DS", "CSE (Data Science)", "CSE-DS", actor_role="admin")
        academic.create_subject("SUB1", "CS701", "AI Systems", "CSE-DS", "CSE-DS", "7", actor_role="admin")
        academic.register_faculty("FAC1", "Dr. Rao", "CSE-DS", "rao@kprit.edu.in", None, actor_role="admin")
        camera_mgr.register_camera("CAM1", "Hall 101", "USB", device_index=0, authorization_ref="IT-101", actor_role="admin")
        academic.create_classroom("CR1", "Hall 101", "Block A", "1", "CSE-DS", "CSE-DS", "A", 60, "CAM1", actor_role="admin")

        v_a = _unit_vec(15)
        v_b = _unit_vec(25)  # Student in wrong section B
        with patch.object(face_engine, "detect_faces", return_value=[SimpleNamespace(det_score=0.99, bbox=np.array([40, 40, 180, 180]), embedding=v_a)]):
            self.assertTrue(enrollment.enroll_student(
                "ST_A1", "Aarav One", "CSE-DS", "4", _make_textured_frame(1), "yes",
                roll_number="23CSE001", branch="CSE-DS", academic_year="2023-2027", current_year="4", semester="7", section="A"
            )["success"])
        with patch.object(face_engine, "detect_faces", return_value=[SimpleNamespace(det_score=0.99, bbox=np.array([40, 40, 180, 180]), embedding=v_b)]):
            self.assertTrue(enrollment.enroll_student(
                "ST_B1", "Bala SecB", "CSE-DS", "4", _make_textured_frame(2), "yes",
                roll_number="23CSE099", branch="CSE-DS", academic_year="2023-2027", current_year="4", semester="7", section="B"
            )["success"])

        # Section B student rejected against Section A session by resolve_enrolled_student_db_record
        ses = session_mgr.start_attendance_session("CR1", "SUB1", "FAC1", "CSE-DS", "4", "7", "A", started_by="admin", actor_role="admin")
        ses_id = ses["session_id"]
        rec_a, msg_a = attendance_runner.resolve_enrolled_student_db_record("ST_A1", session_id=ses_id)
        rec_b, msg_b = attendance_runner.resolve_enrolled_student_db_record("ST_B1", session_id=ses_id)
        self.assertIsNotNone(rec_a, msg_a)
        self.assertEqual(rec_a["roll_number"], "23CSE001")
        self.assertEqual(rec_a["academic_year"], "2023-2027")
        self.assertIsNone(rec_b)
        self.assertIn("section", msg_b.lower())

        # Live tracker recognizes Section A student, verifies DB fields, marks once, prevents duplicate on 3rd frame
        tracker = attendance_runner.LiveAttendanceTracker(
            consecutive_required=2, session_id=ses_id, classroom_id="CR1", subject_id="SUB1",
            faculty_id="FAC1", camera_id="CAM1", branch="CSE-DS", current_year="4", semester="7", section="A"
        )
        frame_faces = [
            SimpleNamespace(det_score=0.99, bbox=np.array([20, 40, 140, 180]), embedding=v_a),
            SimpleNamespace(det_score=0.99, bbox=np.array([150, 40, 260, 180]), embedding=_unit_vec(99)),  # Unknown
        ]
        fr = _make_textured_frame(50)
        with patch.object(face_engine, "detect_faces", return_value=frame_faces):
            _, evals1, rec1 = tracker.process_frame(fr, auto_record=True)
            _, evals2, rec2 = tracker.process_frame(fr, auto_record=True)
            _, evals3, rec3 = tracker.process_frame(fr, auto_record=True)

        self.assertEqual(len(rec1), 0)
        self.assertEqual(len(rec2), 1)
        self.assertEqual(len(rec3), 0)
        self.assertEqual(evals2[0]["result_code"], "RECOGNIZED")
        self.assertEqual(evals2[0]["roll_number"], "23CSE001")
        self.assertEqual(evals2[0]["academic_year"], "2023-2027")
        self.assertEqual(evals2[0]["section"], "A")
        self.assertEqual(evals2[1]["result_code"], "UNKNOWN")
        self.assertEqual(evals3[0]["result_code"], "DUPLICATE")

        # Close session -> closed session blocks subsequent DB resolution
        self.assertTrue(session_mgr.close_attendance_session(ses_id, closed_by="admin", actor_role="admin")["success"])
        closed_rec, closed_msg = attendance_runner.resolve_enrolled_student_db_record("ST_A1", session_id=ses_id)
        self.assertIsNone(closed_rec)
        self.assertIn("CLOSED", closed_msg)


if __name__ == "__main__":
    unittest.main(verbosity=2)
