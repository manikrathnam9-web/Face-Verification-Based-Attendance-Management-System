import os
import shutil
import sys
import tempfile
import unittest
import sqlite3
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch
import cv2
import numpy as np

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import app.attendance as attendance
import app.attendance_runner as attendance_runner
from app.face_engine import face_engine
from database.punctuality import classify_punctuality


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


class TestLiveAttendanceSystem(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp_dir = tempfile.mkdtemp(prefix="live_att_test_")
        cls.tmp_db = os.path.join(cls.tmp_dir, "attendance.db")
        cls.tmp_emb = os.path.join(cls.tmp_dir, "embeddings")
        os.makedirs(cls.tmp_emb, exist_ok=True)

        cls.emb_s1 = _unit_vec(10)
        cls.emb_s2 = _unit_vec(20)
        cls.emb_unk = _unit_vec(30)

        np.save(os.path.join(cls.tmp_emb, "STU001.npy"), cls.emb_s1, allow_pickle=False)
        np.save(os.path.join(cls.tmp_emb, "STU002.npy"), cls.emb_s2, allow_pickle=False)

        cls.img_s1 = _make_textured_frame(11)
        cls.img_s2 = _make_textured_frame(22)
        cls.img_unk = _make_textured_frame(33)

        def _mock_detect(frame):
            if frame is None or not isinstance(frame, np.ndarray) or frame.ndim != 3:
                return []
            if frame.shape[1] >= 400:
                return [
                    SimpleNamespace(det_score=0.99, bbox=np.array([40, 40, 180, 180]), embedding=cls.emb_s2),
                    SimpleNamespace(det_score=0.99, bbox=np.array([260, 40, 400, 180]), embedding=cls.emb_unk),
                ]
            tag = int(frame[0, 0, 0])
            mapping = {
                11: [SimpleNamespace(det_score=0.99, bbox=np.array([40, 40, 180, 180]), embedding=cls.emb_s1)],
                22: [SimpleNamespace(det_score=0.99, bbox=np.array([40, 40, 180, 180]), embedding=cls.emb_s2)],
                33: [SimpleNamespace(det_score=0.99, bbox=np.array([40, 40, 180, 180]), embedding=cls.emb_unk)],
            }
            return list(mapping.get(tag, []))

        cls.patchers = [
            patch.object(attendance, "DATABASE_PATH", cls.tmp_db),
            patch.object(attendance, "DATABASE_DIR", cls.tmp_dir),
            patch.object(attendance_runner, "DATABASE_PATH", cls.tmp_db),
            patch.object(attendance_runner, "EMBEDDINGS_DIR", cls.tmp_emb),
            patch.object(face_engine, "detect_faces", side_effect=_mock_detect),
        ]
        for p in cls.patchers:
            p.start()

        attendance.create_database()
        conn = sqlite3.connect(cls.tmp_db)
        conn.execute("INSERT INTO students VALUES ('STU001', 'Student Alpha', 'CSE-DS', '4', 'yes', '2026-10-01 09:00:00')")
        conn.execute("INSERT INTO students VALUES ('STU002', 'Student Beta', 'CSE-DS', '4', 'yes', '2026-10-01 09:00:00')")
        conn.commit()
        conn.close()
        cls.students = attendance_runner.load_enrolled_students()

    @classmethod
    def tearDownClass(cls):
        for p in reversed(cls.patchers):
            p.stop()
        shutil.rmtree(cls.tmp_dir, ignore_errors=True)

    def setUp(self):
        today_str = datetime.now().strftime("%Y-%m-%d")
        conn = attendance.get_connection()
        conn.execute("DELETE FROM attendance WHERE attendance_date = ?", (today_str,))
        conn.commit()
        conn.close()

    def test_01_student_one_identification_and_attendance(self):
        """TEST 1: STU001 appears in front of the camera -> Correct identification and attendance recording."""
        tracker = attendance_runner.LiveAttendanceTracker(consecutive_required=3)

        recs = []
        for _ in range(3):
            _, face_evals, newly_rec = tracker.process_frame(
                frame=self.img_s1,
                threshold=0.58,
                min_margin=0.05,
                auto_record=True
            )
            recs.extend(newly_rec)

        self.assertGreater(len(face_evals), 0)
        self.assertEqual(face_evals[0]["student_id"], "STU001")
        self.assertEqual(face_evals[0]["status"], "VERIFIED")
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["student_id"], "STU001")

    def test_02_student_two_identification_and_attendance(self):
        """TEST 2: STU002 appears in front of the camera -> Correct identification and attendance recording."""
        tracker = attendance_runner.LiveAttendanceTracker(consecutive_required=3)

        recs = []
        for _ in range(3):
            _, face_evals, newly_rec = tracker.process_frame(
                frame=self.img_s2,
                threshold=0.58,
                min_margin=0.05,
                auto_record=True
            )
            recs.extend(newly_rec)

        self.assertGreater(len(face_evals), 0)
        self.assertEqual(face_evals[0]["student_id"], "STU002")
        self.assertEqual(face_evals[0]["name"], "Student Beta")
        self.assertEqual(face_evals[0]["status"], "VERIFIED")
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["student_id"], "STU002")

    def test_03_unknown_person_rejected(self):
        """TEST 3: An unknown person appears -> UNKNOWN/REJECTED. No attendance recorded."""
        tracker = attendance_runner.LiveAttendanceTracker(consecutive_required=2)

        recs = []
        for _ in range(4):
            _, face_evals, newly_rec = tracker.process_frame(
                frame=self.img_unk,
                threshold=0.58,
                min_margin=0.05,
                auto_record=True
            )
            recs.extend(newly_rec)

        self.assertGreater(len(face_evals), 0)
        self.assertFalse(face_evals[0]["verified"])
        self.assertEqual(face_evals[0]["status"], "REJECTED")
        self.assertEqual(len(recs), 0)

    def test_04_multiple_faces_detected(self):
        """TEST 4: Two people appear together -> Both faces detected and independently evaluated."""
        combined_frame = np.hstack((self.img_s2, self.img_unk))

        tracker = attendance_runner.LiveAttendanceTracker(consecutive_required=1)
        _, face_evals, _ = tracker.process_frame(
            frame=combined_frame,
            threshold=0.58,
            min_margin=0.05,
            auto_record=False
        )

        self.assertGreaterEqual(len(face_evals), 2)
        statuses = [f["status"] for f in face_evals]
        self.assertIn("VERIFIED", statuses)
        self.assertIn("REJECTED", statuses)

    def test_05_duplicate_attendance_prevention(self):
        """TEST 5: The same student remains in front of the camera -> Only one attendance entry per student per day."""
        tracker = attendance_runner.LiveAttendanceTracker(consecutive_required=2)

        total_records = []
        for _ in range(10):
            _, _, newly_rec = tracker.process_frame(
                frame=self.img_s2,
                threshold=0.58,
                min_margin=0.05,
                auto_record=True
            )
            total_records.extend(newly_rec)

        self.assertEqual(len(total_records), 1)

        today_str = datetime.now().strftime("%Y-%m-%d")
        conn = attendance.get_connection()
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM attendance WHERE student_id = 'STU002' AND attendance_date = ?", (today_str,))
        count = cur.fetchone()[0]
        conn.close()

        self.assertEqual(count, 1)

    def test_06_camera_release(self):
        """TEST 6: Camera is stopped -> Camera resources are released properly."""
        cap = cv2.VideoCapture(0)
        self.assertTrue(cap.isOpened(), "Camera should open successfully.")
        ret, frame = cap.read()
        self.assertTrue(ret, "Camera frame read should succeed.")
        self.assertIsNotNone(frame)

        cap.release()
        ret2, _ = cap.read()
        self.assertFalse(ret2, "Reading from released camera should fail.")

    def test_07_punctuality_classification(self):
        """TEST 7: Punctuality rules -> Correct punctuality classification based on actual attendance entry time."""
        test_cases = [
            ("08:45:00", "ON TIME"),
            ("09:00:00", "ON TIME"),
            ("09:15:30", "ON TIME"),
            ("09:30:00", "ON TIME"),
            ("09:30:01", "LATE"),
            ("09:35:00", "LATE"),
            ("09:39:59", "LATE"),
            ("09:40:00", "VERY LATE"),
            ("09:45:00", "VERY LATE"),
            ("14:30:00", "VERY LATE"),
        ]

        for time_str, expected in test_cases:
            result = classify_punctuality(time_str)
            self.assertEqual(result, expected, f"Time {time_str} expected {expected}, got {result}")


if __name__ == "__main__":
    suite = unittest.TestLoader().loadTestsFromTestCase(TestLiveAttendanceSystem)
    runner = unittest.TextTestRunner(verbosity=2)
    runner.run(suite)
