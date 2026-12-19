import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import cv2
import numpy as np

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import app.enrollment as enrollment
from app.face_engine import face_engine


class TestEnrollmentHardening(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="enroll_test_")
        self.tmp_db = os.path.join(self.tmp_dir, "attendance.db")
        self.tmp_profiles = os.path.join(self.tmp_dir, "enrollment")
        self.tmp_embeddings = os.path.join(self.tmp_dir, "embeddings")
        os.makedirs(self.tmp_profiles, exist_ok=True)
        os.makedirs(self.tmp_embeddings, exist_ok=True)

        # Deterministic synthetic 512-D unit embeddings (no personal biometric files required)
        def _basis(idx: int) -> np.ndarray:
            v = np.zeros((512,), dtype=np.float32)
            v[idx] = 1.0
            return v

        self.emb_a = _basis(10)
        v_a2 = 0.92 * _basis(10) + np.sqrt(1.0 - 0.92**2) * _basis(11)
        self.emb_a2 = v_a2.astype(np.float32)
        self.emb_b = _basis(20)

        # Colliding pair at cos = 0.6668 with query scoring 0.6497 vs 0.6556 (margin = 0.0059 < 0.05)
        c = 0.6668
        s = float(np.sqrt(1.0 - c**2))
        self.emb_col1 = _basis(30)
        self.emb_col2 = (c * _basis(30) + s * _basis(31)).astype(np.float32)
        a_q = 0.6497
        b_q = (0.6556 - a_q * c) / s
        z_q = float(np.sqrt(1.0 - a_q**2 - b_q**2))
        self.emb_col_query = (a_q * _basis(30) + b_q * _basis(31) + z_q * _basis(32)).astype(np.float32)

        def _make_img(tag: int, fname: str) -> str:
            img = np.full((240, 240, 3), 120, dtype=np.uint8)
            for y in range(40, 180, 10):
                for x in range(40, 180, 10):
                    if ((x + y) // 10) % 2 == 0:
                        img[y:y + 10, x:x + 10] = 200
            img[0, 0] = [tag, 0, 0]
            path = os.path.join(self.tmp_dir, fname)
            cv2.imwrite(path, img)
            return path

        self.img_person_a = _make_img(11, "syn_a1.png")
        self.img_person_a2 = _make_img(22, "syn_a2.png")
        self.img_person_a3 = _make_img(33, "syn_col.png")
        self.img_person_b = _make_img(44, "syn_b.png")

        self._detect_map = {
            11: [SimpleNamespace(det_score=0.99, bbox=np.array([40, 40, 180, 180]), embedding=self.emb_a)],
            22: [SimpleNamespace(det_score=0.99, bbox=np.array([40, 40, 180, 180]), embedding=self.emb_a2)],
            33: [SimpleNamespace(det_score=0.99, bbox=np.array([40, 40, 180, 180]), embedding=self.emb_col_query)],
            44: [SimpleNamespace(det_score=0.99, bbox=np.array([40, 40, 180, 180]), embedding=self.emb_b)],
        }

        def _mock_detect(frame):
            if frame is None or not isinstance(frame, np.ndarray) or frame.ndim != 3:
                return []
            if frame.shape[1] >= 400:
                return [
                    SimpleNamespace(det_score=0.99, bbox=np.array([40, 40, 180, 180]), embedding=self.emb_a),
                    SimpleNamespace(det_score=0.99, bbox=np.array([260, 40, 400, 180]), embedding=self.emb_b),
                ]
            tag = int(frame[0, 0, 0])
            return list(self._detect_map.get(tag, []))

        self.patchers = [
            patch.object(enrollment, "DATABASE_PATH", self.tmp_db),
            patch.object(enrollment, "DATABASE_DIR", self.tmp_dir),
            patch.object(enrollment, "PROFILE_DIR", self.tmp_profiles),
            patch.object(enrollment, "EMBEDDING_DIR", self.tmp_embeddings),
            patch.object(face_engine, "detect_faces", side_effect=_mock_detect),
        ]
        for p in self.patchers:
            p.start()

    def tearDown(self):
        for p in reversed(self.patchers):
            p.stop()
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_01_successful_enrollment(self):
        """Enroll a valid student and verify SQLite row, JSON profile, and 512-D .npy embedding."""
        res = enrollment.enroll_student(
            student_id="ST101",
            name="Aarav Sharma",
            department="CSE-DS",
            year="4",
            image_or_path=self.img_person_b,
            consent="yes",
        )
        self.assertTrue(res["success"], res.get("message"))
        self.assertEqual(res["embedding_shape"], (512,))
        self.assertTrue(os.path.exists(res["profile_path"]))
        self.assertTrue(os.path.exists(res["embedding_path"]))

        with open(res["profile_path"], "r", encoding="utf-8") as f:
            prof = json.load(f)
        self.assertEqual(prof["student_id"], "ST101")
        self.assertEqual(prof["consent_status"], "yes")

        emb = np.load(res["embedding_path"], allow_pickle=False)
        valid, _, _ = face_engine.validate_embedding(emb)
        self.assertTrue(valid)

        conn = sqlite3.connect(self.tmp_db)
        row = conn.execute("SELECT student_id, name, department, year, consent_status FROM students WHERE student_id='ST101'").fetchone()
        conn.close()
        self.assertEqual(row, ("ST101", "Aarav Sharma", "CSE-DS", "4", "yes"))

    def test_02_metadata_and_consent_validation(self):
        """Reject empty/invalid metadata, path-traversal IDs, and missing consent without creating files."""
        bad_calls = [
            ("", "Name", "CSE-DS", "4", self.img_person_b, "yes"),
            ("../evil", "Name", "CSE-DS", "4", self.img_person_b, "yes"),
            ("A", "Name", "CSE-DS", "4", self.img_person_b, "yes"),
            ("ST102", " ", "CSE-DS", "4", self.img_person_b, "yes"),
            ("ST102", "Valid Name", "", "4", self.img_person_b, "yes"),
            ("ST102", "Valid Name", "CSE-DS", "", self.img_person_b, "yes"),
            ("ST102", "Valid Name", "CSE-DS", "4", self.img_person_b, "no"),
            (None, "Valid Name", "CSE-DS", "4", self.img_person_b, "yes"),
        ]
        for args in bad_calls:
            res = enrollment.enroll_student(*args)
            self.assertFalse(res["success"], f"Expected failure for args={args}")

        self.assertEqual(os.listdir(self.tmp_profiles), [])
        self.assertEqual(os.listdir(self.tmp_embeddings), [])

    def test_03_duplicate_student_id_rejection(self):
        """Prevent duplicate student IDs (exact and case-insensitive) and preserve original record."""
        res1 = enrollment.enroll_student("ST101", "Original Name", "CSE-DS", "4", self.img_person_b, "yes")
        self.assertTrue(res1["success"])
        orig_emb = np.load(res1["embedding_path"])

        for dup_id in ("ST101", "st101"):
            res_dup = enrollment.enroll_student(dup_id, "Overwrite Attempt", "CSE", "3", self.img_person_a, "yes")
            self.assertFalse(res_dup["success"])
            self.assertTrue(res_dup.get("duplicate_id"))

        conn = sqlite3.connect(self.tmp_db)
        rows = conn.execute("SELECT student_id, name FROM students").fetchall()
        conn.close()
        self.assertEqual(rows, [("ST101", "Original Name")])
        self.assertTrue(np.array_equal(orig_emb, np.load(res1["embedding_path"])))

    def test_04_duplicate_face_and_collision_policy(self):
        """Reject duplicate faces under a new ID and flag close-template collisions for manual review."""
        res1 = enrollment.enroll_student("ST101", "Person One", "CSE-DS", "4", self.img_person_a, "yes")
        self.assertTrue(res1["success"], res1.get("message"))

        # Same person under a different ID must be rejected
        res2 = enrollment.enroll_student("ST102", "Duplicate Person", "CSE-DS", "4", self.img_person_a2, "yes")
        self.assertFalse(res2["success"])
        self.assertTrue(res2.get("duplicate_face"))
        self.assertTrue(res2.get("manual_review_required"))
        self.assertFalse(os.path.exists(os.path.join(self.tmp_embeddings, "ST102.npy")))

        # Simulate colliding templates (0.6668 similarity) in isolated DB/dir
        conn = sqlite3.connect(self.tmp_db)
        conn.execute(
            "INSERT OR IGNORE INTO students VALUES (?, ?, ?, ?, ?, ?)",
            ("COL001", "Collision Subject A", "CSE-DS", "4", "yes", "2026-08-16 04:06:26"),
        )
        conn.execute(
            "INSERT OR IGNORE INTO students VALUES (?, ?, ?, ?, ?, ?)",
            ("COL002", "Collision Subject B", "CSE-DS", "4", "yes", "2026-08-16 19:04:58"),
        )
        conn.commit()
        conn.close()
        np.save(os.path.join(self.tmp_embeddings, "COL001.npy"), self.emb_col1, allow_pickle=False)
        np.save(os.path.join(self.tmp_embeddings, "COL002.npy"), self.emb_col2, allow_pickle=False)

        res3 = enrollment.enroll_student("COL003", "Third Alias", "CSE-DS", "4", self.img_person_a3, "yes")
        self.assertFalse(res3["success"])
        self.assertTrue(res3.get("duplicate_face"))
        self.assertTrue(res3.get("manual_review_required"))
        self.assertFalse(os.path.exists(os.path.join(self.tmp_embeddings, "COL003.npy")))

    def test_05_invalid_image_no_face_multiface_and_quality(self):
        """Reject missing/corrupt images, blank frames, multi-face frames, and low-quality portraits."""
        self.assertFalse(enrollment.enroll_student("ST105", "Test", "CSE", "4", "missing_file.jpg", "yes")["success"])

        blank = np.zeros((240, 240, 3), dtype=np.uint8)
        res_blank = enrollment.enroll_student("ST105", "Test", "CSE", "4", blank, "yes")
        self.assertFalse(res_blank["success"])
        self.assertIn("No face", res_blank["message"])

        # Composite 2-face image
        i1 = cv2.imread(self.img_person_a)
        i2 = cv2.imread(self.img_person_b)
        h = 480
        c1 = cv2.resize(i1, (int(i1.shape[1] * h / i1.shape[0]), h))
        c2 = cv2.resize(i2, (int(i2.shape[1] * h / i2.shape[0]), h))
        multi = np.hstack((c1, c2))
        res_multi = enrollment.enroll_student("ST105", "Test", "CSE", "4", multi, "yes")
        self.assertFalse(res_multi["success"])
        self.assertIn("Multiple faces", res_multi["message"])

        # Quality warning rejection
        with patch.object(face_engine, "check_quality", return_value=(False, "Face image is blurry")):
            res_qual = enrollment.enroll_student("ST105", "Test", "CSE", "4", self.img_person_b, "yes")
            self.assertFalse(res_qual["success"])
            self.assertIn("Quality warning", res_qual["message"])

    def test_06_invalid_embedding_rejected(self):
        """Reject non-512D, NaN, or zero-norm embeddings without touching DB or disk."""
        for bad_emb in (
            np.zeros((512,), dtype=np.float32),
            np.array([np.nan] * 512, dtype=np.float32),
            np.ones((128,), dtype=np.float32),
        ):
            fake_face = SimpleNamespace(det_score=0.99, bbox=np.array([20, 20, 150, 150]), embedding=bad_emb)
            with patch.object(face_engine, "detect_faces", return_value=[fake_face]), \
                 patch.object(face_engine, "check_quality", return_value=(True, "Quality check passed")):
                res = enrollment.enroll_student("ST106", "Bad Emb", "CSE-DS", "4", self.img_person_b, "yes")
                self.assertFalse(res["success"])
                self.assertIn("Invalid face embedding", res["message"])

        self.assertFalse(os.path.exists(os.path.join(self.tmp_embeddings, "ST106.npy")))

    def test_07_corrupted_existing_embedding_skipped_safely(self):
        """Skip corrupted existing .npy templates safely during duplicate-face check."""
        conn = sqlite3.connect(self.tmp_db)
        conn.execute(
            "CREATE TABLE IF NOT EXISTS students (student_id TEXT PRIMARY KEY, name TEXT NOT NULL, department TEXT NOT NULL, year TEXT NOT NULL, consent_status TEXT NOT NULL, created_at TEXT NOT NULL)"
        )
        conn.execute("INSERT INTO students VALUES ('CORRUPT1', 'Corrupt User', 'CSE', '4', 'yes', '2026-01-01 00:00:00')")
        conn.commit()
        conn.close()
        with open(os.path.join(self.tmp_embeddings, "CORRUPT1.npy"), "wb") as f:
            f.write(b"corrupted-binary-garbage")

        res = enrollment.enroll_student("ST201", "Clean Student", "CSE-DS", "3", self.img_person_b, "yes")
        self.assertTrue(res["success"], res.get("message"))

        emb = np.load(res["embedding_path"])
        dup_info = enrollment.check_duplicate_face(emb, exclude_student_id="ST201")
        self.assertFalse(dup_info["is_duplicate"])
        self.assertIn("CORRUPT1", dup_info["skipped_corrupted_ids"])

    def test_08_db_failure_and_filesystem_rollback(self):
        """Verify atomic rollback: failed embedding write or DB commit leaves zero partial DB rows or files."""
        # Case A: _atomic_write_npy fails after DB insert and JSON write
        with patch.object(enrollment, "_atomic_write_npy", side_effect=OSError("Disk full")):
            res = enrollment.enroll_student("ST301", "Rollback One", "CSE-DS", "4", self.img_person_b, "yes")
            self.assertFalse(res["success"])
            self.assertIn("rolled back", res["message"].lower())

        self.assertFalse(os.path.exists(os.path.join(self.tmp_profiles, "ST301.json")))
        self.assertFalse(os.path.exists(os.path.join(self.tmp_embeddings, "ST301.npy")))
        conn = sqlite3.connect(self.tmp_db)
        count = conn.execute("SELECT COUNT(*) FROM students WHERE student_id='ST301'").fetchone()[0]
        conn.close()
        self.assertEqual(count, 0)

        # Case B: DB commit fails after both files are staged
        orig_connect = sqlite3.connect

        class FailingCommitConn:
            def __init__(self, real_conn):
                self._real = real_conn

            def execute(self, *args, **kwargs):
                return self._real.execute(*args, **kwargs)

            def cursor(self):
                return self._real.cursor()

            def commit(self):
                raise sqlite3.OperationalError("Simulated commit failure")

            def rollback(self):
                return self._real.rollback()

            def close(self):
                return self._real.close()

        with patch("app.enrollment.sqlite3.connect", side_effect=lambda *a, **kw: FailingCommitConn(orig_connect(*a, **kw))):
            res_b = enrollment.enroll_student("ST302", "Rollback Two", "CSE-DS", "4", self.img_person_b, "yes")
            self.assertFalse(res_b["success"])
            self.assertIn("rolled back", res_b["message"].lower())

        self.assertFalse(os.path.exists(os.path.join(self.tmp_profiles, "ST302.json")))
        self.assertFalse(os.path.exists(os.path.join(self.tmp_embeddings, "ST302.npy")))

    def test_09_production_clean_empty_state_verified(self):
        """Verify active production DB starts cleanly with zero students/attendance and zero student media."""
        real_db = os.path.join(PROJECT_ROOT, "database", "attendance.db")
        conn = sqlite3.connect(real_db)
        student_cnt = conn.execute("SELECT COUNT(*) FROM students").fetchone()[0]
        att_cnt = conn.execute("SELECT COUNT(*) FROM attendance").fetchone()[0]
        conn.close()
        self.assertEqual(student_cnt, 0)
        self.assertEqual(att_cnt, 0)

        for sub in ("embeddings", "enrollment", "exports", "test_images"):
            d = os.path.join(PROJECT_ROOT, "data", sub)
            files = [f for f in os.listdir(d) if os.path.isfile(os.path.join(d, f))] if os.path.isdir(d) else []
            self.assertEqual(files, [], f"Expected clean empty directory: data/{sub}, found {files}")

        hist_backup = os.path.join(PROJECT_ROOT, "database", "attendance_pre_phase6_backup.db")
        self.assertTrue(os.path.exists(hist_backup))

    def test_10_delete_student_artifact_failures_and_retry(self):
        """Verify delete_student failure-injection for each artifact, DB failure, missing attendance table, and retry."""
        tmp_photos = os.path.join(self.tmp_dir, "photos")
        os.makedirs(tmp_photos, exist_ok=True)
        orig_remove = os.remove

        with patch.object(enrollment, "_resolve_photo_dir", return_value=tmp_photos):
            # 1. Partial cleanup & individual artifact deletion failures (.npy, .jpg, .json)
            for idx, fail_ext in enumerate((".npy", ".jpg", ".json"), start=1):
                sid = f"DELF{idx:02d}"
                res = enrollment.enroll_student(sid, f"Delete Fail {idx}", "CSE-DS", "4", self.img_person_b, "yes")
                self.assertTrue(res["success"], res.get("message"))
                photo_path = os.path.join(tmp_photos, f"{sid}.jpg")
                with open(photo_path, "wb") as pf:
                    pf.write(b"fake-jpg")

                def _fail_on_ext(path, target_ext=fail_ext):
                    if str(path).endswith(target_ext):
                        raise PermissionError(f"Locked {target_ext}")
                    return orig_remove(path)

                with patch("app.enrollment.os.remove", side_effect=_fail_on_ext):
                    fail_res = enrollment.delete_student(sid)
                self.assertFalse(fail_res["success"])
                self.assertTrue(any(fail_ext in item for item in fail_res.get("failed_files", [])))

                # Student must remain in DB as inactive (never deleted or left active)
                conn = sqlite3.connect(self.tmp_db)
                row = conn.execute("SELECT consent_status FROM students WHERE student_id = ?", (sid,)).fetchone()
                conn.close()
                self.assertEqual(row, ("inactive",))

                # Retry succeeds once file lock clears (even when attendance table does not exist)
                retry_res = enrollment.delete_student(sid)
                self.assertTrue(retry_res["success"], retry_res.get("message"))
                conn = sqlite3.connect(self.tmp_db)
                self.assertIsNone(conn.execute("SELECT student_id FROM students WHERE student_id = ?", (sid,)).fetchone())
                conn.close()

            # 2. Database deletion failure after artifact cleanup keeps student inactive
            res_db = enrollment.enroll_student("DELDB01", "DB Fail", "CSE-DS", "4", self.img_person_b, "yes")
            self.assertTrue(res_db["success"], res_db.get("message"))
            orig_connect = enrollment._get_enrollment_db_connection
            call_count = {"n": 0}

            def _fail_second_tx():
                call_count["n"] += 1
                real_conn = orig_connect()
                if call_count["n"] == 2:
                    class _FailDeleteConn:
                        def execute(self, *a, **kw):
                            return real_conn.execute(*a, **kw)
                        def cursor(self):
                            return real_conn.cursor()
                        def commit(self):
                            raise sqlite3.OperationalError("Simulated DB delete commit failure")
                        def rollback(self):
                            return real_conn.rollback()
                        def close(self):
                            return real_conn.close()
                    return _FailDeleteConn()
                return real_conn

            with patch.object(enrollment, "_get_enrollment_db_connection", side_effect=_fail_second_tx):
                db_fail_res = enrollment.delete_student("DELDB01")
            self.assertFalse(db_fail_res["success"])
            conn = sqlite3.connect(self.tmp_db)
            row = conn.execute("SELECT consent_status FROM students WHERE student_id = 'DELDB01'").fetchone()
            conn.close()
            self.assertEqual(row, ("inactive",))

            # Retry succeeds cleanly
            self.assertTrue(enrollment.delete_student("DELDB01")["success"])

    def test_11_delete_student_biometrics_failure_injection_and_retry(self):
        """Verify delete_student_biometrics keeps student inactive on file failure and succeeds on retry."""
        tmp_photos = os.path.join(self.tmp_dir, "photos")
        os.makedirs(tmp_photos, exist_ok=True)
        orig_remove = os.remove

        with patch.object(enrollment, "_resolve_photo_dir", return_value=tmp_photos):
            res = enrollment.enroll_student("BIOF01", "Bio Fail", "CSE-DS", "4", self.img_person_b, "yes")
            self.assertTrue(res["success"], res.get("message"))
            with open(os.path.join(tmp_photos, "BIOF01.jpg"), "wb") as pf:
                pf.write(b"fake-jpg")

            def _fail_npy(path):
                if str(path).endswith(".npy"):
                    raise PermissionError("Locked embedding")
                return orig_remove(path)

            with patch("app.enrollment.os.remove", side_effect=_fail_npy):
                fail_res = enrollment.delete_student_biometrics("BIOF01", actor_username="admin")
            self.assertFalse(fail_res["success"])
            self.assertTrue(any("BIOF01.npy" in f for f in fail_res.get("failed_files", [])))

            conn = sqlite3.connect(self.tmp_db)
            row = conn.execute("SELECT consent_status FROM students WHERE student_id = 'BIOF01'").fetchone()
            conn.close()
            self.assertEqual(row, ("inactive",))

            retry_res = enrollment.delete_student_biometrics("BIOF01", actor_username="admin")
            self.assertTrue(retry_res["success"], retry_res.get("message"))
            self.assertEqual(retry_res.get("failed_files"), [])
            self.assertFalse(os.path.exists(os.path.join(self.tmp_embeddings, "BIOF01.npy")))


if __name__ == "__main__":
    suite = unittest.TestLoader().loadTestsFromTestCase(TestEnrollmentHardening)
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
