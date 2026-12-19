import os
import re
import json
import sqlite3
import tempfile
from datetime import datetime
import cv2
import numpy as np

from app.face_engine import (
    face_engine,
    DEFAULT_VERIFICATION_THRESHOLD,
    DEFAULT_MIN_MARGIN,
)
from app.demo_mode import demo_write_guard
from app.runtime_config import get_data_dir, get_database_path, get_storage_root

PROFILE_DIR = get_data_dir("enrollment")
EMBEDDING_DIR = get_data_dir("embeddings")
PHOTO_DIR = get_data_dir("photos")
DATABASE_DIR = os.path.join(get_storage_root(), "database")
DATABASE_PATH = get_database_path()

# Duplicate-face detection aligns with the system verification threshold and margin
DUPLICATE_FACE_THRESHOLD = DEFAULT_VERIFICATION_THRESHOLD  # 0.58
DUPLICATE_AMBIGUITY_MARGIN = DEFAULT_MIN_MARGIN           # 0.05
SUPPORTED_ENROLLMENT_ANGLES = ("front", "left", "right", "up", "down")
ANGLE_SELF_MIN_SIMILARITY = 0.45
STUDENT_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{2,32}$")
ROLL_NUMBER_PATTERN = re.compile(r"^[A-Za-z0-9_/-]{2,32}$")
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _resolve_photo_dir() -> str:
    """Resolve photo storage cleanly, keeping test-patched directories isolated."""
    if PHOTO_DIR != "data/photos":
        return PHOTO_DIR
    if EMBEDDING_DIR != "data/embeddings":
        return os.path.join(os.path.dirname(EMBEDDING_DIR) or ".", "photos")
    return PHOTO_DIR


def _get_enrollment_db_connection():
    """Return a SQLite connection to DATABASE_PATH with foreign keys enabled."""
    db_dir = os.path.dirname(DATABASE_PATH) or DATABASE_DIR
    os.makedirs(db_dir, exist_ok=True)
    conn = sqlite3.connect(DATABASE_PATH, timeout=10.0)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _ensure_students_table(cur) -> None:
    """Ensure core students and extended academic profile tables exist."""
    cur.execute("""
        CREATE TABLE IF NOT EXISTS students (
            student_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            department TEXT NOT NULL,
            year TEXT NOT NULL,
            consent_status TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS student_academic_profiles (
            student_id TEXT PRIMARY KEY,
            roll_number TEXT,
            full_name TEXT NOT NULL,
            department TEXT NOT NULL,
            branch TEXT,
            academic_year TEXT,
            current_year TEXT,
            semester TEXT,
            section TEXT,
            email TEXT,
            phone TEXT,
            photo_path TEXT,
            consent_status TEXT NOT NULL DEFAULT 'yes',
            account_status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (student_id) REFERENCES students(student_id)
                ON UPDATE CASCADE ON DELETE CASCADE
        )
    """)
    cur.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS uq_student_roll_number
        ON student_academic_profiles (LOWER(roll_number))
        WHERE roll_number IS NOT NULL AND roll_number != ''
    """)


def _log_enrollment_audit(cur, event_type: str, student_id: str, actor_username: str, details: str) -> None:
    """Write non-sensitive enrollment audit event if auth_audit_logs table is present."""
    try:
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='auth_audit_logs'")
        if cur.fetchone() is None:
            return
        cur.execute(
            """
            INSERT INTO auth_audit_logs (event_time, username, event_type, role, details)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                str(actor_username or "system")[:64],
                event_type,
                "admin",
                f"student_id={student_id}; {details}"[:250],
            ),
        )
    except sqlite3.Error:
        pass


def load_student_angle_embeddings(student_id: str, emb_dir: str = None) -> list[np.ndarray]:
    """
    Load all valid 512-D embeddings stored for a student (multi-angle `_angles.npy`
    plus primary `.npy`, maintaining full backward compatibility with single-template records).
    """
    base_dir = emb_dir or EMBEDDING_DIR
    angles_path = os.path.join(base_dir, f"{student_id}_angles.npy")
    primary_path = os.path.join(base_dir, f"{student_id}.npy")
    templates: list[np.ndarray] = []

    if os.path.exists(angles_path):
        try:
            arr = np.load(angles_path, allow_pickle=False)
            if isinstance(arr, np.ndarray):
                rows = [arr] if arr.ndim == 1 else (list(arr) if arr.ndim == 2 else [])
                for row in rows:
                    ok, valid_row, _ = face_engine.validate_embedding(row)
                    if ok and valid_row is not None:
                        templates.append(valid_row)
        except Exception:
            pass

    if os.path.exists(primary_path):
        try:
            emb = np.load(primary_path, allow_pickle=False)
            ok, valid_emb, _ = face_engine.validate_embedding(emb)
            if ok and valid_emb is not None and not templates:
                templates.append(valid_emb)
        except Exception:
            pass

    return templates


def _load_valid_enrolled_for_duplicate_check(exclude_student_id: str = None) -> tuple[list, list]:
    """
    Load enrolled students with valid 512-D embeddings for duplicate-face screening.
    Corrupted or missing embeddings are skipped safely and reported in skipped_ids.
    """
    if not os.path.exists(DATABASE_PATH):
        return [], []

    conn = _get_enrollment_db_connection()
    try:
        cur = conn.cursor()
        _ensure_students_table(cur)
        cur.execute("""
            SELECT student_id, name, department
            FROM students
            ORDER BY student_id ASC
        """)
        rows = cur.fetchall()
    finally:
        conn.close()

    valid_enrolled = []
    skipped_ids = []
    for s_id, s_name, s_dept in rows:
        if exclude_student_id and s_id.lower() == exclude_student_id.lower():
            continue
        emb_path = os.path.join(EMBEDDING_DIR, f"{s_id}.npy")
        if not os.path.exists(emb_path):
            skipped_ids.append(s_id)
            continue
        try:
            emb = np.load(emb_path, allow_pickle=False)
        except Exception:
            skipped_ids.append(s_id)
            continue

        is_valid, valid_emb, _ = face_engine.validate_embedding(emb)
        if not is_valid or valid_emb is None:
            skipped_ids.append(s_id)
            continue

        angle_templates = load_student_angle_embeddings(s_id, emb_dir=EMBEDDING_DIR)
        valid_enrolled.append({
            "student_id": s_id,
            "name": s_name,
            "department": s_dept,
            "embedding": valid_emb,
            "embeddings": angle_templates if angle_templates else [valid_emb],
        })

    return valid_enrolled, skipped_ids


