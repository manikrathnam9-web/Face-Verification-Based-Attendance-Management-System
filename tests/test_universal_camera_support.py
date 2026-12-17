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
from streamlit.testing.v1 import AppTest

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
from app.camera_worker import CameraAuthorizationError, WorkerRegistry
from app.face_engine import face_engine
import database.academic_schema as academic_schema
import database.attendance_queries as queries


def _unit_vec(idx: int) -> np.ndarray:
    v = np.zeros((512,), dtype=np.float32)
    v[idx] = 1.0
    return v


def _textured_bgr(tag: int, width: int = 320, height: int = 240) -> np.ndarray:
    img = np.full((height, width, 3), 125, dtype=np.uint8)
    for y in range(20, height - 20, 12):
        for x in range(20, width - 20, 12):
            if ((x + y) // 12) % 2 == 0:
                img[y:y + 12, x:x + 12] = 205
    img[0, 0] = [tag, 10, 20]
    return img


class TestUniversalCameraSupport(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="ucam_")
        self.tmp_db = os.path.join(self.tmp_dir, "attendance.db")
        self.tmp_prof = os.path.join(self.tmp_dir, "enrollment")
        self.tmp_emb = os.path.join(self.tmp_dir, "embeddings")
        self.tmp_photos = os.path.join(self.tmp_dir, "photos")
        for d in (self.tmp_prof, self.tmp_emb, self.tmp_photos):
            os.makedirs(d, exist_ok=True)

        self.env_patch = patch.dict(
            os.environ,
            {
                "ADMIN_PASSWORD": "AdminUniversalCam#2026",
                "KIOSK_PASSWORD": "KioskUniversalCam#2026",
                "CAM_RTSP_SECRET": "RtspPass!2026",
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

        academic.create_department("CSE-DS", "CSE (Data Science)", actor_role="admin")
        academic.create_branch("CSE-DS", "CSE (Data Science)", "CSE-DS", actor_role="admin")
        academic.create_subject("SUB1", "CS701", "AI Systems", "CSE-DS", "CSE-DS", "7", actor_role="admin")
        academic.register_faculty("FAC1", "Dr. Rao", "CSE-DS", "rao@kprit.edu.in", None, actor_role="admin")
        academic.create_classroom("CR101", "CSE Room 101", "Block A", "1", "CSE-DS", "CSE-DS", "A", 60, None, actor_role="admin")
        academic.create_classroom("CR202", "DS Room 202", "Block B", "2", "CSE-DS", "CSE-DS", "B", 60, None, actor_role="admin")

    def tearDown(self):
        for p in reversed(self.patchers):
            p.stop()
        self.env_patch.stop()
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_01_universal_source_types_and_classroom_scoping(self):
        """Register all 5 universal camera types, validate secrets, and isolate by classroom."""
        r1 = camera_mgr.register_camera("CAM_BUILTIN", "Laptop Cam", "BUILTIN_WEBCAM", device_index=0, classroom_id="CR101", actor_role="admin")
        r2 = camera_mgr.register_camera("CAM_USB_EXT", "External USB Cam", "USB_WEBCAM", device_index=1, classroom_id="CR101", actor_role="admin")
        r3 = camera_mgr.register_camera("CAM_IP_HTTP", "IP MJPEG Cam", "IP_CAMERA", stream_url="http://192.168.1.40:8080/video", classroom_id="CR101", actor_role="admin")
        r4 = camera_mgr.register_camera("CAM_RTSP_202", "CCTV RTSP 202", "RTSP", stream_url="rtsp://192.168.1.50:554/h264", username_ref="cctv", env_secret_key="CAM_RTSP_SECRET", classroom_id="CR202", actor_role="admin")
        r5 = camera_mgr.register_camera("CAM_NET_202", "FFmpeg Net Stream", "NETWORK_STREAM", stream_url="udp://127.0.0.1:5000", classroom_id="CR202", actor_role="admin")
        for res in (r1, r2, r3, r4, r5):
            self.assertTrue(res["success"], res.get("message"))

        cr101_cams = [c["camera_id"] for c in camera_mgr.list_cameras(active_only=True, classroom_id="CR101")]
        cr202_cams = [c["camera_id"] for c in camera_mgr.list_cameras(active_only=True, classroom_id="CR202")]
        self.assertEqual(set(cr101_cams), {"CAM_BUILTIN", "CAM_USB_EXT", "CAM_IP_HTTP"})
        self.assertEqual(set(cr202_cams), {"CAM_RTSP_202", "CAM_NET_202"})

        ok1, _ = camera_mgr.is_camera_authorized_for_classroom("CAM_BUILTIN", "CR101")
        ok_cross, msg_cross = camera_mgr.is_camera_authorized_for_classroom("CAM_RTSP_202", "CR101")
        self.assertTrue(ok1)
        self.assertFalse(ok_cross)
        self.assertIn("CR202", msg_cross)

        # Deactivating blocks authorization
        camera_mgr.set_camera_active("CAM_USB_EXT", False, actor_role="admin")
        ok_inact, msg_inact = camera_mgr.is_camera_authorized_for_classroom("CAM_USB_EXT", "CR101")
        self.assertFalse(ok_inact)
        self.assertIn("inactive", msg_inact.lower())

        # Unified metadata never exposes raw env secret
        meta = camera_mgr.UniversalCameraSource(camera_mgr.get_camera("CAM_RTSP_202")).get_metadata()
        self.assertNotIn("RtspPass!2026", str(meta))

    def test_02_live_preview_and_health_last_frame_timestamp(self):
        """Preview updates health=HEALTHY, resolution, last_frame_at, and releases VideoCapture cleanly."""
        camera_mgr.register_camera("CAM_PREV", "Preview Cam", "IP_CAMERA", stream_url="http://127.0.0.1:9999/stream", classroom_id="CR101", actor_role="admin")
        mock_cap = MagicMock()
        mock_cap.isOpened.return_value = True
        mock_cap.read.return_value = (True, _textured_bgr(1, 640, 480))

        with patch("app.camera_manager.cv2.VideoCapture", return_value=mock_cap):
            prev = camera_mgr.preview_camera_snapshot(camera_id="CAM_PREV")

        self.assertTrue(prev["success"], prev.get("message"))
        self.assertEqual(prev["frame_resolution"], "640x480")
        self.assertIsNotNone(prev["frame_rgb"])
        self.assertTrue(prev["last_frame_at"])
        mock_cap.release.assert_called_once()

        cam_row = camera_mgr.get_camera("CAM_PREV")
        self.assertEqual(cam_row["health_status"], "HEALTHY")
        self.assertEqual(cam_row["last_frame_at"], prev["last_frame_at"])

    def test_03_multi_camera_classroom_workers_and_attendance_dedup(self):
        """Run 2 authorized cameras in CR101 simultaneously, block cross-room cameras, switch safely, and deduplicate attendance."""
        camera_mgr.register_camera("CAM101_USB", "Room 101 USB", "BUILTIN_WEBCAM", device_index=0, classroom_id="CR101", sample_interval_sec=0.05, actor_role="admin")
        camera_mgr.register_camera("CAM101_RTSP", "Room 101 RTSP", "RTSP", stream_url="rtsp://127.0.0.1:8554/room101", env_secret_key="CAM_RTSP_SECRET", classroom_id="CR101", sample_interval_sec=0.05, actor_role="admin")
        camera_mgr.register_camera("CAM202_OTHER", "Room 202 Cam", "RTSP", stream_url="rtsp://127.0.0.1:8554/room202", classroom_id="CR202", actor_role="admin")

        v_s1 = _unit_vec(7)
        with patch.object(face_engine, "detect_faces", return_value=[SimpleNamespace(det_score=0.99, bbox=np.array([30, 30, 200, 200]), embedding=v_s1)]):
            enr = enrollment.enroll_student(
                "ST_MC_1", "Meera Nair", "CSE-DS", "4", _textured_bgr(2), "yes",
                roll_number="23CSE501", branch="CSE-DS", academic_year="2023-2027", current_year="4", semester="7", section="A",
            )
            self.assertTrue(enr["success"], enr.get("message"))

        ses = session_mgr.start_attendance_session("CR101", "SUB1", "FAC1", "CSE-DS", "4", "7", "A", started_by="admin", actor_role="admin")
        ses_id = ses["session_id"]

        reg = WorkerRegistry()
        mock_cap_usb = MagicMock()
        mock_cap_usb.isOpened.return_value = True
        mock_cap_usb.read.return_value = (True, _textured_bgr(10, 320, 240))

        mock_cap_rtsp = MagicMock()
        mock_cap_rtsp.isOpened.return_value = True
        mock_cap_rtsp.read.return_value = (True, _textured_bgr(11, 320, 240))

        def _cap_factory(src, *args, **kwargs):
            if isinstance(src, int):
                return mock_cap_usb
            return mock_cap_rtsp

        with patch("app.camera_manager.cv2.VideoCapture", side_effect=_cap_factory), \
             patch.object(face_engine, "detect_faces", return_value=[SimpleNamespace(det_score=0.99, bbox=np.array([30, 30, 200, 200]), embedding=v_s1)]):
            # Cross-classroom camera MUST be rejected
            with self.assertRaises(CameraAuthorizationError):
                reg.start_worker("CR101", camera_id="CAM202_OTHER", session_info=ses)

            # Start two distinct cameras inside CR101 concurrently
            reg.start_worker("CR101", camera_id="CAM101_USB", session_info=ses, consecutive_required=2, auto_record=True)
            reg.start_worker("CR101", camera_id="CAM101_RTSP", session_info=ses, consecutive_required=2, auto_record=True)
            self.assertEqual(len(reg.list_workers("CR101", active_only=True)), 2)

            # Duplicate worker on same camera rejected
            with self.assertRaises(RuntimeError):
                reg.start_worker("CR101", camera_id="CAM101_USB", session_info=ses)

            time.sleep(0.35)
            # Safe camera switch to single stream
            reg.switch_worker_camera("CR101", camera_id="CAM101_RTSP", session_info=ses, consecutive_required=2, auto_record=True)
            time.sleep(0.15)
            self.assertEqual(len(reg.list_workers("CR101", active_only=True)), 1)
            reg.stop_worker("CR101")
            self.assertEqual(len(reg.list_workers("CR101", active_only=True)), 0)

        # Despite both cameras seeing ST_MC_1 concurrently across multiple frames, exactly 1 attendance row exists
        conn = attendance.get_connection()
        rows = conn.execute("SELECT student_id, attendance_status FROM attendance WHERE session_id = ?", (ses_id,)).fetchall()
        conn.close()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], "ST_MC_1")

    def test_04_faculty_ui_shows_only_classroom_cameras(self):
        """Faculty UI lists only cameras registered to the session's classroom."""
        camera_mgr.register_camera("CAM_CR101_ONLY", "Room 101 Main", "RTSP", stream_url="rtsp://127.0.0.1:8554/r101", classroom_id="CR101", actor_role="admin")
        camera_mgr.register_camera("CAM_CR202_ONLY", "Room 202 Secret", "RTSP", stream_url="rtsp://127.0.0.1:8554/r202", classroom_id="CR202", actor_role="admin")
        ses = session_mgr.start_attendance_session("CR101", "SUB1", "FAC1", "CSE-DS", "4", "7", "A", started_by="admin", actor_role="admin")

        at = AppTest.from_file(os.path.join(PROJECT_ROOT, "app", "dashboard.py"), default_timeout=45)
        at.session_state["authenticated"] = True
        at.session_state["role"] = "admin"
        at.session_state["full_name"] = "KPRIT Admin"
        at.session_state["username"] = "admin"
        at.session_state["active_classroom_session_id"] = ses["session_id"]
        at.run()
        at.sidebar.radio[0].set_value("📸 Live Attendance & Verification")
        at.run()
        self.assertFalse(at.exception)
        sel_opts = " ".join(" ".join(sb.options) for sb in at.selectbox)
        self.assertIn("CAM_CR101_ONLY", sel_opts)
        self.assertNotIn("CAM_CR202_ONLY", sel_opts)


if __name__ == "__main__":
    unittest.main(verbosity=2)
