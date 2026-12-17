import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
import cv2
import numpy as np

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import app.attendance as attendance
import app.attendance_runner as attendance_runner
import app.verification as verification
from app.face_engine import face_engine


class TestVerificationHardening(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="verify_test_")
        self.tmp_db = os.path.join(self.tmp_dir, "attendance.db")
        self.tmp_emb = os.path.join(self.tmp_dir, "embeddings")
        os.makedirs(self.tmp_emb, exist_ok=True)

        # Deterministic synthetic 512-D embeddings & textured frames (no personal photos/embeddings required)
        def _basis(idx: int) -> np.ndarray:
            v = np.zeros((512,), dtype=np.float32)
            v[idx] = 1.0
            return v

        self.emb_syn1 = _basis(10)
        # Synthesize a colliding pair at cos = 0.6668 with query scoring 0.6497 vs 0.6556 (margin = 0.0059 < 0.05)
        c = 0.6668
        s = float(np.sqrt(1.0 - c**2))
        self.emb_col1 = _basis(30)
        self.emb_col2 = (c * _basis(30) + s * _basis(31)).astype(np.float32)
        a_q = 0.6497
        b_q = (0.6556 - a_q * c) / s
        z_q = float(np.sqrt(1.0 - a_q**2 - b_q**2))
        self.emb_col_query = (a_q * _basis(30) + b_q * _basis(31) + z_q * _basis(32)).astype(np.float32)
        self.emb_syn2 = _basis(40)
        self.emb_imp = _basis(50)

        np.save(os.path.join(self.tmp_emb, "SYN001.npy"), self.emb_col1, allow_pickle=False)
        np.save(os.path.join(self.tmp_emb, "SYN002.npy"), self.emb_col2, allow_pickle=False)
        np.save(os.path.join(self.tmp_emb, "SYN003.npy"), self.emb_syn2, allow_pickle=False)

        conn = sqlite3.connect(self.tmp_db)
        conn.execute("""
            CREATE TABLE students (
                student_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                department TEXT NOT NULL,
                year TEXT NOT NULL,
                consent_status TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE attendance (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id TEXT NOT NULL,
                name TEXT NOT NULL,
                department TEXT NOT NULL,
                attendance_date TEXT NOT NULL,
                entry_time TEXT NOT NULL,
                similarity_score REAL NOT NULL,
                verification_status TEXT NOT NULL
            )
        """)
        conn.execute("INSERT INTO students VALUES ('SYN001', 'Synthetic One', 'CSE-DS', '4', 'yes', '2026-08-16 04:06:26')")
        conn.execute("INSERT INTO students VALUES ('SYN002', 'Synthetic Two', 'CSE-DS', '4', 'yes', '2026-08-16 19:04:58')")
        conn.execute("INSERT INTO students VALUES ('SYN003', 'Synthetic Three', 'CSE-DS', '4', 'yes', '2026-08-16 19:05:00')")
        conn.execute("INSERT INTO students VALUES ('NO_CONSENT', 'No Consent', 'CSE', '3', 'no', '2026-08-16 19:05:00')")
        conn.execute("INSERT INTO students VALUES ('MISSING_EMB', 'Missing Emb', 'CSE', '3', 'yes', '2026-08-16 19:05:00')")
        conn.execute("INSERT INTO students VALUES ('CORRUPT_EMB', 'Corrupt Emb', 'CSE', '3', 'yes', '2026-08-16 19:05:00')")
        conn.commit()
        conn.close()

        with open(os.path.join(self.tmp_emb, "CORRUPT_EMB.npy"), "wb") as f:
            f.write(b"not-a-valid-npy")

        def _make_img(tag: int, fname: str) -> str:
            img = np.full((240, 240, 3), 120, dtype=np.uint8)
            for y in range(40, 180, 10):
                for x in range(40, 180, 10):
                    if ((x + y) // 10) % 2 == 0:
                        img[y:y + 10, x:x + 10] = 200
            img[0, 0] = [tag, 0, 0]
            p = os.path.join(self.tmp_dir, fname)
            cv2.imwrite(p, img)
            return p

        self.img_same = _make_img(11, "syn_col1.png")
        self.img_col_v2 = _make_img(22, "syn_col_v2.png")
        self.img_syn2 = _make_img(33, "syn_2.png")
        self.img_imp = _make_img(44, "syn_imp.png")

        self._detect_map = {
            11: [SimpleNamespace(det_score=0.99, bbox=np.array([40, 40, 180, 180]), embedding=self.emb_col1)],
            22: [SimpleNamespace(det_score=0.99, bbox=np.array([40, 40, 180, 180]), embedding=self.emb_col_query)],
            33: [SimpleNamespace(det_score=0.99, bbox=np.array([40, 40, 180, 180]), embedding=self.emb_syn2)],
            44: [SimpleNamespace(det_score=0.99, bbox=np.array([40, 40, 180, 180]), embedding=self.emb_imp)],
        }

        def _mock_detect(frame):
            if frame is None or not isinstance(frame, np.ndarray) or frame.ndim != 3:
                return []
            if frame.shape[1] >= 400:
                return [
                    SimpleNamespace(det_score=0.99, bbox=np.array([40, 40, 180, 180]), embedding=self.emb_syn2),
                    SimpleNamespace(det_score=0.99, bbox=np.array([260, 40, 400, 180]), embedding=self.emb_imp),
                ]
            return list(self._detect_map.get(int(frame[0, 0, 0]), []))

        self.patchers = [
            patch.object(verification, "DATABASE_PATH", self.tmp_db),
            patch.object(verification, "EMBEDDINGS_DIR", self.tmp_emb),
            patch.object(attendance, "DATABASE_PATH", self.tmp_db),
            patch.object(attendance, "DATABASE_DIR", self.tmp_dir),
            patch.object(attendance_runner, "DATABASE_PATH", self.tmp_db),
            patch.object(attendance_runner, "EMBEDDINGS_DIR", self.tmp_emb),
            patch.object(face_engine, "detect_faces", side_effect=_mock_detect),
        ]
        for p in self.patchers:
            p.start()

    def tearDown(self):
        for p in reversed(self.patchers):
            p.stop()
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_01_1_to_1_valid_and_impostor_and_unknown_id(self):
        """Verify 1:1 genuine match, impostor rejection, and unknown/empty ID rejection."""
        res_ok = verification.verify_student("SYN001", self.img_same, record_on_verify=False)
        self.assertTrue(res_ok["verified"])
        self.assertEqual(res_ok["status"], "VERIFIED")
        self.assertGreaterEqual(res_ok["similarity_score"], 0.58)

        res_imp = verification.verify_student("SYN001", self.img_imp, record_on_verify=False)
        self.assertFalse(res_imp["verified"])
        self.assertEqual(res_imp["status"], "REJECTED")
        self.assertLess(res_imp["similarity_score"], 0.58)

        for bad_id in ("UNKNOWN_999", "", "   ", None):
            res_bad = verification.verify_student(bad_id, self.img_same, record_on_verify=False)
            self.assertFalse(res_bad["verified"])
            self.assertEqual(res_bad["status"], "REJECTED")

    def test_02_1_to_1_consent_corrupt_multiface_quality_and_errors(self):
        """Verify 1:1 rejects missing consent, missing/corrupt embedding, multi-face, poor quality, and model errors."""
        self.assertFalse(verification.verify_student("NO_CONSENT", self.img_same, record_on_verify=False)["verified"])
        self.assertFalse(verification.verify_student("MISSING_EMB", self.img_same, record_on_verify=False)["verified"])

        res_corrupt = verification.verify_student("CORRUPT_EMB", self.img_same, record_on_verify=False)
        self.assertFalse(res_corrupt["verified"])
        self.assertEqual(res_corrupt["status"], "REJECTED")

        # Multi-face rejection in 1:1
        i1 = cv2.imread(self.img_syn2)
        i2 = cv2.imread(self.img_imp)
        multi = np.hstack((i1, i2))
        res_multi = verification.verify_student("SYN003", multi, record_on_verify=False)
        self.assertFalse(res_multi["verified"])
        self.assertIn("Multiple faces", res_multi["message"])

        # Quality failure rejection
        with patch.object(face_engine, "check_quality", return_value=(False, "Face image is blurry")):
            res_q = verification.verify_student("SYN001", self.img_same, record_on_verify=False)
            self.assertFalse(res_q["verified"])
            self.assertIn("Quality check failed", res_q["message"])

        # Blank frame (no face), missing file, model failure
        blank = np.zeros((240, 240, 3), dtype=np.uint8)
        self.assertFalse(verification.verify_student("SYN001", blank, record_on_verify=False)["verified"])
        self.assertFalse(verification.verify_student("SYN001", "does_not_exist.jpg", record_on_verify=False)["verified"])

        with patch.object(face_engine, "detect_faces", side_effect=RuntimeError("Model init failed")):
            res_err = verification.verify_student("SYN001", self.img_same, record_on_verify=False)
            self.assertFalse(res_err["verified"])
            self.assertEqual(res_err["status"], "REJECTED")

    def test_03_colliding_templates_uncertain_handling(self):
        """Verify close-template ambiguity (margin < 0.05) reports UNCERTAIN and never forces an identity."""
        results = attendance_runner.process_attendance_from_image(
            self.img_col_v2,
            record=True,
            threshold=0.58,
            min_margin=0.05,
        )
        self.assertEqual(len(results), 1)
        r = results[0]
        self.assertFalse(r["verified"])
        self.assertTrue(r["is_ambiguous"])
        self.assertEqual(r["status"], "UNCERTAIN")
        self.assertIsNone(r["student"])
        self.assertIsNone(r["attendance_record"])

        conn = sqlite3.connect(self.tmp_db)
        cnt = conn.execute("SELECT COUNT(*) FROM attendance").fetchone()[0]
        conn.close()
        self.assertEqual(cnt, 0)

    def test_04_consecutive_frame_stabilization_and_reset(self):
        """Verify consecutive-frame stabilization requires N consistent frames and resets on drop/unknown."""
        img_s3 = cv2.imread(self.img_syn2)
        img_unk = cv2.imread(self.img_imp)
        tracker = attendance_runner.LiveAttendanceTracker(consecutive_required=3)

        # Frame 1 & 2: stabilizing
        _, ev1, rec1 = tracker.process_frame(img_s3, auto_record=True)
        _, ev2, rec2 = tracker.process_frame(img_s3, auto_record=True)
        self.assertEqual(ev1[0]["status"], "STABILIZING")
        self.assertEqual(ev2[0]["consecutive_count"], 2)
        self.assertEqual(rec1, [])
        self.assertEqual(rec2, [])

        # Frame 3: unknown person -> must reset SYN003 count to 0
        _, ev3, rec3 = tracker.process_frame(img_unk, auto_record=True)
        self.assertEqual(ev3[0]["status"], "REJECTED")
        self.assertEqual(tracker.consecutive_counts.get("SYN003", 0), 0)
        self.assertEqual(rec3, [])

        # Now 3 consecutive valid frames -> logs exactly once on frame 3
        all_recs = []
        for idx in range(3):
            _, ev, recs = tracker.process_frame(img_s3, auto_record=True)
            all_recs.extend(recs)
            if idx < 2:
                self.assertEqual(ev[0]["status"], "STABILIZING")
            else:
                self.assertEqual(ev[0]["status"], "VERIFIED")
        self.assertEqual(len(all_recs), 1)
        self.assertEqual(all_recs[0]["student_id"], "SYN003")

        # Subsequent frame shows ALREADY_LOGGED and no duplicate
        _, ev_after, rec_after = tracker.process_frame(img_s3, auto_record=True)
        self.assertEqual(ev_after[0]["status"], "ALREADY_LOGGED")
        self.assertEqual(rec_after, [])

    def test_05_multiface_no_identity_switching_and_single_frame_dedup(self):
        """Verify multi-face frames evaluate independently and duplicate same-ID faces cannot double-count."""
        emb_s3 = np.load(os.path.join(self.tmp_emb, "SYN003.npy"))
        fake_face_1 = SimpleNamespace(embedding=emb_s3, bbox=np.array([10, 10, 100, 100]))
        fake_face_2 = SimpleNamespace(embedding=emb_s3, bbox=np.array([150, 10, 240, 100]))
        dummy_frame = np.zeros((240, 320, 3), dtype=np.uint8)

        tracker = attendance_runner.LiveAttendanceTracker(consecutive_required=2)
        with patch.object(face_engine, "detect_faces", return_value=[fake_face_1, fake_face_2]):
            _, evals, recs = tracker.process_frame(dummy_frame, auto_record=True)

        self.assertEqual(len(evals), 2)
        self.assertEqual(tracker.consecutive_counts.get("SYN003"), 1)
        self.assertEqual(recs, [])

    def test_06_invalid_frames_corrupt_roster_and_camera_errors(self):
        """Verify invalid frames, corrupted roster files, and camera failures do not crash."""
        # load_enrolled_students skips CORRUPT_EMB and MISSING_EMB cleanly
        enrolled = attendance_runner.load_enrolled_students()
        ids = {s["student_id"] for s in enrolled}
        self.assertEqual(ids, {"SYN001", "SYN002", "SYN003"})

        tracker = attendance_runner.LiveAttendanceTracker(consecutive_required=2)
        tracker.consecutive_counts["SYN003"] = 1
        for bad_frame in (None, np.array([], dtype=np.uint8), np.zeros((100, 100), dtype=np.uint8)):
            _, evals, recs = tracker.process_frame(bad_frame)
            self.assertEqual(evals, [])
            self.assertEqual(recs, [])
            self.assertEqual(tracker.consecutive_counts, {})

        # process_attendance_from_image error handling
        self.assertEqual(attendance_runner.process_attendance_from_image("missing_file_xyz.jpg"), [])
        with patch.object(face_engine, "detect_faces", side_effect=RuntimeError("Model error")):
            self.assertEqual(attendance_runner.process_attendance_from_image(self.img_syn2), [])

        # Camera open error & frame read failure release
        mock_cap_closed = MagicMock()
        mock_cap_closed.isOpened.return_value = False
        with patch("app.attendance_runner.cv2.VideoCapture", return_value=mock_cap_closed):
            attendance_runner.run_live_webcam_attendance(camera_index=0)

        mock_cap_drop = MagicMock()
        mock_cap_drop.isOpened.return_value = True
        mock_cap_drop.read.return_value = (False, None)
        with patch("app.attendance_runner.cv2.VideoCapture", return_value=mock_cap_drop), \
             patch("app.attendance_runner.cv2.destroyAllWindows"):
            attendance_runner.run_live_webcam_attendance(camera_index=0)
        mock_cap_drop.release.assert_called_once()

    def test_07_no_biometric_embeddings_exposed(self):
        """Verify verification outputs never expose raw 512-D embeddings."""
        res_1_1 = verification.verify_student("SYN001", self.img_same, record_on_verify=False)
        self.assertNotIn("embedding", res_1_1)

        res_1_n = attendance_runner.process_attendance_from_image(self.img_syn2, record=False)
        self.assertEqual(len(res_1_n), 1)
        self.assertNotIn("embedding", res_1_n[0])
        if res_1_n[0].get("student"):
            self.assertNotIn("embedding", res_1_n[0]["student"])

        tracker = attendance_runner.LiveAttendanceTracker(consecutive_required=2)
        _, evals, _ = tracker.process_frame(cv2.imread(self.img_syn2), auto_record=False)
        self.assertNotIn("embedding", evals[0])


if __name__ == "__main__":
    suite = unittest.TestLoader().loadTestsFromTestCase(TestVerificationHardening)
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