def check_duplicate_face(
    candidate_embedding: np.ndarray,
    exclude_student_id: str = None,
    threshold: float = DUPLICATE_FACE_THRESHOLD,
    min_margin: float = DUPLICATE_AMBIGUITY_MARGIN,
) -> dict:
    """
    Compare a validated 512-D candidate embedding against all valid existing enrolled embeddings.
    Policy:
      - Any match >= threshold (0.58) is flagged as a suspected duplicate for manual review.
      - Ambiguous matches (margin < 0.05 between top-2 candidates) are also rejected and flagged.
      - Never merges or modifies existing student records.
    """
    valid_cand, _, reason = face_engine.validate_embedding(candidate_embedding)
    if not valid_cand:
        return {
            "is_duplicate": True,
            "manual_review_required": True,
            "reason": f"Invalid candidate embedding: {reason}",
            "best_score": 0.0,
            "second_score": 0.0,
            "score_margin": 0.0,
            "is_ambiguous": False,
            "matched_student": None,
            "top_matches": [],
            "skipped_corrupted_ids": [],
        }

    enrolled, skipped_ids = _load_valid_enrolled_for_duplicate_check(exclude_student_id=exclude_student_id)
    if not enrolled:
        return {
            "is_duplicate": False,
            "manual_review_required": False,
            "reason": "No existing valid enrolled templates to compare against.",
            "best_score": 0.0,
            "second_score": 0.0,
            "score_margin": 1.0,
            "is_ambiguous": False,
            "matched_student": None,
            "top_matches": [],
            "skipped_corrupted_ids": skipped_ids,
        }

    match_info = face_engine.identify_1_to_n(
        query_embedding=candidate_embedding,
        enrolled_students=enrolled,
        threshold=threshold,
        min_margin=min_margin,
    )

    best_score = match_info["best_score"]
    second_score = match_info["second_score"]
    score_margin = match_info["score_margin"]
    is_ambiguous = match_info["is_ambiguous"]
    top_matches = match_info["comparisons"][:3]
    matched_candidate = match_info.get("matched_candidate")

    if best_score >= threshold:
        if is_ambiguous and len(top_matches) >= 2:
            c1, c2 = top_matches[0], top_matches[1]
            reason_msg = (
                f"Potential duplicate/ambiguous face detected across existing students "
                f"{c1['student_id']} ({c1['name']}, sim={c1['similarity']:.4f}) and "
                f"{c2['student_id']} ({c2['name']}, sim={c2['similarity']:.4f}); "
                f"margin={score_margin:.4f} < {min_margin:.2f}. Manual review required."
            )
        elif matched_candidate:
            reason_msg = (
                f"Potential duplicate face detected: matches existing student "
                f"{matched_candidate['student_id']} ({matched_candidate['name']}) "
                f"with similarity {best_score:.4f} >= {threshold:.2f}. Manual review required."
            )
        else:
            reason_msg = (
                f"Potential duplicate face detected (similarity {best_score:.4f} >= {threshold:.2f}). "
                f"Manual review required."
            )

        return {
            "is_duplicate": True,
            "manual_review_required": True,
            "reason": reason_msg,
            "best_score": best_score,
            "second_score": second_score,
            "score_margin": score_margin,
            "is_ambiguous": is_ambiguous,
            "matched_student": matched_candidate,
            "top_matches": top_matches,
            "skipped_corrupted_ids": skipped_ids,
        }

    return {
        "is_duplicate": False,
        "manual_review_required": False,
        "reason": "No duplicate face detected.",
        "best_score": best_score,
        "second_score": second_score,
        "score_margin": score_margin,
        "is_ambiguous": False,
        "matched_student": None,
        "top_matches": top_matches,
        "skipped_corrupted_ids": skipped_ids,
    }


def _atomic_write_json(target_path: str, payload: dict) -> None:
    """Atomically write JSON to target_path using a temporary file in the same directory."""
    parent_dir = os.path.dirname(target_path) or "."
    os.makedirs(parent_dir, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".tmp_profile_", suffix=".json", dir=parent_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=4)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, target_path)
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise


def _atomic_write_npy(target_path: str, array: np.ndarray) -> None:
    """Atomically write a numpy .npy file via an explicit binary file handle."""
    parent_dir = os.path.dirname(target_path) or "."
    os.makedirs(parent_dir, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".tmp_emb_", suffix=".npy", dir=parent_dir)
    try:
        with os.fdopen(fd, "wb") as f:
            np.save(f, array, allow_pickle=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, target_path)
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise


def _atomic_write_image(target_path: str, image_bgr: np.ndarray) -> None:
    """Atomically write an encoded JPEG portrait without leaking temporary files."""
    parent_dir = os.path.dirname(target_path) or "."
    os.makedirs(parent_dir, exist_ok=True)
    ok, buf = cv2.imencode(".jpg", image_bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
    if not ok:
        raise ValueError("Failed to encode student photograph to JPEG.")
    fd, tmp_path = tempfile.mkstemp(prefix=".tmp_photo_", suffix=".jpg", dir=parent_dir)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(buf.tobytes())
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, target_path)
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise


