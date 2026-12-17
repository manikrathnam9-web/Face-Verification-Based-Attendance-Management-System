# System Architecture — Smart Classroom Attendance Platform

## 1. Architectural Overview
The Smart Classroom Attendance Platform extends the existing Face Verification-Based Smart Attendance System into a multi-classroom, session-driven, role-isolated automation architecture while preserving InsightFace `buffalo_l` CPU execution, SQLite transaction safety, and Nginx TLS reverse proxying.

## 2. Core Modules
- **`app/face_engine.py`**: Thread-safe singleton (`CPUExecutionProvider`) loading RetinaFace (`det_10g.onnx`) and ArcFace ResNet-50 (`w600k_r50.onnx`, `512`-D normalized embeddings), cosine similarity (`t = 0.58`), and ambiguity margin (`m = 0.05`).
- **`app/enrollment.py`**: Validates student IDs, roll numbers, academic fields, informed consent, single-face quality, optional multi-image averaging, duplicate-face screening, atomic `.json`/`.npy`/`.jpg` writes, and biometric retention removal.
- **`app/academic_manager.py`**: CRUD and isolation helpers for Departments, Branches, Academic Years, Semesters, Sections, Subjects, Faculty profiles/assignments, and Classrooms.
- **`app/camera_manager.py`**: Authorized USB, IP, and RTSP camera configuration, secret-separated credential resolution (`os.getenv`), log redaction, exponential-backoff reconnect, and health diagnostics.
- **`app/session_manager.py`**: Conflict-checked weekly `timetable_slots`, `attendance_sessions` lifecycle (`ACTIVE` -> `CLOSED`), `recognition_events` queue (`UNCERTAIN`), mandatory-reason `attendance_corrections`, and session-close absent finalization.
- **`app/attendance_runner.py` & `app/camera_worker.py`**: Cohort-scoped `LiveAttendanceTracker` (multi-face detection, independent 1:N matching, 3-frame stabilization, single-frame dedup) driven by non-blocking background `ClassroomCameraWorker` threads with configurable frame sampling.
- **`app/attendance.py`, `database/academic_schema.py`, `database/attendance_queries.py`, `database/punctuality.py`**: `19`-table foreign-key SQLite schema, dual partial unique indexes, subject/faculty/classroom/section analytics, and sanitized CSV exports.
- **`app/auth.py`, `app/classroom_ui.py`, `app/dashboard.py`**: 4-role RBAC (`admin`, `faculty`, `student`, `kiosk`) and dark-navy/white responsive Streamlit portal served behind Nginx TLS (`80 -> 443`).
