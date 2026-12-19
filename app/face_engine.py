import os
import threading
import cv2
import numpy as np
from insightface.app import FaceAnalysis

# Default verification threshold determined via experimental FAR/FRR evaluation
DEFAULT_VERIFICATION_THRESHOLD = 0.58
DEFAULT_MIN_MARGIN = 0.05
EXPECTED_EMBEDDING_DIM = 512
EXPECTED_PROVIDERS = ("CPUExecutionProvider",)
EXPECTED_RECOGNITION_MODEL = "w600k_r50.onnx"


class FaceEngine:
    """
    Singleton Face Analysis Engine utilizing InsightFace buffalo_l (ArcFace + RetinaFace).
    Handles CPU-only face detection, 512-D embedding extraction & validation,
    image quality checks, 1:1 verification, and 1:N identification.
    """
    _instance = None
    _init_lock = threading.Lock()

    def __new__(cls, *args, **kwargs):
        if cls._instance is None:
            with cls._init_lock:
                if cls._instance is None:
                    cls._instance = super(FaceEngine, cls).__new__(cls)
                    cls._instance._initialized = False
        return cls._instance

    def __init__(self, model_name="buffalo_l", ctx_id=-1, det_size=(640, 640)):
        if getattr(self, "_initialized", False):
            return

        self.model_name = model_name
        self.ctx_id = ctx_id
        self.det_size = det_size
        self._app = None
        self._load_error = None
        self._initialized = True

    def initialize(self):
        """Lazy load and prepare InsightFace model for CPU-only execution."""
        if self._app is not None:
            return self._app

        with self._init_lock:
            if self._app is not None:
                return self._app

            self._load_error = None
            try:
                print("[FaceEngine] Loading InsightFace model:", self.model_name)
                app = FaceAnalysis(
                    name=self.model_name,
                    allowed_modules=["detection", "recognition"],
                    providers=list(EXPECTED_PROVIDERS)
                )
                app.prepare(
                    ctx_id=self.ctx_id,
                    det_size=self.det_size
                )

                models = getattr(app, "models", None) or {}
                if "detection" not in models or "recognition" not in models:
                    raise RuntimeError(
                        f"Incomplete InsightFace '{self.model_name}' pipeline: "
                        f"loaded tasks={list(models.keys())}"
                    )

                rec_model = models["recognition"]
                rec_onnx_file = os.path.basename(getattr(rec_model, "model_file", "") or "")
                if self.model_name == "buffalo_l" and rec_onnx_file and rec_onnx_file != EXPECTED_RECOGNITION_MODEL:
                    raise RuntimeError(
                        f"Unexpected recognition model '{rec_onnx_file}'; expected '{EXPECTED_RECOGNITION_MODEL}'."
                    )

                self._app = app
                print("[FaceEngine] Model initialized successfully.")
                return self._app
            except Exception as exc:
                self._app = None
                self._load_error = str(exc)
                raise RuntimeError(
                    f"[FaceEngine] Failed to initialize InsightFace '{self.model_name}' on CPUExecutionProvider: {exc}"
                ) from exc

    def is_ready(self) -> bool:
        """Check if engine is initialized and ready for inference."""
        return self._app is not None and self._load_error is None

    def get_status(self) -> dict:
        """Return diagnostic status of the InsightFace engine."""
        models = getattr(self._app, "models", {}) if self._app is not None else {}
        loaded_models = {}
        for task, model in models.items():
            model_file = getattr(model, "model_file", None)
            session = getattr(model, "session", None)
            providers = session.get_providers() if session is not None and hasattr(session, "get_providers") else []
            loaded_models[task] = {
                "model_file": os.path.basename(model_file) if model_file else None,
                "providers": providers,
            }
        return {
            "ready": self.is_ready(),
            "model_name": self.model_name,
            "providers": list(EXPECTED_PROVIDERS),
            "embedding_dim": EXPECTED_EMBEDDING_DIM,
            "det_size": self.det_size,
            "loaded_models": loaded_models,
            "last_error": self._load_error,
        }

    def detect_faces(self, image_or_path):
        """
        Detect all faces in an image.
        Accepts numpy array (non-empty 3-channel BGR uint8 image) or file path string.
        Returns a list of InsightFace Face objects.
        """
        if isinstance(image_or_path, str):
            if not image_or_path.strip() or not os.path.exists(image_or_path):
                raise FileNotFoundError(f"Image not found at path: {image_or_path}")
            image = cv2.imread(image_or_path)
            if image is None:
                raise ValueError(f"Failed to decode image from path: {image_or_path}")
        elif isinstance(image_or_path, np.ndarray):
            image = image_or_path
        else:
            raise TypeError("image_or_path must be a file path string or numpy ndarray.")

        if image.size == 0 or image.ndim != 3 or image.shape[2] != 3:
            raise ValueError(
                f"Invalid image shape {getattr(image, 'shape', None)}: expected non-empty (H, W, 3) BGR image."
            )
        if image.dtype != np.uint8:
            raise ValueError(
                f"Invalid image dtype '{image.dtype}': expected uint8 BGR image."
            )

        app = self.initialize()
        faces = app.get(image)
        return faces

    def check_quality(self, image, face=None):
        """
        Evaluate image quality:
        1. Valid image and face object
        2. Detection confidence score (>= 0.60)
        3. Minimum bounding box dimension (>= 50x50 px) within image bounds
        4. Sharpness / blurriness test via Laplacian variance (>= 30.0)
        Returns (is_acceptable: bool, message: str)
        """
        if image is None or not isinstance(image, np.ndarray) or image.size == 0 or image.ndim < 2:
            return False, "Invalid or empty image."

        if face is None:
            return False, "No face provided for quality evaluation."

        det_score = float(getattr(face, "det_score", 0.0))
        if not np.isfinite(det_score) or det_score < 0.60:
            return False, f"Low detection confidence: {det_score:.2f} < 0.60"

        raw_bbox = getattr(face, "bbox", None)
        if raw_bbox is None:
            return False, "Missing face bounding box."

        bbox_arr = np.asarray(raw_bbox)
        if bbox_arr.size < 4 or not np.all(np.isfinite(bbox_arr[:4])):
            return False, "Invalid face bounding box coordinates."

        bbox = bbox_arr[:4].astype(int)
        w = max(0, int(bbox[2] - bbox[0]))
        h = max(0, int(bbox[3] - bbox[1]))
        if w < 50 or h < 50:
            return False, f"Face region too small: {w}x{h} px"

        # Check blurriness within cropped face area
        x1, y1 = max(0, int(bbox[0])), max(0, int(bbox[1]))
        x2, y2 = min(image.shape[1], int(bbox[2])), min(image.shape[0], int(bbox[3]))
        if x2 <= x1 or y2 <= y1:
            return False, "Face bounding box outside image bounds."

        face_roi = image[y1:y2, x1:x2]
        if face_roi.size == 0:
            return False, "Empty face region of interest."

        gray = cv2.cvtColor(face_roi, cv2.COLOR_BGR2GRAY) if face_roi.ndim == 3 else face_roi
        mean_luma = float(np.mean(gray))
        if not np.isfinite(mean_luma) or mean_luma < 25.0:
            return False, f"Face image is too dark (brightness: {mean_luma:.1f} < 25.0)"
        if mean_luma > 240.0:
            return False, f"Face image is overexposed (brightness: {mean_luma:.1f} > 240.0)"

        laplacian_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        if not np.isfinite(laplacian_var) or laplacian_var < 30.0:
            return False, f"Face image is blurry (Laplacian variance: {laplacian_var:.1f} < 30.0)"

        return True, "Quality check passed"

    @staticmethod
    def validate_embedding(embedding) -> tuple[bool, np.ndarray | None, str]:
        """
        Validate that an embedding is a 512-dimensional finite numeric vector with non-zero norm.
        Returns: (is_valid: bool, float32_array_or_None, reason: str)
        """
        if embedding is None:
            return False, None, "Embedding is None."

        try:
            arr = np.asarray(embedding)
        except Exception as exc:
            return False, None, f"Failed to convert embedding to array: {exc}"

        if arr.dtype == np.bool_ or not np.issubdtype(arr.dtype, np.number) or np.issubdtype(arr.dtype, np.complexfloating):
            return False, None, f"Invalid embedding dtype '{arr.dtype}'; expected real numeric dtype."

        if arr.shape != (EXPECTED_EMBEDDING_DIM,):
            return False, None, f"Invalid embedding shape {arr.shape}; expected ({EXPECTED_EMBEDDING_DIM},)."

        try:
            arr_f32 = arr.astype(np.float32, copy=False)
        except (TypeError, ValueError) as exc:
            return False, None, f"Cannot cast embedding to float32: {exc}"

        if not np.all(np.isfinite(arr_f32)):
            return False, None, "Embedding contains NaN or infinite values."

        norm = float(np.linalg.norm(arr_f32.astype(np.float64)))
        if not np.isfinite(norm) or norm <= 1e-12:
            return False, None, "Embedding has zero or degenerate norm."

        return True, arr_f32, "Valid 512-D embedding"

    @classmethod
    def normalize_embedding(cls, embedding) -> np.ndarray | None:
        """
        Validate and L2-normalize a 512-D embedding vector.
        Returns unit-norm float32 ndarray of shape (512,) or None if invalid.
        """
        is_valid, arr, _ = cls.validate_embedding(embedding)
        if not is_valid or arr is None:
            return None
        norm = float(np.linalg.norm(arr.astype(np.float64)))
        return (arr.astype(np.float64) / norm).astype(np.float32)

    def extract_embedding(self, image_or_path, single_face_required=True):
        """
        Extract and validate the 512-D face embedding vector from an image.
        If single_face_required=True, errors if 0 or >1 faces are present.
        Returns: (embedding: np.ndarray | None, face_object_or_error_msg)
        """
        faces = self.detect_faces(image_or_path)

        if len(faces) == 0:
            return None, "No face detected in image."

        if single_face_required and len(faces) > 1:
            return None, f"Multiple faces ({len(faces)}) detected. Please provide an image with exactly one face."

        # Select the primary face (highest detection score)
        best_face = max(faces, key=lambda f: float(getattr(f, "det_score", 0.0)))
        embedding = getattr(best_face, "embedding", None)

        is_valid, valid_emb, reason = self.validate_embedding(embedding)
        if not is_valid:
            return None, f"Could not compute valid face embedding: {reason}"

        return valid_emb, best_face

    @staticmethod
    def compute_similarity(embedding1, embedding2) -> float:
        """
        Compute Cosine Similarity between two validated 512-dimensional embeddings:
        similarity = (A . B) / (||A|| * ||B||)
        Returns float in [-1.0, 1.0], or 0.0 safely if either embedding is invalid.
        """
        valid1, emb1, _ = FaceEngine.validate_embedding(embedding1)
        valid2, emb2, _ = FaceEngine.validate_embedding(embedding2)
        if not valid1 or not valid2 or emb1 is None or emb2 is None:
            return 0.0

        v1 = emb1.astype(np.float64)
        v2 = emb2.astype(np.float64)
        norm1 = float(np.linalg.norm(v1))
        norm2 = float(np.linalg.norm(v2))

        if norm1 <= 1e-12 or norm2 <= 1e-12:
            return 0.0

        similarity = float(np.dot(v1, v2) / (norm1 * norm2))
        if not np.isfinite(similarity):
            return 0.0
        return float(np.clip(similarity, -1.0, 1.0))

    def verify_1_to_1(self, query_embedding, enrolled_embedding, threshold=DEFAULT_VERIFICATION_THRESHOLD):
        """
        1:1 Verification: Verify whether query face matches claimed enrolled identity.
        Returns dict with match decision, similarity score, and threshold.
        """
        valid_q, _, _ = self.validate_embedding(query_embedding)
        valid_e, _, _ = self.validate_embedding(enrolled_embedding)

        try:
            thresh_val = float(threshold)
        except (TypeError, ValueError):
            thresh_val = DEFAULT_VERIFICATION_THRESHOLD

        if not valid_q or not valid_e or not np.isfinite(thresh_val):
            return {
                "verified": False,
                "similarity": 0.0,
                "threshold": thresh_val if np.isfinite(thresh_val) else DEFAULT_VERIFICATION_THRESHOLD,
                "status": "REJECTED"
            }

        score = self.compute_similarity(query_embedding, enrolled_embedding)
        is_verified = bool(score >= thresh_val)
        return {
            "verified": is_verified,
            "similarity": round(score, 4),
            "threshold": thresh_val,
            "status": "VERIFIED" if is_verified else "REJECTED"
        }

    def identify_1_to_n(self, query_embedding, enrolled_students, threshold=DEFAULT_VERIFICATION_THRESHOLD, min_margin=DEFAULT_MIN_MARGIN):
        """
        1:N Identification: Compare query face against a collection of enrolled students.
        enrolled_students: list of dicts or tuples:
           dict: {"student_id": ..., "name": ..., "department": ..., "embedding": np.ndarray}
           or tuple: (student_id, name, department, embedding)
        Rejects invalid query embeddings, skips corrupted enrolled embeddings,
        and rejects ambiguous matches where (best_score - second_score) < min_margin.
        """
        valid_q, _, _ = self.validate_embedding(query_embedding)
        try:
            thresh_val = float(threshold)
            margin_val = float(min_margin)
        except (TypeError, ValueError):
            thresh_val = DEFAULT_VERIFICATION_THRESHOLD
            margin_val = DEFAULT_MIN_MARGIN

        if not valid_q or not np.isfinite(thresh_val) or not np.isfinite(margin_val):
            return {
                "verified": False,
                "best_student": None,
                "matched_candidate": None,
                "best_score": 0.0,
                "second_score": 0.0,
                "score_margin": 0.0,
                "is_ambiguous": False,
                "threshold": thresh_val if np.isfinite(thresh_val) else DEFAULT_VERIFICATION_THRESHOLD,
                "min_margin": margin_val if np.isfinite(margin_val) else DEFAULT_MIN_MARGIN,
                "comparisons": [],
                "status": "REJECTED"
            }

        comparisons = []

        for student in enrolled_students:
            raw_templates = []
            if isinstance(student, dict):
                s_id = student.get("student_id")
                s_name = student.get("name", "")
                s_dept = student.get("department", "")
                multi_embs = student.get("embeddings")
                if multi_embs is not None:
                    if isinstance(multi_embs, np.ndarray) and multi_embs.ndim == 2:
                        raw_templates.extend(list(multi_embs))
                    elif isinstance(multi_embs, (list, tuple)):
                        raw_templates.extend(multi_embs)
                s_emb = student.get("embedding")
                if s_emb is not None:
                    raw_templates.append(s_emb)
            elif isinstance(student, (tuple, list)) and len(student) >= 4:
                s_id, s_name, s_dept, s_emb = student[0], student[1], student[2], student[3]
                if s_emb is not None:
                    raw_templates.append(s_emb)
            else:
                continue

            if not s_id or not raw_templates:
                continue

            best_student_score = None
            valid_count = 0
            for tpl in raw_templates:
                valid_s, valid_tpl, _ = self.validate_embedding(tpl)
                if not valid_s or valid_tpl is None:
                    continue
                valid_count += 1
                sim = self.compute_similarity(query_embedding, valid_tpl)
                if best_student_score is None or sim > best_student_score:
                    best_student_score = sim

            if valid_count == 0 or best_student_score is None:
                continue

            comparisons.append({
                "student_id": s_id,
                "name": s_name,
                "department": s_dept,
                "similarity": round(float(best_student_score), 4),
                "matched_templates": valid_count,
            })

        sorted_comparisons = sorted(comparisons, key=lambda x: x["similarity"], reverse=True)

        if not sorted_comparisons:
            return {
                "verified": False,
                "best_student": None,
                "matched_candidate": None,
                "best_score": 0.0,
                "second_score": 0.0,
                "score_margin": 0.0,
                "is_ambiguous": False,
                "threshold": thresh_val,
                "min_margin": margin_val,
                "comparisons": [],
                "status": "REJECTED"
            }

        best = sorted_comparisons[0]
        best_score = best["similarity"]
        candidate_student = {
            "student_id": best["student_id"],
            "name": best["name"],
            "department": best["department"]
        }

        second_score = sorted_comparisons[1]["similarity"] if len(sorted_comparisons) > 1 else 0.0
        score_margin = round(best_score - second_score, 4) if len(sorted_comparisons) > 1 else 1.0

        is_above_threshold = bool(best_score >= thresh_val)
        is_ambiguous = bool(len(sorted_comparisons) > 1 and is_above_threshold and score_margin < margin_val)

        if is_above_threshold and not is_ambiguous:
            status = "VERIFIED"
            verified = True
            best_student = candidate_student
        elif is_ambiguous:
            status = "UNCERTAIN"
            verified = False
            best_student = None
        else:
            status = "REJECTED"
            verified = False
            best_student = None

        return {
            "verified": verified,
            "best_student": best_student,
            "matched_candidate": candidate_student,
            "best_score": round(best_score, 4),
            "second_score": round(second_score, 4),
            "score_margin": round(score_margin, 4),
            "is_ambiguous": is_ambiguous,
            "threshold": thresh_val,
            "min_margin": margin_val,
            "comparisons": sorted_comparisons,
            "status": status
        }

    @staticmethod
    def draw_hud(image, bbox, label, color=(0, 255, 0), subtitle=None):
        """
        Draw bounding box, header banner, and label on OpenCV frame.
        """
        if image is None or bbox is None:
            return image
        x1, y1, x2, y2 = np.asarray(bbox)[:4].astype(int)
        cv2.rectangle(image, (x1, y1), (x2, y2), color, 2)

        # Header tag
        tag_text = label
        (tw, th), _ = cv2.getTextSize(tag_text, cv2.FONT_HERSHEY_SIMPLEX, 0.6, 1)
        tag_y1 = max(0, y1 - 25)
        tag_y2 = y1
        cv2.rectangle(image, (x1, tag_y1), (x1 + tw + 10, tag_y2), color, -1)
        cv2.putText(
            image, tag_text, (x1 + 5, tag_y2 - 6),
            cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1, cv2.LINE_AA
        )

        if subtitle:
            cv2.putText(
                image, subtitle, (x1, y2 + 20),
                cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 1, cv2.LINE_AA
            )
        return image


# Global singleton instance
face_engine = FaceEngine()


if __name__ == "__main__":
    print("Testing FaceEngine initialization...")
    engine = FaceEngine()
    test_img = "data/test_images/test.jpeg"
    if os.path.exists(test_img):
        emb, face = engine.extract_embedding(test_img)
        if emb is not None:
            print("Successfully extracted 512-D embedding. Shape:", emb.shape)
            print("First 5 values:", emb[:5])
        else:
            print("Extraction failed:", face)
    else:
        print("Test image not found:", test_img)