def _decode_and_extract_single_face(image_or_path) -> tuple[np.ndarray | None, np.ndarray | None, str]:
    """Load an image, enforce single-face detection, quality check, and 512-D validation."""
    if isinstance(image_or_path, str):
        if not image_or_path.strip() or not os.path.exists(image_or_path):
            return None, None, f"Image file not found: {image_or_path}"
        image = cv2.imread(image_or_path)
        if image is None:
            return None, None, f"Could not decode image at {image_or_path}."
    elif isinstance(image_or_path, np.ndarray):
        image = image_or_path
    else:
        return None, None, "Invalid image input. Expected file path or numpy array."

    try:
        faces = face_engine.detect_faces(image)
    except (ValueError, TypeError, FileNotFoundError, RuntimeError) as exc:
        return None, None, f"Enrollment failed: {exc}"

    if len(faces) == 0:
        return None, None, "Enrollment failed: No face detected in the image."
    if len(faces) > 1:
        return (
            None,
            None,
            f"Enrollment failed: Multiple faces ({len(faces)}) detected. Please provide an image with exactly one face.",
        )

    face = faces[0]
    quality_ok, quality_msg = face_engine.check_quality(image, face)
    if not quality_ok:
        return None, None, f"Quality warning: {quality_msg}"

    raw_embedding = getattr(face, "embedding", None)
    emb_valid, valid_emb, emb_reason = face_engine.validate_embedding(raw_embedding)
    if not emb_valid or valid_emb is None:
        return None, None, f"Enrollment failed: Invalid face embedding ({emb_reason})."

    return image, valid_emb, "OK"


