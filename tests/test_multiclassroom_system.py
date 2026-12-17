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
from app.camera_worker import ClassroomCameraWorker
from app.face_engine import face_engine
import database.attendance_queries as queries
import database.punctuality as punctuality
from streamlit.testing.v1 import AppTest


def _basis(idx: int) -> np.ndarray:
    v = np.zeros((512,), dtype=np.float32)
    v[idx] = 1.0
    return v


def _make_textured_frame(tag: int, width: int = 240, height: int = 240) -> np.ndarray:
    img = np.full((height, width, 3), 120, dtype=np.uint8)
    for y in range(40, min(180, height), 10):
        for x in range(40, min(180, width), 10):
            if ((x + y) // 10) % 2 == 0:
                img[y:y + 10, x:x + 10] = 200
    img[0, 0] = [tag, 0, 0]
    return img


class TestMultiClassroomSystem(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="mc_test_")
        self.tmp_db = os.path.join(self.tmp_dir, "attendance.db")
        self.tmp_prof = os.path.join(self.tmp_dir, "enrollment")
        self.tmp_emb = os.path.join(self.tmp_dir, "embeddings")
        self.tmp_photos = os.path.join(self.tmp_dir, "photos")
        for d in (self.tmp_prof, self.tmp_emb, self.tmp_photos):
            os.makedirs(d, exist_ok=True)

        self.env_patch = patch.dict(
            os.environ,
            {
                "ADMIN_PASSWORD": "AdminTestPassword#2026",
                "KIOSK_PASSWORD": "KioskTestPassword#2026",
                "CAM_101_PASS": "SuperSecretRtspPass99",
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
            patch.object(punctuality, "DATABASE_PATH", self.tmp_db),
        ]
        for p in self.patchers:
            p.start()

        attendance.create_database()
        auth.init_auth_db()

    def tearDown(self):
        for p in reversed(self.patchers):
            p.stop()
        self.env_patch.stop()
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _seed_academic_baseline(self):
        academic.create_department("CSE", "Computer Science & Engineering", "admin")
        academic.create_branch("CSE-DS", "CSE (Data Science)", "CSE", "admin")
        academic.create_academic_year("2023-2027", "admin")
        academic.create_semester("7", "Semester 7", 4, "admin")
        academic.create_section("A", "Section A", "CSE-DS", "7", "admin")
        academic.create_section("B", "Section B", "CSE-DS", "7", "admin")

        auth.create_user_account("fac_sharma", "FacultyPass#1", role="faculty", full_name="Dr. Sharma", actor_role="admin")
        auth.create_user_account("fac_other", "FacultyPass#2", role="faculty", full_name="Prof. Rao", actor_role="admin")
        academic.register_faculty("FAC01", "Dr. Sharma", "CSE", "sharma@college.edu", linked_username="fac_sharma", actor_role="admin")
        academic.register_faculty("FAC02", "Prof. Rao", "CSE", "rao@college.edu", linked_username="fac_other", actor_role="admin")

        academic.create_subject("SUB_ML", "CS701", "Machine Learning", "CSE", "CSE-DS", "7", actor_role="admin")
        academic.create_subject("SUB_DB", "CS702", "Distributed Systems", "CSE", "CSE-DS", "7", actor_role="admin")

        camera_mgr.register_camera("CAM101", "Classroom 101 Cam", "USB", device_index=0, authorization_ref="IT-AUTH-101", actor_role="admin")
        camera_mgr.register_camera(
            "CAM202", "Classroom 202 RTSP", "RTSP",
            stream_url="rtsp://192.168.10.22:554/stream1",
            env_secret_key="CAM_101_PASS", username_ref="camop",
            authorization_ref="IT-AUTH-202", actor_role="admin",
        )
        academic.create_classroom("CR101", "CSE Classroom 101", "Block A", "1", "CSE", "CSE-DS", "A", 60, "CAM101", "admin")
        academic.create_classroom("CR202", "DS Classroom 202", "Block B", "2", "CSE", "CSE-DS", "B", 60, "CAM202", "admin")
        academic.assign_faculty_subject("FAC01", "SUB_ML", "CR101", "CSE-DS", "7", "A", "2023-2027", "admin")
        academic.assign_faculty_subject("FAC01", "SUB_DB", "CR101", "CSE-DS", "7", "A", "2023-2027", "admin")

    def test_01_multi_session_same_day_and_dual_uniqueness(self):
        """Students can attend multiple distinct sessions on the same date while duplicate session inserts fail."""
        self._seed_academic_baseline()
        conn = attendance.get_connection()
        conn.execute("INSERT INTO students VALUES ('SYN01', 'Student One', 'CSE', '4', 'yes', '2026-10-01 09:00:00')")
        conn.commit()
        conn.close()

        s1 = session_mgr.start_attendance_session("CR101", "SUB_ML", "FAC01", "CSE-DS", "4", "7", "A", session_date="2026-11-10", start_time="09:00:00", started_by="fac_sharma", actor_role="faculty")
        self.assertTrue(s1["success"], s1.get("message"))
        r1 = attendance.record_attendance("SYN01", "Student One", "CSE", 0.91, "VERIFIED", "2026-11-10", "09:03:00", session_id=s1["session_id"], classroom_id="CR101", subject_id="SUB_ML", faculty_id="FAC01", attendance_status="PRESENT")
        self.assertTrue(r1["success"])

        # Duplicate in same session blocked
        r_dup = attendance.record_attendance("SYN01", "Student One", "CSE", 0.93, "VERIFIED", "2026-11-10", "09:05:00", session_id=s1["session_id"], classroom_id="CR101", subject_id="SUB_ML", faculty_id="FAC01", attendance_status="PRESENT")
        self.assertFalse(r_dup["success"])
        self.assertEqual(r_dup["status"], "DUPLICATE")

        # Cannot open conflicting ACTIVE session in same CR101
        s_conflict = session_mgr.start_attendance_session("CR101", "SUB_DB", "FAC01", "CSE-DS", "4", "7", "A", started_by="fac_sharma", actor_role="faculty")
        self.assertFalse(s_conflict["success"])

        # Close session 1, then open session 2 on same date in same CR101 for different subject
        self.assertTrue(session_mgr.close_attendance_session(s1["session_id"], "fac_sharma", "faculty")["success"])
        s2 = session_mgr.start_attendance_session("CR101", "SUB_DB", "FAC01", "CSE-DS", "4", "7", "A", session_date="2026-11-10", start_time="10:00:00", started_by="fac_sharma", actor_role="faculty")
        self.assertTrue(s2["success"], s2.get("message"))
        r2 = attendance.record_attendance("SYN01", "Student One", "CSE", 0.90, "VERIFIED", "2026-11-10", "10:02:00", session_id=s2["session_id"], classroom_id="CR101", subject_id="SUB_DB", faculty_id="FAC01", attendance_status="PRESENT")
        self.assertTrue(r2["success"], r2.get("message"))

    def test_02_extended_enrollment_roll_uniqueness_and_biometric_deletion(self):
        """Verify academic fields, duplicate roll number rejection, multi-image combining, and biometric retention cleanup."""
        v1 = _basis(5)
        v2 = (0.95 * _basis(5) + np.sqrt(1 - 0.95**2) * _basis(6)).astype(np.float32)
        v_other = _basis(12)
        f1, f2, fo = _make_textured_frame(11), _make_textured_frame(22), _make_textured_frame(33)

        def _mock_detect(img):
            t = int(img[0, 0, 0]) if isinstance(img, np.ndarray) and img.ndim == 3 else -1
            if t == 11:
                return [SimpleNamespace(det_score=0.99, bbox=np.array([40, 40, 180, 180]), embedding=v1)]
            if t == 22:
                return [SimpleNamespace(det_score=0.98, bbox=np.array([40, 40, 180, 180]), embedding=v2)]
            if t == 33:
                return [SimpleNamespace(det_score=0.99, bbox=np.array([40, 40, 180, 180]), embedding=v_other)]
            return []

        with patch.object(face_engine, "detect_faces", side_effect=_mock_detect):
            res = enrollment.enroll_student(
                "ST_23_001", "Aarav Verma", "CSE", "4", f1, "yes",
                roll_number="23CSE001", branch="CSE-DS", academic_year="2023-2027",
                current_year="4", semester="7", section="A",
                email="aarav@college.edu", phone="9876543210", extra_images=[f2],
            )
            self.assertTrue(res["success"], res.get("message"))
            self.assertEqual(res["image_count"], 2)
            self.assertTrue(os.path.exists(res["photo_path"]))

            # Duplicate roll number rejected
            dup_roll = enrollment.enroll_student(
                "ST_23_002", "Another Name", "CSE", "4", fo, "yes",
                roll_number="23cse001", branch="CSE-DS", academic_year="2023-2027",
            )
            self.assertFalse(dup_roll["success"])
            self.assertTrue(dup_roll.get("duplicate_id"))

        dir_rows = enrollment.get_student_directory(branch="CSE-DS", section="A")
        self.assertEqual(len(dir_rows), 1)
        self.assertEqual(dir_rows[0]["roll_number"], "23CSE001")

        # Retention cleanup removes .npy and .jpg while keeping DB record
        bio_del = enrollment.delete_student_biometrics("ST_23_001", actor_username="admin")
        self.assertTrue(bio_del["success"])
        self.assertFalse(os.path.exists(res["embedding_path"]))
        self.assertFalse(os.path.exists(res["photo_path"]))

    def test_03_faculty_isolation_and_rbac_boundaries(self):
        """Non-admins blocked from admin setup; faculty cannot access unassigned classrooms."""
        self._seed_academic_baseline()
        self.assertFalse(academic.create_classroom("CR999", "Hack", "B", "1", "CSE", actor_role="faculty")["success"])
        self.assertFalse(camera_mgr.register_camera("CAM9", "Hack", "USB", actor_role="faculty")["success"])

        rooms_sharma = academic.get_authorized_classrooms_for_user("faculty", "fac_sharma")
        self.assertEqual([r["classroom_id"] for r in rooms_sharma], ["CR101"])

        rooms_rao = academic.get_authorized_classrooms_for_user("faculty", "fac_other")
        self.assertEqual(rooms_rao, [])

        # Faculty cannot start session in unauthorized CR202 or impersonate FAC01
        bad_ses = session_mgr.start_attendance_session(
            "CR202", "SUB_ML", "FAC01", "CSE-DS", "4", "7", "A",
            started_by="fac_other", actor_role="faculty",
        )
        self.assertFalse(bad_ses["success"])

    def test_04_camera_rtsp_secret_security_and_backoff(self):
        """Reject plaintext RTSP passwords, hide env secrets in API/logs, and test camera failures/backoff."""
        bad = camera_mgr.register_camera(
            "CAM_BAD", "Insecure Cam", "RTSP",
            stream_url="rtsp://admin:PlainPassword123@10.0.0.5:554/stream",
            actor_role="admin",
        )
        self.assertFalse(bad["success"])
        self.assertIn("plaintext credential", bad["message"].lower())

        self._seed_academic_baseline()
        cams = camera_mgr.list_cameras()
        cam202 = next(c for c in cams if c["camera_id"] == "CAM202")
        self.assertNotIn("SuperSecretRtspPass99", str(cam202))

        resolved, err = camera_mgr.resolve_camera_source(cam202)
        self.assertIsNone(err)
        self.assertIn("camop:SuperSecretRtspPass99@192.168.10.22:554", resolved)

        # Missing secret returns AUTH_CONFIG_ERROR safely without exposing secrets
        with patch.dict(os.environ, {"CAM_101_PASS": ""}):
            res_missing = camera_mgr.test_camera_connection("CAM202", max_retries=1)
            self.assertFalse(res_missing["success"])
            self.assertEqual(res_missing["health_status"], "AUTH_CONFIG_ERROR")

        # Exponential backoff succeeds on 2nd attempt
        mock_closed = MagicMock()
        mock_closed.isOpened.return_value = False
        mock_open = MagicMock()
        mock_open.isOpened.return_value = True
        mock_open.read.return_value = (True, _make_textured_frame(11, 640, 480))
        with patch("app.camera_manager.cv2.VideoCapture", side_effect=[mock_closed, mock_open]):
            res_ok = camera_mgr.test_camera_connection("CAM101", max_retries=2)
            self.assertTrue(res_ok["success"])
            self.assertEqual(res_ok["health_status"], "HEALTHY")
        mock_open.release.assert_called_once()

    def test_05_multiface_cohort_scoping_uncertain_review_and_absent_finalization(self):
        """Full classroom lifecycle: cohort-scoped multi-face -> uncertain review -> manual correction -> close to absent -> analytics."""
        self._seed_academic_baseline()

        # Enroll Cohort A (3 students: S_A1 verified, S_C1+S_C2 colliding pair, S_A2 absent) and Cohort B (S_B1 wrong section)
        v_a1 = _basis(10)
        v_a2 = _basis(15)
        v_b1 = _basis(20)
        v_unk = _basis(25)
        c = 0.6668
        s = float(np.sqrt(1.0 - c**2))
        v_col1 = _basis(30)
        v_col2 = (c * _basis(30) + s * _basis(31)).astype(np.float32)
        a_q = 0.6497
        b_q = (0.6556 - a_q * c) / s
        z_q = float(np.sqrt(1.0 - a_q**2 - b_q**2))
        v_col_q = (a_q * _basis(30) + b_q * _basis(31) + z_q * _basis(32)).astype(np.float32)

        conn = attendance.get_connection()
        for sid, name, dept, br, sec in (
            ("SA1", "Aarav One", "CSE", "CSE-DS", "A"),
            ("SA2", "Diya Absent", "CSE", "CSE-DS", "A"),
            ("SC1", "Col One", "CSE", "CSE-DS", "A"),
            ("SC2", "Col Two", "CSE", "CSE-DS", "A"),
            ("SB1", "Wrong Section", "CSE", "CSE-DS", "B"),
        ):
            conn.execute("INSERT INTO students VALUES (?, ?, ?, '4', 'yes', '2026-10-01 09:00:00')", (sid, name, dept))
            conn.execute(
                "INSERT INTO student_academic_profiles VALUES (?, ?, ?, ?, ?, '2023-2027', '4', '7', ?, ?, NULL, NULL, 'yes', 'active', '2026-10-01 09:00:00', '2026-10-01 09:00:00')",
                (sid, f"23{sid}", name, dept, br, sec, f"{sid.lower()}@college.edu"),
            )
        conn.commit()
        conn.close()

        np.save(os.path.join(self.tmp_emb, "SA1.npy"), v_a1, allow_pickle=False)
        np.save(os.path.join(self.tmp_emb, "SA2.npy"), v_a2, allow_pickle=False)
        np.save(os.path.join(self.tmp_emb, "SC1.npy"), v_col1, allow_pickle=False)
        np.save(os.path.join(self.tmp_emb, "SC2.npy"), v_col2, allow_pickle=False)
        np.save(os.path.join(self.tmp_emb, "SB1.npy"), v_b1, allow_pickle=False)

        # Conflict-checked timetable slot + session start
        slot = session_mgr.create_timetable_slot("Monday", "09:00", "09:50", "CR101", "SUB_ML", "FAC01", "CSE-DS", "4", "7", "A", "2023-2027", actor_role="admin")
        self.assertTrue(slot["success"])
        overlap = session_mgr.create_timetable_slot("Monday", "09:30", "10:20", "CR101", "SUB_DB", "FAC01", "CSE-DS", "4", "7", "A", "2023-2027", actor_role="admin")
        self.assertFalse(overlap["success"])

        ses = session_mgr.start_attendance_session("CR101", "SUB_ML", "FAC01", "CSE-DS", "4", "7", "A", slot_id=slot["slot_id"], started_by="fac_sharma", actor_role="faculty")
        self.assertTrue(ses["success"])
        ses_id = ses["session_id"]

        tracker = attendance_runner.LiveAttendanceTracker(
            consecutive_required=2,
            session_id=ses_id, classroom_id="CR101", subject_id="SUB_ML", faculty_id="FAC01",
            branch="CSE-DS", current_year="4", semester="7", section="A",
            session_start_time=ses["start_time"],
        )
        # Cohort filtering must exclude SB1 (Section B)
        self.assertNotIn("SB1", {e["student_id"] for e in tracker.enrolled_students})

        multi_faces = [
            SimpleNamespace(det_score=0.99, bbox=np.array([10, 40, 120, 160]), embedding=v_a1),
            SimpleNamespace(det_score=0.99, bbox=np.array([130, 40, 240, 160]), embedding=v_col_q),
            SimpleNamespace(det_score=0.99, bbox=np.array([250, 40, 360, 160]), embedding=v_unk),
            SimpleNamespace(det_score=0.99, bbox=np.array([370, 40, 480, 160]), embedding=v_b1),
        ]
        frame = _make_textured_frame(11, 520, 240)
        with patch.object(face_engine, "detect_faces", return_value=multi_faces):
            tracker.process_frame(frame, auto_record=True)
            _, evals2, rec2 = tracker.process_frame(frame, auto_record=True)
            _, evals3, rec3 = tracker.process_frame(frame, auto_record=True)

        self.assertEqual(len(rec2), 1)
        self.assertEqual(rec2[0]["student_id"], "SA1")
        self.assertEqual(rec3, [])
        self.assertEqual([e["status"] for e in evals2], ["VERIFIED", "UNCERTAIN", "REJECTED", "REJECTED"])

        # Pending uncertain event logged once for faculty review; session still ACTIVE so SA2 not marked absent prematurely
        pending = session_mgr.list_pending_uncertain_events(ses_id)
        self.assertEqual(len(pending), 1)
        pre_close_sum = session_mgr.get_session_summary(ses_id)
        self.assertEqual(pre_close_sum["absent_count"], 0)

        # Mandatory reason enforced for manual review & correction
        bad_rev = session_mgr.review_uncertain_event(pending[0]["event_id"], "APPROVE", "SC1", reason="ok", actor_username="fac_sharma", actor_role="faculty")
        self.assertFalse(bad_rev["success"])
        ok_rev = session_mgr.review_uncertain_event(pending[0]["event_id"], "APPROVE", "SC1", reason="Confirmed roll call", actor_username="fac_sharma", actor_role="faculty")
        self.assertTrue(ok_rev["success"])
        self.assertEqual(len(session_mgr.list_corrections(ses_id)), 1)

        # Close session -> SA2 & SC2 finalized as ABSENT
        closed = session_mgr.close_attendance_session(ses_id, closed_by="fac_sharma", actor_role="faculty")
        self.assertTrue(closed["success"])
        self.assertEqual(closed["absent_finalized"], 2)

        # Subject/Faculty/Classroom/Student analytics reflect closed session accurately
        self.assertEqual(queries.get_subject_attendance_summary()[0]["present"], 2)
        self.assertEqual(queries.get_classroom_attendance_summary()[0]["absent"], 2)
        auth.create_user_account("stu_sa1", "StudentPass#1", role="student", full_name="Aarav One", linked_student_id="SA1", actor_role="admin")
        sp = queries.get_scoped_student_portal_data("student", "SA1")
        self.assertEqual(len(sp["subject_summary"]), 1)
        self.assertEqual(sp["subject_summary"][0]["attendance_percentage"], 100.0)

    def test_06_background_camera_worker_lifecycle(self):
        """Verify ClassroomCameraWorker processes frames in background thread and releases cleanly."""
        self._seed_academic_baseline()
        frame = _make_textured_frame(11, 640, 480)
        mock_cap = MagicMock()
        mock_cap.isOpened.return_value = True
        mock_cap.read.return_value = (True, frame)

        with patch("app.camera_manager.cv2.VideoCapture", return_value=mock_cap), \
             patch.object(face_engine, "detect_faces", return_value=[]):
            w = ClassroomCameraWorker(
                camera_config={"camera_id": "CAM101", "camera_name": "Test USB", "source_type": "USB", "device_index": 0, "sample_interval_sec": 0.05},
                consecutive_required=2,
                auto_record=False,
                quality_filter=False,
            )
            w.start()
            time.sleep(0.25)
            snap = w.get_snapshot()
            w.stop()

        self.assertGreaterEqual(snap["frames_processed"], 1)
        self.assertIsNotNone(snap["frame_rgb"])
        mock_cap.release.assert_called_once()

    def test_07_upgraded_admin_and_faculty_ui_apptest(self):
        """Verify Admin Academic/Classroom/Timetable tabs and Faculty Session console render cleanly."""
        self._seed_academic_baseline()
        with patch.dict(os.environ, {"ATTENDANCE_DB_PATH": self.tmp_db}):
            at_admin = AppTest.from_file(os.path.join(PROJECT_ROOT, "app", "dashboard.py"), default_timeout=45)
            at_admin.session_state["authenticated"] = True
            at_admin.session_state["role"] = "admin"
            at_admin.session_state["full_name"] = "KPRIT Administrator"
            at_admin.session_state["username"] = "admin"
            at_admin.run()
            self.assertFalse(at_admin.exception)

            at_admin.sidebar.radio[0].set_value("👥 Student Management")
            at_admin.run()
            self.assertFalse(at_admin.exception)
            tabs = [t.label for t in at_admin.tabs]
            self.assertIn("🏛️ Academic & Faculty Setup", tabs)
            self.assertIn("🏫 Classrooms & Cameras", tabs)
            self.assertIn("🗓️ Timetable", tabs)

            at_fac = AppTest.from_file(os.path.join(PROJECT_ROOT, "app", "dashboard.py"), default_timeout=45)
            at_fac.session_state["authenticated"] = True
            at_fac.session_state["role"] = "faculty"
            at_fac.session_state["full_name"] = "Dr. Sharma"
            at_fac.session_state["username"] = "fac_sharma"
            at_fac.run()
            self.assertFalse(at_fac.exception)
            fac_md = "\n".join(m.value for m in at_fac.markdown)
            self.assertIn("Faculty Academic Command Center", fac_md)


if __name__ == "__main__":
    suite = unittest.TestLoader().loadTestsFromTestCase(TestMultiClassroomSystem)
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
