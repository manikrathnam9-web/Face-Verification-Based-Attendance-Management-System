# System Architecture & Technical Specification
## Face Verification-Based Smart Attendance System

---

## 1. High-Level Architecture

The application is organized into five cohesive layers:

1. **Input & Acquisition Layer**: OpenCV `VideoCapture` (live webcam stream), Streamlit `st.camera_input` snapshots, and validated image file uploads (`jpg`/`jpeg`/`png`).
2. **Biometric Inference Layer (`app/face_engine.py`)**: Thread-safe singleton wrapping InsightFace `buffalo_l` (`det_10g.onnx` RetinaFace detector + `w600k_r50.onnx` ArcFace ResNet-50 recognizer) pinned strictly to `CPUExecutionProvider`.
3. **Domain & Workflow Layer (`app/enrollment.py`, `app/verification.py`, `app/attendance_runner.py`)**:
   - Single-face enforcement, image quality filtering (`det_score >= 0.60`, `>= 50x50 px`, Laplacian variance `>= 30.0`), and `512`-D finite non-zero embedding validation.
   - Duplicate-face collision screening during enrollment (`0.58` threshold, `0.05` margin).
   - Consecutive-frame stabilization (`LiveAttendanceTracker`, default `N = 3` consistent frames).
4. **Persistence & Analytics Layer (`app/attendance.py`, `database/attendance_queries.py`, `database/punctuality.py`)**:
   - SQLite `database/attendance.db` with foreign-key enforcement, partial unique index for daily `VERIFIED` attendance, and `BEGIN IMMEDIATE` transaction isolation.
   - Configurable punctuality cutoffs (`ATTENDANCE_START_TIME`, `ON_TIME_CUTOFF_TIME`, `LATE_CUTOFF_TIME`), daily/monthly/student/absentee/department analytics, and CSV export.
5. **Security, RBAC & Presentation Layer (`app/auth.py`, `app/dashboard.py`, `main.py`, `run_https.py`, `nginx/nginx.conf`)**:
   - PBKDF2-HMAC-SHA256 authentication (`100,000` iterations), login rate limiting, session token regeneration, inactivity timeout, security audit logging, and 4-role RBAC (`admin`, `faculty`, `student`, `kiosk`).

---

## 2. Component Responsibilities

| Module | Responsibility |
| :--- | :--- |
| `app/face_engine.py` | Singleton model loading, CPU provider validation, quality filtering, embedding validation/normalization, cosine similarity, 1:1 & 1:N matching, OpenCV HUD rendering. |
| `app/enrollment.py` | Metadata & consent validation, duplicate ID check, duplicate-face screening, atomic `.json`/`.npy` persistence with DB rollback, profile update, deactivation, safe delete. |
| `app/verification.py` | 1:1 claimed-identity verification with consent, single-face, quality, and embedding checks. |
| `app/attendance.py` | Schema initialization, legacy DB migration, online SQLite backup, atomic `VERIFIED`-only attendance recording. |
| `app/attendance_runner.py` | `LiveAttendanceTracker` consecutive-frame stabilization, single-frame deduplication, image batch evaluation, OpenCV live kiosk loop. |
| `app/auth.py` | Env-only bootstrap credentials, PBKDF2 password hashing, RBAC permission matrix, login lockout, user CRUD, `auth_audit_logs`, Streamlit login UI. |
| `app/dashboard.py` | Role-gated Streamlit UI: Overview, Live Attendance & Verification, Student & User Management, Attendance History, Punctuality Analytics, Student Portal, System Info. |
| `database/punctuality.py` | Configurable cutoff parsing (`get_punctuality_config`) and `ON TIME` / `LATE` / `VERY LATE` classification. |
| `database/attendance_queries.py` | Daily, monthly, student-wise, department-wise, absentee, backend-scoped student portal queries, and CSV export. |

---

## 3. Data Flows

### 3.1 Student Face Enrollment Flow
```text
Input (ID, Name, Dept, Year, Portrait, Consent)
  -> Validate metadata & ID regex (^[A-Za-z0-9_-]{2,32}$) + consent == 'yes'
  -> Check duplicate student_id in SQLite (LOWER(student_id)) & disk artifacts
  -> Detect faces -> require len(faces) == 1
  -> check_quality(image, face) & validate_embedding(512-D finite non-zero)
  -> check_duplicate_face() against all valid existing .npy templates (t=0.58, m=0.05)
     -> If best_score >= 0.58: REJECT & flag manual_review_required=True
  -> BEGIN IMMEDIATE:
       INSERT INTO students (...)
       Atomic write .json profile + .npy embedding (allow_pickle=False, fsync + os.replace)
     COMMIT (or rollback DB + delete staged files on any failure)
```

### 3.2 Face Verification & Attendance Recording Flow
```text
Frame / Portrait
  -> Validate image (H, W, 3) uint8
  -> RetinaFace detect_faces() -> ArcFace 512-D embedding -> validate_embedding()
  -> 1:1 (verify_student): single face + quality check + cosine similarity >= 0.58
  -> 1:N (identify_1_to_n):
       score >= 0.58 AND (best - second) >= 0.05 -> VERIFIED
       score >= 0.58 AND margin < 0.05          -> UNCERTAIN (rejected, 0 DB writes)
       score < 0.58                             -> REJECTED (0 DB writes)
  -> LiveAttendanceTracker: require N consecutive frames for same student_id
       Reset count if face leaves frame, becomes UNCERTAIN/REJECTED, or frame invalid
  -> record_attendance():
       Reject non-VERIFIED status -> BEGIN IMMEDIATE -> FK check + duplicate check
       -> INSERT INTO attendance -> uq_attendance_verified_student_date guard -> COMMIT
```

---

## 4. Security Boundaries

- **Authentication Gateway**: Unauthenticated sessions are stopped at `app/dashboard.py` before any institutional tables are queried.
- **Role-Based Query Isolation**: Student accounts can only query `get_scoped_student_portal_data()` for their `linked_student_id`; cross-student queries raise `PermissionError`.
- **Admin-Only User Governance**: `create_user_account`, `update_user_details`, `set_user_active`, `update_user_password`, `delete_user`, and `get_auth_audit_logs` enforce `has_permission(actor_role, "manage_users")` at the backend layer.
- **Biometric & Secret Hygiene**: Passwords, salts, session tokens, and raw 512-D embeddings are never returned in API/function responses, UI tables, CSV exports, or logs; `.gitignore` and `.dockerignore` exclude `.env`, `certs/*.pem`, `certs/*.key`, `database/*.db`, and `data/embeddings/*.npy`.