def enroll_student(
    student_id: str,
    name: str,
    department: str,
    year: str,
    image_or_path,
    consent: str = "yes",
    duplicate_threshold: float = DUPLICATE_FACE_THRESHOLD,
    duplicate_margin: float = DUPLICATE_AMBIGUITY_MARGIN,
    roll_number: str = None,
    branch: str = None,
    academic_year: str = None,
    current_year: str = None,
    semester: str = None,
    section: str = None,
    email: str = None,
    phone: str = None,
    extra_images: list = None,
    actor_username: str = None,
    angle_images: dict = None,
    allow_partial_angles: bool = True,
) -> dict:
    """
    Enrolls a student with academic & biometric records safely and atomically:
    - Preserves legacy 6-argument signature compatibility while supporting extended college academic fields
      (roll_number, branch, academic_year, current_year, semester, section, email, phone, extra_images).
    - Prevents duplicate student_id and duplicate roll_number.
    - Enforces single-face quality and duplicate-face screening (combining multi-image normalized embeddings).
    - Writes DB, JSON, NPY, and authorized portrait atomically with full rollback on error.
    """
    # 0. Public Demo Mode Guard (read-only sandbox)
    demo_blocked = demo_write_guard("student biometric enrollment")
    if demo_blocked is not None:
        return demo_blocked

    # 1. Metadata & Consent Validation
    if student_id is None or not isinstance(student_id, str):
        student_id = "" if student_id is None else str(student_id)
    if name is None or not isinstance(name, str):
        name = "" if name is None else str(name)
    if department is None or not isinstance(department, str):
        department = "" if department is None else str(department)
    if year is None or not isinstance(year, str):
        year = "" if year is None else str(year)
    if consent is None:
        consent = ""

    student_id = student_id.strip()
    name = " ".join(name.strip().split())
    department = " ".join(department.strip().split())
    year = " ".join(year.strip().split())
    consent_norm = str(consent).strip().lower()

    roll_clean = " ".join(str(roll_number).strip().split()) if roll_number is not None and str(roll_number).strip() else None
    branch_clean = " ".join(str(branch).strip().split()) if branch is not None and str(branch).strip() else department
    acad_year_clean = " ".join(str(academic_year).strip().split()) if academic_year is not None and str(academic_year).strip() else None
    cur_year_clean = " ".join(str(current_year).strip().split()) if current_year is not None and str(current_year).strip() else year
    sem_clean = " ".join(str(semester).strip().split()) if semester is not None and str(semester).strip() else None
    sec_clean = " ".join(str(section).strip().split()) if section is not None and str(section).strip() else None
    email_clean = str(email).strip().lower() if email is not None and str(email).strip() else None
    phone_clean = str(phone).strip() if phone is not None and str(phone).strip() else None

    if not student_id:
        return {"success": False, "message": "Student ID cannot be empty."}
    if not STUDENT_ID_PATTERN.match(student_id):
        return {
            "success": False,
            "message": "Invalid Student ID format. Use 2-32 alphanumeric characters, hyphens, or underscores.",
        }
    if roll_clean is not None and not ROLL_NUMBER_PATTERN.match(roll_clean):
        return {"success": False, "message": "Invalid Roll Number format (2-32 chars, alphanumeric/_/-//)."}
    if not name or len(name) < 2 or len(name) > 120:
        return {"success": False, "message": "Student name must be between 2 and 120 characters."}
    if not department or len(department) > 64:
        return {"success": False, "message": "Department must be non-empty and at most 64 characters."}
    if not year or len(year) > 32:
        return {"success": False, "message": "Year cannot be empty or exceed 32 characters."}
    if email_clean is not None and not EMAIL_PATTERN.match(email_clean):
        return {"success": False, "message": "Invalid college email address format."}
    if phone_clean is not None and (len(phone_clean) < 7 or len(phone_clean) > 20):
        return {"success": False, "message": "Phone number must be between 7 and 20 characters."}
    if consent_norm not in ["yes", "y", "true"]:
        return {"success": False, "message": "Enrollment aborted: Student consent was not provided."}

    photo_dir = _resolve_photo_dir()
    profile_path = os.path.join(PROFILE_DIR, f"{student_id}.json")
    embedding_path = os.path.join(EMBEDDING_DIR, f"{student_id}.npy")
    angles_embedding_path = os.path.join(EMBEDDING_DIR, f"{student_id}_angles.npy")
    photo_path = os.path.join(photo_dir, f"{student_id}.jpg")

    # 2. Early Duplicate Student ID & Roll Number Check (DB + Filesystem)
    try:
        conn = _get_enrollment_db_connection()
        try:
            cur = conn.cursor()
            _ensure_students_table(cur)
            cur.execute(
                "SELECT student_id FROM students WHERE LOWER(student_id) = LOWER(?)",
                (student_id,),
            )
            existing_row = cur.fetchone()
            existing_roll_row = None
            if existing_row is None and roll_clean is not None:
                cur.execute(
                    "SELECT student_id, roll_number FROM student_academic_profiles WHERE LOWER(roll_number) = LOWER(?)",
                    (roll_clean,),
                )
                existing_roll_row = cur.fetchone()
        finally:
            conn.close()
    except sqlite3.Error as exc:
        return {"success": False, "message": f"Database error while verifying student ID: {exc}"}

    if existing_row is not None:
        return {
            "success": False,
            "duplicate_id": True,
            "message": f"Enrollment rejected: Student ID '{existing_row[0]}' is already registered.",
        }
    if existing_roll_row is not None:
        return {
            "success": False,
            "duplicate_id": True,
            "message": f"Enrollment rejected: Roll Number '{existing_roll_row[1]}' is already registered to '{existing_roll_row[0]}'.",
        }

    if os.path.exists(profile_path) or os.path.exists(embedding_path):
        return {
            "success": False,
            "duplicate_id": True,
            "message": f"Enrollment rejected: Existing enrollment artifacts already exist for Student ID '{student_id}'.",
        }

    # 3. Extract & validate primary + optional additional / multi-angle images
    primary_img, primary_emb, err_msg = _decode_and_extract_single_face(image_or_path)
    if primary_emb is None or primary_img is None:
        return {"success": False, "message": err_msg}

    primary_norm = face_engine.normalize_embedding(primary_emb)
    norm_embeddings = [primary_norm]
    accepted_angles = ["front"]
    sample_summary = [
        {"angle": "front", "accepted": True, "reason": "Accepted primary front sample", "similarity_to_primary": 1.0}
    ]

    if extra_images:
        for idx, extra_item in enumerate(extra_images, start=2):
            if extra_item is None:
                continue
            _, extra_emb, extra_err = _decode_and_extract_single_face(extra_item)
            if extra_emb is None:
                return {"success": False, "message": f"Additional image #{idx}: {extra_err}"}
            sim_self = face_engine.compute_similarity(primary_emb, extra_emb)
            if sim_self < DEFAULT_VERIFICATION_THRESHOLD:
                return {
                    "success": False,
                    "message": (
                        f"Additional image #{idx} does not match the primary portrait "
                        f"(similarity {sim_self:.4f} < {DEFAULT_VERIFICATION_THRESHOLD})."
                    ),
                }
            extra_norm = face_engine.normalize_embedding(extra_emb)
            norm_embeddings.append(extra_norm)
            accepted_angles.append(f"sample_{idx}")
            sample_summary.append({
                "angle": f"sample_{idx}",
                "accepted": True,
                "reason": "Accepted",
                "similarity_to_primary": round(float(sim_self), 4),
            })

    if angle_images and isinstance(angle_images, dict):
        for raw_label, angle_item in angle_images.items():
            if angle_item is None:
                continue
            label = str(raw_label).strip().lower() or "angle"
            if label == "front":
                continue
            _, ang_emb, ang_err = _decode_and_extract_single_face(angle_item)
            if ang_emb is None:
                sample_summary.append({"angle": label, "accepted": False, "reason": ang_err, "similarity_to_primary": None})
                if not allow_partial_angles:
                    return {"success": False, "message": f"Angle '{label}': {ang_err}", "sample_summary": sample_summary}
                continue
            sim_self = face_engine.compute_similarity(primary_emb, ang_emb)
            if sim_self < ANGLE_SELF_MIN_SIMILARITY:
                reason = f"Angle sample mismatch ({sim_self:.4f} < {ANGLE_SELF_MIN_SIMILARITY:.2f})"
                sample_summary.append({"angle": label, "accepted": False, "reason": reason, "similarity_to_primary": round(float(sim_self), 4)})
                if not allow_partial_angles:
                    return {"success": False, "message": f"Angle '{label}': {reason}", "sample_summary": sample_summary}
                continue
            ang_norm = face_engine.normalize_embedding(ang_emb)
            is_redundant = any(face_engine.compute_similarity(existing, ang_norm) >= 0.998 for existing in norm_embeddings)
            if is_redundant:
                sample_summary.append({
                    "angle": label,
                    "accepted": False,
                    "reason": "Duplicate of an already captured pose angle",
                    "similarity_to_primary": round(float(sim_self), 4),
                })
                continue
            norm_embeddings.append(ang_norm)
            accepted_angles.append(label)
            sample_summary.append({
                "angle": label,
                "accepted": True,
                "reason": "Accepted",
                "similarity_to_primary": round(float(sim_self), 4),
            })

    # Build deduplicated angle bank while keeping backward-compatible mean centroid in primary .npy
    dedup_bank = []
    for vec in norm_embeddings:
        if not any(face_engine.compute_similarity(kept, vec) >= 0.999 for kept in dedup_bank):
            dedup_bank.append(vec)
    angles_stack = np.stack(dedup_bank, axis=0).astype(np.float32)

    if len(norm_embeddings) == 1:
        final_emb = primary_emb
    else:
        avg_vec = np.mean(np.stack(norm_embeddings, axis=0), axis=0).astype(np.float32)
        final_emb = face_engine.normalize_embedding(avg_vec)
        if final_emb is None:
            return {"success": False, "message": "Enrollment failed: Could not combine multi-image embeddings."}

    # 4. Duplicate-Face Detection against existing enrolled students
    dup_check = check_duplicate_face(
        candidate_embedding=final_emb,
        exclude_student_id=student_id,
        threshold=duplicate_threshold,
        min_margin=duplicate_margin,
    )
    if dup_check["is_duplicate"]:
        return {
            "success": False,
            "duplicate_face": True,
            "manual_review_required": dup_check["manual_review_required"],
            "is_ambiguous": dup_check["is_ambiguous"],
            "matched_student": dup_check["matched_student"],
            "similarity_score": dup_check["best_score"],
            "score_margin": dup_check["score_margin"],
            "top_matches": dup_check["top_matches"],
            "message": dup_check["reason"],
        }

    # 5. Transactional DB Insert + Atomic File Persistence with Rollback
    created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    profile_data = {
        "student_id": student_id,
        "roll_number": roll_clean or student_id,
        "name": name,
        "full_name": name,
        "department": department,
        "branch": branch_clean,
        "academic_year": acad_year_clean,
        "year": year,
        "current_year": cur_year_clean,
        "semester": sem_clean,
        "section": sec_clean,
        "email": email_clean,
        "phone": phone_clean,
        "photo_path": photo_path,
        "consent_status": "yes",
        "account_status": "active",
        "image_count": len(norm_embeddings),
        "accepted_angles": accepted_angles,
        "sample_summary": sample_summary,
        "angles_embedding_path": angles_embedding_path,
        "enrolled_at": created_at,
    }

    os.makedirs(PROFILE_DIR, exist_ok=True)
    os.makedirs(EMBEDDING_DIR, exist_ok=True)
    os.makedirs(photo_dir, exist_ok=True)

    wrote_profile = False
    wrote_embedding = False
    wrote_angles = False
    wrote_photo = False
    conn = None

    try:
        conn = _get_enrollment_db_connection()
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.cursor()
        _ensure_students_table(cur)

        cur.execute(
            "SELECT student_id FROM students WHERE LOWER(student_id) = LOWER(?)",
            (student_id,),
        )
        if cur.fetchone() is not None:
            conn.rollback()
            return {
                "success": False,
                "duplicate_id": True,
                "message": f"Enrollment rejected: Student ID '{student_id}' is already registered.",
            }

        cur.execute("""
            INSERT INTO students (
                student_id, name, department, year, consent_status, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
        """, (student_id, name, department, year, "yes", created_at))

        cur.execute("""
            INSERT INTO student_academic_profiles (
                student_id, roll_number, full_name, department, branch,
                academic_year, current_year, semester, section,
                email, phone, photo_path, consent_status, account_status,
                created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            student_id, roll_clean, name, department, branch_clean,
            acad_year_clean, cur_year_clean, sem_clean, sec_clean,
            email_clean, phone_clean, photo_path, "yes", "active",
            created_at, created_at,
        ))
        _log_enrollment_audit(
            cur, "STUDENT_ENROLLED", student_id, actor_username or "admin",
            f"branch={branch_clean}, sem={sem_clean or ''}, sec={sec_clean or ''}, imgs={len(norm_embeddings)}"
        )

        _atomic_write_json(profile_path, profile_data)
        wrote_profile = True
        _atomic_write_npy(embedding_path, final_emb)
        wrote_embedding = True
        _atomic_write_npy(angles_embedding_path, angles_stack)
        wrote_angles = True
        _atomic_write_image(photo_path, primary_img)
        wrote_photo = True

        conn.commit()
    except sqlite3.IntegrityError:
        if conn is not None:
            try:
                conn.rollback()
            except sqlite3.Error:
                pass
        for flag, path in ((wrote_profile, profile_path), (wrote_embedding, embedding_path), (wrote_angles, angles_embedding_path), (wrote_photo, photo_path)):
            if flag and os.path.exists(path):
                try:
                    os.remove(path)
                except OSError:
                    pass
        return {
            "success": False,
            "duplicate_id": True,
            "message": f"Enrollment rejected: Student ID '{student_id}' or Roll Number already exists.",
        }
    except Exception as exc:
        if conn is not None:
            try:
                conn.rollback()
            except sqlite3.Error:
                pass
        for flag, path in ((wrote_profile, profile_path), (wrote_embedding, embedding_path), (wrote_angles, angles_embedding_path), (wrote_photo, photo_path)):
            if flag and os.path.exists(path):
                try:
                    os.remove(path)
                except OSError:
                    pass
        return {
            "success": False,
            "message": f"Enrollment failed during persistence and was rolled back: {exc}",
        }
    finally:
        if conn is not None:
            conn.close()

    return {
        "success": True,
        "message": f"Student {student_id} ({name}) successfully enrolled.",
        "student_id": student_id,
        "roll_number": roll_clean,
        "name": name,
        "department": department,
        "branch": branch_clean,
        "academic_year": acad_year_clean,
        "year": year,
        "semester": sem_clean,
        "section": sec_clean,
        "profile_path": profile_path,
        "embedding_path": embedding_path,
        "angles_embedding_path": angles_embedding_path,
        "photo_path": photo_path,
        "embedding_shape": final_emb.shape,
        "image_count": len(norm_embeddings),
        "accepted_angles": accepted_angles,
        "sample_summary": sample_summary,
    }


def update_student_details(
    student_id: str,
    name: str,
    department: str,
    year: str,
    roll_number: str = None,
    branch: str = None,
    academic_year: str = None,
    semester: str = None,
    section: str = None,
    email: str = None,
    phone: str = None,
    actor_username: str = None,
) -> dict:
    """Update profile and optional academic metadata for an existing enrolled student safely."""
    demo_blocked = demo_write_guard("student profile update")
    if demo_blocked is not None:
        return demo_blocked
    sid = str(student_id or "").strip()
    name_clean = " ".join(str(name or "").strip().split())
    dept_clean = " ".join(str(department or "").strip().split())
    year_clean = " ".join(str(year or "").strip().split())

    if not sid or not STUDENT_ID_PATTERN.match(sid):
        return {"success": False, "message": "Invalid Student ID."}
    if not name_clean or len(name_clean) < 2 or len(name_clean) > 120:
        return {"success": False, "message": "Student name must be between 2 and 120 characters."}
    if not dept_clean or len(dept_clean) > 64:
        return {"success": False, "message": "Department must be non-empty and at most 64 characters."}
    if not year_clean or len(year_clean) > 32:
        return {"success": False, "message": "Year cannot be empty or exceed 32 characters."}

    roll_clean = " ".join(str(roll_number).strip().split()) if roll_number is not None and str(roll_number).strip() else None
    if roll_clean is not None and not ROLL_NUMBER_PATTERN.match(roll_clean):
        return {"success": False, "message": "Invalid Roll Number format."}
    email_clean = str(email).strip().lower() if email is not None and str(email).strip() else None
    if email_clean is not None and not EMAIL_PATTERN.match(email_clean):
        return {"success": False, "message": "Invalid email address format."}

    now_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn = None
    try:
        conn = _get_enrollment_db_connection()
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.cursor()
        _ensure_students_table(cur)
        cur.execute(
            "SELECT consent_status, created_at FROM students WHERE student_id = ?",
            (sid,),
        )
        row = cur.fetchone()
        if row is None:
            conn.rollback()
            return {"success": False, "message": f"Student '{sid}' not found."}

        cur.execute(
            """
            UPDATE students
            SET name = ?, department = ?, year = ?
            WHERE student_id = ?
            """,
            (name_clean, dept_clean, year_clean, sid),
        )
        cur.execute("SELECT student_id, roll_number, branch, academic_year, semester, section, email, phone, photo_path FROM student_academic_profiles WHERE student_id = ?", (sid,))
        ext = cur.fetchone()
        if ext is None:
            cur.execute("""
                INSERT INTO student_academic_profiles (
                    student_id, roll_number, full_name, department, branch,
                    academic_year, current_year, semester, section, email, phone,
                    photo_path, consent_status, account_status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                sid, roll_clean, name_clean, dept_clean, branch or dept_clean,
                academic_year, year_clean, semester, section, email_clean, phone,
                None, row[0], "inactive" if row[0] == "inactive" else "active", row[1], now_ts,
            ))
        else:
            cur.execute("""
                UPDATE student_academic_profiles
                SET full_name = ?,
                    department = ?,
                    current_year = ?,
                    roll_number = COALESCE(?, roll_number),
                    branch = COALESCE(?, branch),
                    academic_year = COALESCE(?, academic_year),
                    semester = COALESCE(?, semester),
                    section = COALESCE(?, section),
                    email = COALESCE(?, email),
                    phone = COALESCE(?, phone),
                    updated_at = ?
                WHERE student_id = ?
            """, (
                name_clean, dept_clean, year_clean,
                roll_clean,
                " ".join(branch.strip().split()) if branch and branch.strip() else None,
                " ".join(academic_year.strip().split()) if academic_year and academic_year.strip() else None,
                " ".join(semester.strip().split()) if semester and semester.strip() else None,
                " ".join(section.strip().split()) if section and section.strip() else None,
                email_clean,
                phone.strip() if phone and phone.strip() else None,
                now_ts, sid,
            ))
        _log_enrollment_audit(cur, "STUDENT_UPDATED", sid, actor_username or "admin", f"dept={dept_clean}, year={year_clean}")
        conn.commit()
    except sqlite3.IntegrityError:
        if conn is not None:
            try:
                conn.rollback()
            except sqlite3.Error:
                pass
        return {"success": False, "message": "Update rejected: Roll Number already belongs to another student."}
    except sqlite3.Error as exc:
        if conn is not None:
            try:
                conn.rollback()
            except sqlite3.Error:
                pass
        return {"success": False, "message": f"Database error updating student: {exc}"}
    finally:
        if conn is not None:
            conn.close()

    # Keep JSON metadata synchronized if present
    profile_path = os.path.join(PROFILE_DIR, f"{sid}.json")
    if os.path.exists(profile_path):
        try:
            with open(profile_path, "r", encoding="utf-8") as f:
                prof = json.load(f)
            prof["name"] = name_clean
            prof["full_name"] = name_clean
            prof["department"] = dept_clean
            prof["year"] = year_clean
            prof["current_year"] = year_clean
            if roll_clean:
                prof["roll_number"] = roll_clean
            if branch:
                prof["branch"] = branch
            if academic_year:
                prof["academic_year"] = academic_year
            if semester:
                prof["semester"] = semester
            if section:
                prof["section"] = section
            if email_clean:
                prof["email"] = email_clean
            if phone:
                prof["phone"] = phone
            prof["updated_at"] = now_ts
            _atomic_write_json(profile_path, prof)
        except Exception:
            pass

    return {"success": True, "message": f"Updated profile for {sid} ({name_clean})."}


