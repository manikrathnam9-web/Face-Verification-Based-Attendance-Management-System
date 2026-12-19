import os
import sqlite3
import numpy as np
import cv2

from app.face_engine import face_engine, DEFAULT_VERIFICATION_THRESHOLD
from app.attendance import record_attendance
from app.runtime_config import get_data_dir, get_database_path

DATABASE_PATH = get_database_path()
EMBEDDINGS_DIR = get_data_dir("embeddings")


def get_student_record(student_id: str):
    """Retrieve student profile from database."""
    if not student_id or not str(student_id).strip() or not os.path.exists(DATABASE_PATH):
        return None

    conn = None
    try:
        conn = sqlite3.connect(DATABASE_PATH, timeout=10.0)
        conn.execute("PRAGMA foreign_keys = ON")
        cur = conn.cursor()
        cur.execute("""
            SELECT student_id, name, department, year, consent_status
            FROM students
            WHERE student_id = ?
        """, (str(student_id).strip(),))
        return cur.fetchone()
    except sqlite3.Error:
        return None
    finally:
        if conn is not None:
            conn.close()


def verify_student(
    student_id: str,
    image_or_path,
    record_on_verify: bool = True,
    threshold: float = DEFAULT_VERIFICATION_THRESHOLD,
    quality_check: bool = True
) -> dict:
    """
    1:1 Face Verification:
    Compares the face in image_or_path against the enrolled template of claimed student_id.
    Validates student ID, consent, enrolled embedding, single-face detection, image quality,
    and query embedding before computing cosine similarity.
    Logs attendance automatically if verified and record_on_verify=True.
    """
    if student_id is None or not str(student_id).strip():
        return {
            "verified": False,
            "status": "REJECTED",
            "message": "Student ID cannot be empty.",
            "similarity_score": 0.0,
            "threshold": threshold
        }

    student_id = str(student_id).strip()

    try:
        thresh_val = float(threshold)
        if not np.isfinite(thresh_val):
            thresh_val = DEFAULT_VERIFICATION_THRESHOLD
    except (TypeError, ValueError):
        thresh_val = DEFAULT_VERIFICATION_THRESHOLD

    # 1. Fetch student info
    student = get_student_record(student_id)
    if student is None:
        return {
            "verified": False,
            "status": "REJECTED",
            "message": f"Student ID '{student_id}' not found in registry.",
            "similarity_score": 0.0,
            "threshold": thresh_val
        }

    s_id, s_name, s_dept, s_year, s_consent = student
    if str(s_consent).lower() != "yes":
        return {
            "verified": False,
            "status": "REJECTED",
            "message": f"Student '{student_id}' does not have valid consent.",
            "similarity_score": 0.0,
            "threshold": thresh_val
        }

    # 2. Load and validate enrolled embedding file
    enrolled_emb_path = os.path.join(EMBEDDINGS_DIR, f"{student_id}.npy")
    if not os.path.exists(enrolled_emb_path):
        return {
            "verified": False,
            "status": "REJECTED",
            "message": f"Enrolled embedding file missing for {student_id}.",
            "similarity_score": 0.0,
            "threshold": thresh_val
        }

    try:
        enrolled_embedding = np.load(enrolled_emb_path, allow_pickle=False)
    except Exception as exc:
        return {
            "verified": False,
            "status": "REJECTED",
            "message": f"Failed to load enrolled embedding for {student_id}: {exc}",
            "similarity_score": 0.0,
            "threshold": thresh_val
        }

    valid_enrolled, valid_enrolled_emb, emb_reason = face_engine.validate_embedding(enrolled_embedding)
    if not valid_enrolled or valid_enrolled_emb is None:
        return {
            "verified": False,
            "status": "REJECTED",
            "message": f"Corrupted enrolled embedding for {student_id}: {emb_reason}",
            "similarity_score": 0.0,
            "threshold": thresh_val
        }

    # 3. Decode query image and detect faces safely
    if isinstance(image_or_path, str):
        if not image_or_path.strip() or not os.path.exists(image_or_path):
            return {
                "verified": False,
                "status": "REJECTED",
                "message": f"Verification image not found: {image_or_path}",
                "similarity_score": 0.0,
                "threshold": thresh_val
            }
        image = cv2.imread(image_or_path)
        if image is None:
            return {
                "verified": False,
                "status": "REJECTED",
                "message": f"Could not decode verification image: {image_or_path}",
                "similarity_score": 0.0,
                "threshold": thresh_val
            }
    elif isinstance(image_or_path, np.ndarray):
        image = image_or_path
    else:
        return {
            "verified": False,
            "status": "REJECTED",
            "message": "Invalid verification image format.",
            "similarity_score": 0.0,
            "threshold": thresh_val
        }

    try:
        faces = face_engine.detect_faces(image)
    except (ValueError, TypeError, FileNotFoundError, RuntimeError) as exc:
        return {
            "verified": False,
            "status": "REJECTED",
            "message": f"Verification face detection error: {exc}",
            "similarity_score": 0.0,
            "threshold": thresh_val
        }

    if len(faces) == 0:
        return {
            "verified": False,
            "status": "REJECTED",
            "message": "No face detected in verification image.",
            "similarity_score": 0.0,
            "threshold": thresh_val
        }

    if len(faces) > 1:
        return {
            "verified": False,
            "status": "REJECTED",
            "message": f"Multiple faces ({len(faces)}) detected. Please provide an image with exactly one face for 1:1 verification.",
            "similarity_score": 0.0,
            "threshold": thresh_val
        }

    face = faces[0]

    if quality_check:
        q_ok, q_msg = face_engine.check_quality(image, face)
        if not q_ok:
            return {
                "verified": False,
                "status": "REJECTED",
                "message": f"Quality check failed: {q_msg}",
                "similarity_score": 0.0,
                "threshold": thresh_val
            }

    query_embedding = getattr(face, "embedding", None)
    valid_query, valid_query_emb, q_reason = face_engine.validate_embedding(query_embedding)
    if not valid_query or valid_query_emb is None:
        return {
            "verified": False,
            "status": "REJECTED",
            "message": f"Invalid query face embedding: {q_reason}",
            "similarity_score": 0.0,
            "threshold": thresh_val
        }

    # 4. Cosine similarity verification
    verify_res = face_engine.verify_1_to_1(valid_query_emb, valid_enrolled_emb, threshold=thresh_val)
    similarity = verify_res["similarity"]
    is_verified = verify_res["verified"]
    status_str = verify_res["status"]

    attendance_result = None
    if is_verified and record_on_verify:
        attendance_result = record_attendance(
            student_id=s_id,
            name=s_name,
            department=s_dept,
            similarity_score=similarity,
            verification_status=status_str
        )

    return {
        "verified": is_verified,
        "status": status_str,
        "student_id": s_id,
        "name": s_name,
        "department": s_dept,
        "year": s_year,
        "similarity_score": round(similarity, 4),
        "threshold": thresh_val,
        "attendance_record": attendance_result,
        "message": f"Face {status_str} with similarity score {similarity:.4f} (Threshold: {thresh_val})."
    }


def verify_cli():
    """Interactive CLI verification tool."""
    print("\n========================================")
    print("1:1 FACE VERIFICATION")
    print("========================================")

    student_id = input("Enter Student ID to verify (e.g. DS001): ").strip()
    if not student_id:
        student_id = "DS001"
        print(f"Using default student ID: {student_id}")

    default_image = "data/test_images/test_same_person.jpeg"
    print(f"Enter image path (leave blank for default '{default_image}'): ")
    image_path = input().strip()
    if not image_path:
        image_path = default_image

    result = verify_student(student_id, image_path, record_on_verify=True)

    print("\n----------------------------------------")
    print("Verification Result:", result["status"])
    print("Student ID:        ", result.get("student_id", student_id))
    print("Name:              ", result.get("name", "Unknown"))
    print("Department:        ", result.get("department", "Unknown"))
    print("Similarity Score:  ", result["similarity_score"])
    print("Threshold:         ", result["threshold"])
    print("Message:           ", result["message"])

    if result.get("attendance_record"):
        rec = result["attendance_record"]
        print("Attendance:        ", rec.get("status", "N/A"), f"({rec.get('message', '')})")
    print("========================================")


if __name__ == "__main__":
    verify_cli()