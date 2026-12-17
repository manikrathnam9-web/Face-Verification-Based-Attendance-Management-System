import os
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

from app.face_engine import (
    FaceEngine,
    face_engine,
    DEFAULT_VERIFICATION_THRESHOLD,
    DEFAULT_MIN_MARGIN,
    EXPECTED_EMBEDDING_DIM,
    EXPECTED_PROVIDERS,
    EXPECTED_RECOGNITION_MODEL,
)


def _make_unit_vec(seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    vec = rng.normal(size=(EXPECTED_EMBEDDING_DIM,)).astype(np.float32)
    return (vec / np.linalg.norm(vec)).astype(np.float32)


class TestFaceEngineHardening(unittest.TestCase):
    def test_01_singleton_cpu_provider_and_is_ready(self):
        """Verify singleton behavior, CPUExecutionProvider, buffalo_l models, and is_ready()."""
        engine2 = FaceEngine()
        self.assertIs(face_engine, engine2)
        self.assertEqual(DEFAULT_VERIFICATION_THRESHOLD, 0.58)
        self.assertEqual(DEFAULT_MIN_MARGIN, 0.05)
        self.assertEqual(EXPECTED_PROVIDERS, ("CPUExecutionProvider",))

        # Ensure initialize() loads buffalo_l on CPUExecutionProvider
        face_engine.initialize()
        self.assertTrue(face_engine.is_ready())

        status = face_engine.get_status()
        self.assertTrue(status["ready"])
        self.assertEqual(status["model_name"], "buffalo_l")
        self.assertEqual(status["embedding_dim"], 512)
        self.assertIsNone(status["last_error"])

        loaded = status["loaded_models"]
        self.assertIn("detection", loaded)
        self.assertIn("recognition", loaded)
        self.assertEqual(loaded["recognition"]["model_file"], EXPECTED_RECOGNITION_MODEL)
        self.assertEqual(loaded["recognition"]["providers"], ["CPUExecutionProvider"])
        self.assertEqual(loaded["detection"]["providers"], ["CPUExecutionProvider"])

    def test_02_model_loading_failure_handling(self):
        """Verify initialize() handles model loading failures safely and is_ready() becomes False."""
        saved_app = face_engine._app
        saved_err = face_engine._load_error
        try:
            face_engine._app = None
            face_engine._load_error = None
            self.assertFalse(face_engine.is_ready())

            with patch("app.face_engine.FaceAnalysis", side_effect=OSError("Simulated missing ONNX model")):
                with self.assertRaises(RuntimeError) as ctx:
                    face_engine.initialize()

            self.assertIn("CPUExecutionProvider", str(ctx.exception))
            self.assertFalse(face_engine.is_ready())
            status = face_engine.get_status()
            self.assertFalse(status["ready"])
            self.assertIn("Simulated missing ONNX model", status["last_error"])
        finally:
            face_engine._app = saved_app
            face_engine._load_error = saved_err

    def test_03_invalid_image_handling(self):
        """Verify detect_faces and extract_embedding reject invalid images safely."""
        with self.assertRaises(FileNotFoundError):
            face_engine.detect_faces("nonexistent_image_path_12345.jpg")

        with self.assertRaises(FileNotFoundError):
            face_engine.detect_faces("   ")

        with self.assertRaises(TypeError):
            face_engine.detect_faces(12345)

        with self.assertRaises(ValueError):
            face_engine.detect_faces(np.array([], dtype=np.uint8))

        with self.assertRaises(ValueError):
            face_engine.detect_faces(np.zeros((100, 100), dtype=np.uint8))

        with self.assertRaises(ValueError):
            face_engine.detect_faces(np.zeros((100, 100, 4), dtype=np.uint8))

        with self.assertRaises(ValueError):
            face_engine.detect_faces(np.zeros((100, 100, 3), dtype=np.float32))

        with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as tmp:
            tmp.write(b"not-a-valid-jpeg")
            bad_path = tmp.name
        try:
            with self.assertRaises(ValueError):
                face_engine.detect_faces(bad_path)
        finally:
            os.remove(bad_path)

        # Blank image -> no face detected
        blank = np.zeros((240, 240, 3), dtype=np.uint8)
        emb, msg = face_engine.extract_embedding(blank)
        self.assertIsNone(emb)
        self.assertIn("No face detected", msg)

    def test_04_quality_filtering(self):
        """Verify face quality checks (confidence, bbox size, bounds, blurriness)."""
        sharp_img = np.zeros((240, 240, 3), dtype=np.uint8)
        # Checkerboard high-frequency texture inside ROI [40:160, 40:160]
        for y in range(40, 160):
            for x in range(40, 160):
                sharp_img[y, x] = (255, 255, 255) if ((x + y) % 2 == 0) else (0, 0, 0)

        valid_face = SimpleNamespace(det_score=0.92, bbox=np.array([40, 40, 160, 160]))
        ok, msg = face_engine.check_quality(sharp_img, valid_face)
        self.assertTrue(ok, msg)

        # None image / None face
        self.assertFalse(face_engine.check_quality(None, valid_face)[0])
        self.assertFalse(face_engine.check_quality(sharp_img, None)[0])

        # Low detection confidence
        low_conf = SimpleNamespace(det_score=0.45, bbox=np.array([40, 40, 160, 160]))
        self.assertFalse(face_engine.check_quality(sharp_img, low_conf)[0])

        # Too small bbox
        tiny_face = SimpleNamespace(det_score=0.95, bbox=np.array([40, 40, 75, 75]))
        self.assertFalse(face_engine.check_quality(sharp_img, tiny_face)[0])

        # Out of bounds bbox
        oob_face = SimpleNamespace(det_score=0.95, bbox=np.array([300, 300, 400, 400]))
        self.assertFalse(face_engine.check_quality(sharp_img, oob_face)[0])

        # Blurry / flat ROI
        blur_img = np.full((240, 240, 3), 128, dtype=np.uint8)
        self.assertFalse(face_engine.check_quality(blur_img, valid_face)[0])

    def test_05_embedding_validation_and_normalization(self):
        """Verify 512-D, finite, non-zero norm, and numeric dtype validation."""
        valid = _make_unit_vec(1) * 20.0
        ok, arr, _ = FaceEngine.validate_embedding(valid)
        self.assertTrue(ok)
        self.assertEqual(arr.shape, (512,))
        self.assertEqual(arr.dtype, np.float32)

        normed = FaceEngine.normalize_embedding(valid)
        self.assertIsNotNone(normed)
        self.assertAlmostEqual(float(np.linalg.norm(normed)), 1.0, places=5)

        bad_cases = [
            None,
            np.ones((128,), dtype=np.float32),
            np.ones((1, 512), dtype=np.float32),
            np.ones((512, 1), dtype=np.float32),
            np.zeros((512,), dtype=np.float32),
            np.array([np.nan] + [1.0] * 511, dtype=np.float32),
            np.array([np.inf] + [1.0] * 511, dtype=np.float32),
            np.array([-np.inf] + [1.0] * 511, dtype=np.float32),
            np.ones((512,), dtype=bool),
            np.array(["x"] * 512),
            np.ones((512,), dtype=np.complex64),
        ]
        for bad in bad_cases:
            ok_bad, arr_bad, _ = FaceEngine.validate_embedding(bad)
            self.assertFalse(ok_bad, f"Expected invalid embedding rejection for {type(bad)}")
            self.assertIsNone(arr_bad)
            self.assertIsNone(FaceEngine.normalize_embedding(bad))

    def test_06_cosine_similarity_and_corrupted_inputs(self):
        """Verify exact cosine similarity math and safe handling of corrupted embeddings."""
        v = _make_unit_vec(7)
        self.assertAlmostEqual(FaceEngine.compute_similarity(v, v * 15.0), 1.0, places=5)
        self.assertAlmostEqual(FaceEngine.compute_similarity(v, -v), -1.0, places=5)

        e1 = np.zeros((512,), dtype=np.float32)
        e1[0] = 1.0
        e2 = np.zeros((512,), dtype=np.float32)
        e2[1] = 1.0
        self.assertAlmostEqual(FaceEngine.compute_similarity(e1, e2), 0.0, places=5)

        # Corrupted inputs never raise exceptions
        self.assertEqual(FaceEngine.compute_similarity(v, None), 0.0)
        self.assertEqual(FaceEngine.compute_similarity(v, np.zeros((512,), dtype=np.float32)), 0.0)
        self.assertEqual(FaceEngine.compute_similarity(v, np.array([np.nan] * 512)), 0.0)
        self.assertEqual(FaceEngine.compute_similarity(v, np.ones((256,), dtype=np.float32)), 0.0)
        self.assertEqual(FaceEngine.compute_similarity(v, np.ones((512,), dtype=bool)), 0.0)

    def test_07_verify_1_to_1_behavior(self):
        """Verify 1:1 verification threshold behavior and corrupted input safety."""
        v1 = _make_unit_vec(10)
        res_ok = face_engine.verify_1_to_1(v1, v1 * 3.0)
        self.assertTrue(res_ok["verified"])
        self.assertEqual(res_ok["status"], "VERIFIED")
        self.assertAlmostEqual(res_ok["similarity"], 1.0, places=4)

        v2 = _make_unit_vec(11)
        res_rej = face_engine.verify_1_to_1(v1, v2)
        self.assertFalse(res_rej["verified"])
        self.assertEqual(res_rej["status"], "REJECTED")

        # Corrupted embedding or NaN threshold safely rejected
        self.assertFalse(face_engine.verify_1_to_1(np.array([np.nan] * 512), v1)["verified"])
        self.assertFalse(face_engine.verify_1_to_1(v1, v1, threshold=float("nan"))["verified"])

    def test_08_identify_1_to_n_unknown_ambiguous_and_corrupted(self):
        """Verify 1:N identification: clear match, unknown rejection, ambiguous rejection, corrupted candidate skip."""
        q = _make_unit_vec(21)
        other = _make_unit_vec(22)
        # Construct second candidate very close to q so margin < 0.05
        ortho = other - np.dot(other, q) * q
        ortho = ortho / np.linalg.norm(ortho)
        near_q = (0.985 * q + 0.172 * ortho).astype(np.float32)

        # 1. Clear match (with corrupted student skipped cleanly)
        enrolled_clear = [
            {"student_id": "S_VALID", "name": "Valid Student", "department": "CSE-DS", "embedding": q},
            {"student_id": "S_OTHER", "name": "Other Student", "department": "CSE", "embedding": ortho},
            {"student_id": "S_BAD", "name": "Corrupt Student", "department": "CSE", "embedding": np.array([np.nan] * 512)},
        ]
        res_clear = face_engine.identify_1_to_n(q, enrolled_clear)
        self.assertTrue(res_clear["verified"])
        self.assertEqual(res_clear["status"], "VERIFIED")
        self.assertEqual(res_clear["best_student"]["student_id"], "S_VALID")
        self.assertEqual(len(res_clear["comparisons"]), 2)

        # 2. Ambiguous match -> UNCERTAIN, verified=False, best_student=None
        enrolled_ambig = [
            {"student_id": "S1", "name": "Student 1", "department": "CSE-DS", "embedding": q},
            {"student_id": "S2", "name": "Student 2", "department": "CSE-DS", "embedding": near_q},
        ]
        res_ambig = face_engine.identify_1_to_n(q, enrolled_ambig, threshold=0.58, min_margin=0.05)
        self.assertFalse(res_ambig["verified"])
        self.assertTrue(res_ambig["is_ambiguous"])
        self.assertEqual(res_ambig["status"], "UNCERTAIN")
        self.assertIsNone(res_ambig["best_student"])

        # 3. Unknown face rejected
        res_unk = face_engine.identify_1_to_n(ortho, [{"student_id": "S1", "name": "S1", "department": "CSE", "embedding": q}])
        self.assertFalse(res_unk["verified"])
        self.assertEqual(res_unk["status"], "REJECTED")
        self.assertIsNone(res_unk["best_student"])

        # 4. Corrupted query rejected even with low threshold
        res_bad_q = face_engine.identify_1_to_n(np.zeros((512,), dtype=np.float32), enrolled_clear, threshold=-1.0)
        self.assertFalse(res_bad_q["verified"])
        self.assertEqual(res_bad_q["status"], "REJECTED")

    def test_09_real_buffalo_l_cpu_inference_and_extraction(self):
        """Verify real buffalo_l CPU initialization, w600k_r50.onnx CPU forward pass, and extraction rules."""
        self.assertTrue(face_engine.is_ready() or face_engine.initialize() is not None)
        self.assertTrue(face_engine.is_ready())

        rec_model = face_engine._app.models.get("recognition")
        self.assertIsNotNone(rec_model)
        self.assertIn("CPUExecutionProvider", rec_model.session.get_providers())

        # Real ONNX Runtime CPU forward pass on synthetic 112x112 tensor (no personal photo needed)
        synthetic_crop = np.full((112, 112, 3), 127, dtype=np.uint8)
        raw_feat = rec_model.get_feat([synthetic_crop])[0]
        ok, norm_feat, msg = FaceEngine.validate_embedding(raw_feat)
        self.assertTrue(ok, f"w600k_r50 CPU inference returned invalid embedding: {msg}")
        self.assertEqual(norm_feat.shape, (512,))

        # Real RetinaFace inference on blank frame returns no faces
        blank_frame = np.zeros((240, 240, 3), dtype=np.uint8)
        self.assertEqual(face_engine.detect_faces(blank_frame), [])

        # Multi-face strict rejection vs primary face extraction
        f1 = SimpleNamespace(det_score=0.92, bbox=np.array([10, 10, 80, 80]), embedding=raw_feat)
        f2 = SimpleNamespace(det_score=0.98, bbox=np.array([120, 10, 210, 100]), embedding=raw_feat * -1.0)
        dummy_img = np.full((240, 240, 3), 128, dtype=np.uint8)
        with patch.object(face_engine, "detect_faces", return_value=[f1, f2]):
            emb_strict, msg_strict = face_engine.extract_embedding(dummy_img, single_face_required=True)
            self.assertIsNone(emb_strict)
            self.assertIn("Multiple faces", msg_strict)

            emb_primary, _ = face_engine.extract_embedding(dummy_img, single_face_required=False)
            self.assertIsNotNone(emb_primary)
            self.assertEqual(emb_primary.shape, (512,))


if __name__ == "__main__":
    suite = unittest.TestLoader().loadTestsFromTestCase(TestFaceEngineHardening)
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