def set_student_active_status(student_id: str, active: bool) -> dict:
    """
    Activate ('yes') or deactivate ('inactive') a student's biometric verification status.
    Preserves historical attendance records and avoids destructive deletion.
    """
    demo_blocked = demo_write_guard("student status change")
    if demo_blocked is not None:
        return demo_blocked
    sid = str(student_id or "").strip()
    if not sid:
        return {"success": False, "message": "Student ID is required."}

    new_status = "yes" if active else "inactive"
    conn = None
    try:
        conn = _get_enrollment_db_connection()
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.cursor()
        _ensure_students_table(cur)
        cur.execute("SELECT name FROM students WHERE student_id = ?", (sid,))
        row = cur.fetchone()
        if row is None:
            conn.rollback()
            return {"success": False, "message": f"Student '{sid}' not found."}

        cur.execute(
            "UPDATE students SET consent_status = ? WHERE student_id = ?",
            (new_status, sid),
        )
        cur.execute(
            "UPDATE student_academic_profiles SET consent_status = ?, account_status = ?, updated_at = ? WHERE student_id = ?",
            (new_status, "active" if active else "inactive", datetime.now().strftime("%Y-%m-%d %H:%M:%S"), sid),
        )
        _log_enrollment_audit(cur, "STUDENT_STATUS_CHANGED", sid, "admin", f"consent_status={new_status}")
        conn.commit()
    except sqlite3.Error as exc:
        if conn is not None:
            try:
                conn.rollback()
            except sqlite3.Error:
                pass
        return {"success": False, "message": f"Database error updating student status: {exc}"}
    finally:
        if conn is not None:
            conn.close()

    profile_path = os.path.join(PROFILE_DIR, f"{sid}.json")
    if os.path.exists(profile_path):
        try:
            with open(profile_path, "r", encoding="utf-8") as f:
                prof = json.load(f)
            prof["consent_status"] = new_status
            prof["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            _atomic_write_json(profile_path, prof)
        except Exception:
            pass

    state_label = "activated" if active else "deactivated"
    return {"success": True, "message": f"Student '{sid}' {state_label} (consent_status='{new_status}')."}


def delete_student(student_id: str) -> dict:
    """
    Delete a student only when no attendance history exists.
    Deactivate first, remove artifacts, then delete the database record.
    Failed cleanup leaves the student inactive for safe retry.
    """
    demo_blocked = demo_write_guard("student deletion")
    if demo_blocked is not None:
        return demo_blocked

    sid = str(student_id or "").strip()
    if not sid or not STUDENT_ID_PATTERN.match(sid):
        return {"success": False, "message": "Invalid Student ID."}

    conn = None
    try:
        conn = _get_enrollment_db_connection()
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.cursor()
        _ensure_students_table(cur)

        cur.execute("SELECT student_id FROM students WHERE student_id = ?", (sid,))
        if cur.fetchone() is None:
            conn.rollback()
            return {"success": False, "message": f"Student '{sid}' not found."}

        cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='attendance'"
        )
        if cur.fetchone() is not None:
            cur.execute("SELECT COUNT(*) FROM attendance WHERE student_id = ?", (sid,))
            att_count = cur.fetchone()[0]
            if att_count > 0:
                conn.rollback()
                return {
                    "success": False,
                    "message": (
                        f"Cannot delete '{sid}': {att_count} historical attendance record(s) exist. "
                        "Use Deactivate instead to preserve audit integrity."
                    ),
                }

        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cur.execute(
            "UPDATE students SET consent_status = 'inactive' WHERE student_id = ?",
            (sid,),
        )
        cur.execute(
            """
            UPDATE student_academic_profiles
            SET consent_status = 'inactive',
                account_status = 'inactive',
                photo_path = NULL,
                updated_at = ?
            WHERE student_id = ?
            """,
            (now, sid),
        )
        conn.commit()

    except sqlite3.Error as exc:
        if conn is not None:
            try:
                conn.rollback()
            except sqlite3.Error:
                pass
        return {"success": False, "message": f"Database error preparing student deletion: {exc}"}
    finally:
        if conn is not None:
            conn.close()

    artifacts = (
        os.path.join(PROFILE_DIR, f"{sid}.json"),
        os.path.join(EMBEDDING_DIR, f"{sid}.npy"),
        os.path.join(EMBEDDING_DIR, f"{sid}_angles.npy"),
        os.path.join(_resolve_photo_dir(), f"{sid}.jpg"),
    )

    failed_files = []
    for artifact in artifacts:
        if os.path.lexists(artifact):
            try:
                os.remove(artifact)
            except OSError as exc:
                failed_files.append(f"{os.path.basename(artifact)}: {exc}")

    if failed_files:
        return {
            "success": False,
            "student_id": sid,
            "failed_files": failed_files,
            "message": (
                f"Student '{sid}' was deactivated, but some files could not be removed. "
                "The database record was retained safely. Retry cleanup after resolving file permissions."
            ),
        }

    conn = None
    try:
        conn = _get_enrollment_db_connection()
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.cursor()

        cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='attendance'"
        )
        if cur.fetchone() is not None:
            cur.execute("SELECT COUNT(*) FROM attendance WHERE student_id = ?", (sid,))
            if cur.fetchone()[0] > 0:
                conn.rollback()
                return {
                    "success": False,
                    "message": (
                        f"Student '{sid}' was deactivated and files were removed, "
                        "but attendance history now exists. Database record retained."
                    ),
                }

        cur.execute("DELETE FROM students WHERE student_id = ?", (sid,))
        conn.commit()

    except sqlite3.Error as exc:
        if conn is not None:
            try:
                conn.rollback()
            except sqlite3.Error:
                pass
        return {
            "success": False,
            "message": f"Student artifacts were removed, but database deletion failed: {exc}",
        }
    finally:
        if conn is not None:
            conn.close()

    return {"success": True, "message": f"Student '{sid}' and biometric artifacts deleted."}

def delete_student_biometrics(student_id: str, actor_username: str = None) -> dict:
    """
    Withdraw biometric consent and remove biometric files.
    A cleanup failure leaves the student inactive and reports remaining files.
    """
    demo_blocked = demo_write_guard("biometric template deletion")
    if demo_blocked is not None:
        return demo_blocked

    sid = str(student_id or "").strip()
    if not sid or not STUDENT_ID_PATTERN.match(sid):
        return {"success": False, "message": "Invalid Student ID."}

    conn = None
    try:
        conn = _get_enrollment_db_connection()
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.cursor()
        _ensure_students_table(cur)

        cur.execute("SELECT student_id FROM students WHERE student_id = ?", (sid,))
        if cur.fetchone() is None:
            conn.rollback()
            return {"success": False, "message": f"Student '{sid}' not found."}

        cur.execute(
            "UPDATE students SET consent_status = 'inactive' WHERE student_id = ?",
            (sid,),
        )
        cur.execute(
            """
            UPDATE student_academic_profiles
            SET consent_status = 'inactive',
                account_status = 'biometric_removed',
                photo_path = NULL,
                updated_at = ?
            WHERE student_id = ?
            """,
            (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), sid),
        )
        _log_enrollment_audit(
            cur, "BIOMETRICS_DELETED", sid, actor_username or "admin", "retention_cleanup"
        )
        conn.commit()

    except sqlite3.Error as exc:
        if conn is not None:
            try:
                conn.rollback()
            except sqlite3.Error:
                pass
        return {"success": False, "message": f"Database error removing biometrics: {exc}"}
    finally:
        if conn is not None:
            conn.close()

    removed = []
    failed_files = []

    for path in (
        os.path.join(EMBEDDING_DIR, f"{sid}.npy"),
        os.path.join(EMBEDDING_DIR, f"{sid}_angles.npy"),
        os.path.join(_resolve_photo_dir(), f"{sid}.jpg"),
    ):
        if os.path.lexists(path):
            try:
                os.remove(path)
                removed.append(os.path.basename(path))
            except OSError as exc:
                failed_files.append(f"{os.path.basename(path)}: {exc}")

    if failed_files:
        return {
            "success": False,
            "student_id": sid,
            "removed_files": removed,
            "failed_files": failed_files,
            "message": (
                f"Student '{sid}' is inactive and biometric matching is disabled, "
                "but some biometric files remain. Resolve file permissions and retry cleanup."
            ),
        }

    return {
        "success": True,
        "student_id": sid,
        "removed_files": removed,
        "failed_files": [],
        "message": f"Biometric embedding and photo removed for '{sid}'; attendance history preserved.",
    }

def get_student_directory(
    department: str = None,
    branch: str = None,
    current_year: str = None,
    semester: str = None,
    section: str = None,
    status: str = None,
    search: str = None,
) -> list[dict]:
    """Return joined student + academic profile records with optional filters."""
    if not os.path.exists(DATABASE_PATH):
        return []
    conn = _get_enrollment_db_connection()
    try:
        cur = conn.cursor()
        _ensure_students_table(cur)
        clauses = []
        params = []
        if department and department != "All":
            clauses.append("s.department = ?")
            params.append(department)
        if branch and branch != "All":
            clauses.append("COALESCE(p.branch, s.department) = ?")
            params.append(branch)
        if current_year and current_year != "All":
            clauses.append("COALESCE(p.current_year, s.year) = ?")
            params.append(current_year)
        if semester and semester != "All":
            clauses.append("COALESCE(p.semester, '') = ?")
            params.append(semester)
        if section and section != "All":
            clauses.append("COALESCE(p.section, '') = ?")
            params.append(section)
        if status and status != "All":
            clauses.append("s.consent_status = ?")
            params.append(status)
        if search and search.strip():
            kw = f"%{search.strip()}%"
            clauses.append("(s.student_id LIKE ? OR s.name LIKE ? OR COALESCE(p.roll_number, '') LIKE ?)")
            params.extend([kw, kw, kw])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        cur.execute(
            f"""
            SELECT
                s.student_id,
                COALESCE(p.roll_number, s.student_id) AS roll_number,
                s.name,
                s.department,
                COALESCE(p.branch, s.department) AS branch,
                COALESCE(p.academic_year, '') AS academic_year,
                COALESCE(p.current_year, s.year) AS current_year,
                COALESCE(p.semester, '') AS semester,
                COALESCE(p.section, '') AS section,
                COALESCE(p.email, '') AS email,
                COALESCE(p.phone, '') AS phone,
                COALESCE(p.photo_path, '') AS photo_path,
                s.consent_status,
                COALESCE(p.account_status, CASE WHEN s.consent_status='inactive' THEN 'inactive' ELSE 'active' END) AS account_status,
                s.created_at
            FROM students s
            LEFT JOIN student_academic_profiles p ON s.student_id = p.student_id
            {where_sql}
            ORDER BY s.student_id ASC
            """,
            params,
        )
        rows = cur.fetchall()
        return [
            {
                "student_id": r[0],
                "roll_number": r[1],
                "name": r[2],
                "department": r[3],
                "branch": r[4],
                "academic_year": r[5],
                "current_year": r[6],
                "semester": r[7],
                "section": r[8],
                "email": r[9],
                "phone": r[10],
                "photo_path": r[11],
                "consent_status": r[12],
                "account_status": r[13],
                "created_at": r[14],
            }
            for r in rows
        ]
    finally:
        conn.close()


def capture_from_webcam():
    """Captures a single frame from the default webcam."""
    cap = cv2.VideoCapture(0)
    if not cap.isOpened():
        print("ERROR: Could not access webcam.")
        return None

    print("\n[Webcam] Position your face in front of the camera.")
    print("[Webcam] Press SPACEBAR to capture photo, or ESC to cancel.")

    captured_frame = None
    while True:
        ret, frame = cap.read()
        if not ret:
            break

        # Display preview overlay
        display_frame = frame.copy()
        cv2.putText(
            display_frame, "Press SPACE to Capture | ESC to Cancel",
            (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2
        )
        cv2.imshow("Student Face Capture", display_frame)

        key = cv2.waitKey(1) & 0xFF
        if key == 32:  # SPACE
            captured_frame = frame
            break
        elif key == 27:  # ESC
            print("Capture cancelled by user.")
            break

    cap.release()
    cv2.destroyAllWindows()
    return captured_frame


def enroll_cli():
    """Interactive CLI enrollment wizard."""
    print("\n========================================")
    print("STUDENT FACE ENROLLMENT WIZARD")
    print("========================================")

    student_id = input("Enter Student ID: ").strip()
    name = input("Enter Student Name: ").strip()
    department = input("Enter Department: ").strip()
    year = input("Enter Year: ").strip()
    consent = input("Has student provided consent? (yes/no): ").strip().lower()

    if consent != "yes":
        print("Enrollment cancelled: Consent is mandatory.")
        return

    print("\nSelect Image Source:")
    print("1. Image file path")
    print("2. Capture via live webcam")
    choice = input("Enter choice (1 or 2): ").strip()

    if choice == "1":
        img_path = input("Enter full or relative image file path: ").strip()
        result = enroll_student(student_id, name, department, year, img_path, consent)
    elif choice == "2":
        frame = capture_from_webcam()
        if frame is None:
            print("No photo captured. Enrollment aborted.")
            return
        result = enroll_student(student_id, name, department, year, frame, consent)
    else:
        print("Invalid option selected.")
        return

    print("\n----------------------------------------")
    if result["success"]:
        print("SUCCESS:", result["message"])
        print("Profile saved:", result["profile_path"])
        print("Embedding saved:", result["embedding_path"])
    else:
        print("FAILED:", result["message"])
    print("========================================")


if __name__ == "__main__":
    enroll_cli()
