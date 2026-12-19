<p align="center">
  <img src="assets/kprit_logo.png" alt="KPRIT Logo" width="150"/>
</p>

# 🏛️ KPRIT Smart Classroom Attendance Management System
### Automated Multi-Classroom Attendance & Punctuality Analytics via Facial Recognition
*Kommuri Pratap Reddy Institute of Technology (KPRIT) • Department of CSE (Data Science / AI & ML)*

[![Python](https://img.shields.io/badge/Python-3.11%20%7C%203.13-blue.svg)](https://www.python.org/)
[![InsightFace](https://img.shields.io/badge/InsightFace-buffalo__l%20(CPU)-orange.svg)](https://github.com/deepinsight/insightface)
[![OpenCV](https://img.shields.io/badge/OpenCV-5.0%20(DirectShow%20%2B%20FFmpeg)-green.svg)](https://opencv.org/)
[![Streamlit](https://img.shields.io/badge/Streamlit-1.61%2B-red.svg)](https://streamlit.io/)
[![SQLite](https://img.shields.io/badge/Database-SQLite3%20(19%20Tables%20%2B%20FK)-lightgrey.svg)](https://sqlite.org/)

---

## 📖 1. Project Introduction

**KPRIT Smart Classroom Attendance Management System** is an institutional multi-classroom attendance automation platform powered by **InsightFace `buffalo_l`** (RetinaFace `det_10g.onnx` face detection + ArcFace ResNet-50 `w600k_r50.onnx` 512-dimensional embeddings running on **ONNX Runtime `CPUExecutionProvider`**). It replaces manual roll-call sheets with classroom-authorized video streams, multi-angle student enrollment, simultaneous multi-face identification, cohort-scoped database lookups, session-based uniqueness constraints, uncertain-identity faculty review, audited manual corrections, and role-isolated portals over HTTPS/TLS.

---

## 🎯 2. Problem Statement & Objectives

Manual classroom attendance wastes instructional time, is susceptible to proxy attendance, and fails to generate structured punctuality records across subjects and cohorts.

### Core Objectives
1. **CPU-Only Multi-Face Recognition**: Run `buffalo_l` (`512`-D normalized embeddings, cosine similarity threshold `0.58`, ambiguity margin `0.05`) on standard CPU hardware without requiring a dedicated GPU.
2. **Universal Classroom Camera Architecture**: Decouple face recognition and attendance logging from camera hardware via `UniversalCameraSource`, supporting Built-in Webcams, External USB Webcams, Network IP Cameras, RTSP CCTV streams, and OpenCV/FFmpeg network streams strictly mapped to authorized classrooms.
3. **Multi-Angle Student Enrollment & Biometric Governance**: Enroll students with unique Student IDs and Roll Numbers, academic metadata, informed consent, multi-angle face templates (`front`, `left`, `right`, `up`, `down`), duplicate-face collision checks, and atomic database + filesystem rollback.
4. **Transaction-Safe Session Attendance**: Enforce foreign keys, session-level uniqueness (`uq_attendance_student_session`), 3-frame stabilization, pending faculty review for ambiguous (`UNCERTAIN`) matches, and audited post-session absentee finalization.
5. **Security & Role-Based Access Control (RBAC)**: Separate `admin`, `faculty`, `student`, and `kiosk` permissions with PBKDF2-HMAC-SHA256 (`100k` iterations), login throttling/lockout, session timeout, environment-secret camera credentials, and audit logging.

---

## 🌟 3. Key Features & Honest Verification Matrix

| Capability | Status Label | Verified Details |
| :--- | :--- | :--- |
| **InsightFace `buffalo_l` Engine (`app/face_engine.py`)** | **IMPLEMENTED + AUTOMATED TESTED** | Thread-safe CPU singleton, `(512,)` validation, ROI brightness/sharpness/size quality gates, cosine similarity `t = 0.58`, ambiguity margin `m = 0.05`. |
| **Multi-Angle Enrollment (`app/enrollment.py`)** | **IMPLEMENTED + AUTOMATED TESTED** | Unique Student ID & Roll Number, multi-pose `{student_id}_angles.npy`, duplicate-face screening, consent enforcement, biometric retention deletion (`delete_student_biometrics()`). |
| **Built-in & USB Webcam Capture (`app/camera_manager.py`)** | **HARDWARE VERIFIED (Native Windows)** | `detect_available_cameras()` & `preview_camera_snapshot()` verified on host Index `0` (`640x480`, `cv2.CAP_DSHOW`, `405–765 ms`). Docker Linux containers on Windows cannot directly mount host USB webcams. |
| **Network IP / FFmpeg Stream (`UniversalCameraSource`)** | **PROTOCOL + LOOPBACK VERIFIED** | Unmocked loopback TCP HTTP/MJPEG stream opened cleanly via `cv2.CAP_FFMPEG` (`320x240`, `84.56 ms`, `HEALTHY`). |
| **RTSP CCTV Credentials & Multi-Camera Workers (`app/camera_worker.py`)** | **IMPLEMENTED + AUTOMATED TESTED** | Env-var secret resolution (`os.getenv`), secret redaction, exponential backoff reconnect, classroom-camera isolation (`CameraAuthorizationError`), and multi-worker duplicate prevention; **institutional physical CCTV hardware pending campus LAN access**. |
| **Multi-Classroom Sessions & Analytics (`app/session_manager.py`)** | **IMPLEMENTED + AUTOMATED TESTED** | Conflict-checked timetables, cohort-scoped 1:N identification, `UNCERTAIN` review queue (`recognition_events`), mandatory-reason corrections (`attendance_corrections`), session-close `ABSENT` finalization, sanitized CSV exports. |
| **Live Human Illuminated E2E Attendance** | **AUTOMATED TESTED (Pending Live Participant Demo)** | Real dark-room hardware capture ran (`mean_luma = 0.66`, `0` faces, `0` false marks). End-to-end attendance marking via live consenting participant in bright lighting awaits interactive demo. |
| **Docker Compose & Nginx HTTPS** | **DEPLOYMENT VERIFIED** | `kprit_smart_attendance` healthy + `kprit_attendance_nginx` TLS 1.2/1.3 proxy serving `https://localhost/_stcore/health -> ok` and `HTTP 200`. |

> **Important Biometric Accuracy & Security Notice:** This repository **never claims 100% recognition accuracy** (real-world accuracy depends on illumination, occlusion, pose, and camera optics) and **does not include automated liveness / Presentation Attack Detection (PAD)** — live kiosks must operate under faculty supervision.

---

## 🏗️ 4. System & Database Architecture

```text
+-----------------------------------------------------------------------------------+
|                        Nginx TLS 1.2/1.3 Proxy (:80 -> :443)                      |
|                     or Native Windows HTTPS Server (main.py --https)              |
+-----------------------------------------+-----------------------------------------+
                                          v
+-----------------------------------------------------------------------------------+
|                     Streamlit Portal (app/dashboard.py, classroom_ui.py)          |
|         Roles: Administrator  |  Faculty Command Center  |  Student  |  Kiosk     |
+--------------------+------------------------------------------+-------------------+
                     |                                          |
                     v                                          v
+-----------------------------------------+    +------------------------------------+
|       Universal Camera Pipeline         |    |   Auth, Academic & Analytics       |
|  camera_manager.py -> UniversalSource   |    |  auth.py (PBKDF2, RBAC, Audit)     |
|  camera_worker.py  -> WorkerRegistry    |    |  academic_manager.py               |
|  (USB DSHOW | IP HTTP | RTSP | FFmpeg)  |    |  session_manager.py                |
+--------------------+--------------------+    +----------------+-------------------+
                     |                                          |
                     v                                          v
+-----------------------------------------------------------------------------------+
|        Recognition & Database Integrity (attendance_runner.py, attendance.py)     |
|   InsightFace buffalo_l -> 3-Frame Stabilization -> DB Eligibility -> SQLite FK   |
+-----------------------------------------+-----------------------------------------+
                                          v
+-----------------------------------------------------------------------------------+
|            SQLite Database (database/attendance.db — 19 Relational Tables)        |
|  students, student_academic_profiles, attendance, users, auth_audit_logs,         |
|  departments, branches, academic_years, semesters, sections, faculty, subjects,   |
|  faculty_subject_assignments, classrooms, cameras (classroom_id, last_frame_at),  |
|  timetable_slots, attendance_sessions, recognition_events, attendance_corrections |
+-----------------------------------------------------------------------------------+
```

### Technology Stack
- **Backend & CV:** Python `3.11` / `3.13`, InsightFace `1.0.1` (`buffalo_l`), ONNX Runtime (`CPUExecutionProvider`), OpenCV `5.0.0`, NumPy, Pandas, Matplotlib
- **Frontend:** Streamlit (`1.61+`) with KPRIT institutional assets (`assets/kprit_logo.png`, `assets/kprit_campus.jpg`) and `@st.fragment` auto-refresh
- **Database:** SQLite 3 with foreign keys (`PRAGMA foreign_keys = ON`), `BEGIN IMMEDIATE` transactions, and dual partial unique indexes (`uq_attendance_student_session` + legacy daily index)
- **Deployment & TLS:** Docker Compose, Nginx Alpine reverse proxy, RSA 2048-bit self-signed TLS certificates (for local deployment; replace with CA certs in production)

---

## 📷 5. Universal Camera Support & Multi-Classroom Workflow

1. **Register Cameras Against Authorized Classrooms (Admin)**:
   - Navigate to **Student Management -> Classrooms & Cameras**.
   - Scan local USB webcams or register `BUILTIN_WEBCAM`, `USB_WEBCAM`, `IP_CAMERA`, `RTSP`, or `NETWORK_STREAM` bound to a specific `classroom_id`.
   - RTSP/IP passwords are referenced exclusively via environment variable names (`env_secret_key`), never stored in plaintext inside SQLite.
   - Test connectivity (**Test Connection**) or inspect a live **Stream Preview** (`last_frame_at` & latency logged).
2. **Operate Classroom Attendance Session (Faculty / Admin)**:
   - Open **Live Attendance & Verification -> Classroom Session & Multi-Face Camera**.
   - Select an assigned classroom, subject, and academic cohort (or fill from today's conflict-checked timetable) and click **Start Attendance Session**.
   - Only cameras explicitly mapped to that classroom appear in the dropdown; cross-classroom or inactive cameras are rejected (`CameraAuthorizationError`).
   - Run **Test Cam** / **Preview**, then **Start Camera** (multiple cameras per classroom can run simultaneously with DB deduplication) or **Switch Camera** without losing committed attendance.
   - Unclear collisions (`margin < 0.05`) enter the **Uncertain Identity Review Queue**; manual overrides require an audit reason (`attendance_corrections`).
   - Click **Close Session & Finalize Absentees** to release cameras cleanly and mark unmarked eligible students `ABSENT`.

---

## 🚀 6. Installation & Setup Instructions

### Prerequisites
- Python `3.11` or `3.13` (verified on Windows Python `3.13.12` and Docker Python `3.11-slim`)
- Standard x86_64 CPU (no GPU required)
- Optional: Docker Desktop for containerized Nginx + Streamlit HTTPS deployment

### Step 1 — Quick Windows Setup (`setup_project.bat`) or Manual Venv
For Windows 10/11, see [RUN_LOCALLY.md](RUN_LOCALLY.md) or run the idempotent setup script:
```powershell
git clone https://github.com/manikrathnam9-web/Face-Verification-Based-Attendance-Management-System.git
cd Face-Verification-Based-Attendance-Management-System
.\setup_project.bat
```
Manual virtual environment setup:
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### Step 2 — Environment Configuration (`.env`)
Copy `.env.example` to `.env` and set strong passwords (never commit `.env`):
```powershell
Copy-Item .env.example .env
```
Key environment variables:
- **Required secrets:** `ADMIN_PASSWORD`, `KIOSK_PASSWORD`
- **Optional RTSP camera secrets:** Named by each camera's `env_secret_key` (e.g., `CAM_101_PASSWORD=...`)
- **Recognition & session settings:** `VERIFICATION_THRESHOLD=0.58`, `MIN_MARGIN=0.05`, `CONSECUTIVE_FRAMES=3`, `SESSION_TIMEOUT_MINUTES=30`
- **Punctuality windows:** `ATTENDANCE_START_TIME=09:00:00`, `ON_TIME_CUTOFF_TIME=09:30:00`, `LATE_CUTOFF_TIME=09:40:00`

### Step 3 — Clean Database & First-Admin Bootstrap
```powershell
.\.venv\Scripts\python.exe -c "from app.attendance import create_database; from app.auth import init_auth_db; create_database(); init_auth_db()"
```
InsightFace `buffalo_l` models initialize automatically on first inference into `~/.insightface/models/buffalo_l` (or Docker named volume `insightface_models`).

---

## ▶️ 7. Running the Application (Windows HTTPS & Docker HTTPS)

| Mode | Command | Notes |
| :--- | :--- | :--- |
| **One-Click Windows HTTPS Launcher** | `.\start_project.bat` | Checks DB & webcam, prints `https://localhost:8501`, runs native HTTPS |
| **Native Windows HTTPS (Recommended for Built-in/USB Webcam Demo)** | `.\.venv\Scripts\python.exe main.py --dashboard --https` | Opens `https://localhost:8501` with direct host `CAP_DSHOW` webcam access |
| **Docker Compose + Nginx TLS (IP/RTSP & Network Deployment)** | `docker compose up -d --build` | Serves HTTPS on `https://localhost` (`443`) & redirects HTTP `80 -> 443` |
| **Full Cloud Production (`APP_ENV=production`)** | See [render.prod.yaml](render.prod.yaml) & [.env.prod.example](.env.prod.example) | Real enrollment, remote browser `st.camera_input`, & persistent `/var/data` disk (`plan: starter`) |
| **Public Cloud Demo Sandbox (`PUBLIC_DEMO_MODE=true`)** | See [render.yaml](render.yaml) & [.env.demo.example](.env.demo.example) | Free-tier read-only synthetic dataset (`demo_attendance.db`); writes disabled |
| **Standalone HTTPS Server** | `.\.venv\Scripts\python.exe run_https.py` | Generates local TLS certs in `certs/` if missing |
| **Interactive CLI Menu** | `.\.venv\Scripts\python.exe main.py` | Enroll, 1:1 verify, live kiosk, export |

### Webcam Permissions, Credential Matrix & Rotation
| Environment | Role | Username | Password Source |
| :--- | :--- | :--- | :--- |
| **Local** | Administrator | `ADMIN_USERNAME` (default `admin`) | Local `.env` (`ADMIN_PASSWORD`) |
| **Local** | Kiosk Operator | `KIOSK_USERNAME` (default `kiosk`) | Local `.env` (`KIOSK_PASSWORD`) |
| **Local** | Faculty | `FACULTY_USERNAME` (optional) or Admin-created | Local `.env` (`FACULTY_PASSWORD`) or RBAC UI |
| **Local** | Student | Provisioned by Admin | Admin **User & RBAC Management** |
| **Public Demo** | Demo Admin (Read-Only) | `DEMO_ADMIN_USERNAME` (`demo_admin`) | Render Environment (`DEMO_ADMIN_PASSWORD`) |
| **Public Demo** | Demo Faculty | `DEMO_FACULTY_USERNAME` (`demo_faculty`) | Render Environment (`DEMO_FACULTY_PASSWORD`) |
| **Public Demo** | Demo Student | `DEMO_STUDENT_USERNAME` (`demo_student`) | Render Environment (`DEMO_STUDENT_PASSWORD`) |

- **Public Demo Login:** On `https://kprit-smart-attendance-demo.onrender.com`, `PUBLIC_DEMO_MODE=true` isolates onto `demo_attendance.db` with synthetic records (`DEMO_01`–`DEMO_03`) and read-only write guards (`demo_write_guard`); local production credentials are rejected.

### Zero-Cost Deployment Architecture & Ephemeral Storage Notice
- **Render Free = Synthetic, Read-Only Public Portfolio Demo:** The existing Render Free service ([render.yaml](render.yaml)) is intended strictly as a public portfolio showcase using synthetic demonstration data (`PUBLIC_DEMO_MODE=true`). It runs with `allowed_modules=["detection", "recognition"]` in [app/face_engine.py](app/face_engine.py) so InsightFace loads only `det_10g.onnx` (SCRFD detection) and `w600k_r50.onnx` (ArcFace recognition) — reducing loaded model weights from 325.46 MB to 182.45 MB for low-RAM CPU environments.
- **Real Attendance Operations = Local Windows HTTPS:** All real student enrollment, biometric storage, live webcam/USB/IP/RTSP attendance, and persistent database operations run locally on Windows HTTPS (`.\start_project.bat` or `.\.venv\Scripts\python.exe main.py --dashboard --https`) where SQLite, `.npy` embeddings, photos, and backups persist reliably at zero cost.
- **Ephemeral Storage Warning:** Render Free uses an **ephemeral filesystem** that resets on every restart, redeploy, or idle spin-down. It **must never** hold real student records, attendance history, or biometric data, and provides no guarantee of persistent attendance records. (No paid Render plans or persistent disks are required for this zero-cost setup.)
- **Render Post-Deployment Verification Checklist:**
  1. Confirm `GET https://kprit-smart-attendance-demo.onrender.com/_stcore/health` returns `ok`.
  2. Verify demo login works with configured `DEMO_ADMIN_*`, `DEMO_FACULTY_*`, and `DEMO_STUDENT_*` secrets and rejects local `admin`/`kiosk` credentials.
  3. Confirm synthetic demo records (`DEMO_01`–`DEMO_03`) load and write operations are blocked by `demo_write_guard`.
  4. Verify browser-side `st.camera_input` snapshot + InsightFace verification works on the deployed Free instance.
- **Credential Rotation:** Update `ADMIN_PASSWORD` / `KIOSK_PASSWORD` in `.env` (or `DEMO_*_PASSWORD` in Render) and restart; `init_auth_db()` re-hashes only when the password changes. Rotate RBAC faculty/student passwords anytime under **Student Management -> User & RBAC Management**.
- **Browser Local HTTPS Warning:** Click **Advanced -> Proceed to localhost (unsafe)** when opening self-signed `https://localhost:8501`.
- **Windows Camera Privacy:** Ensure **Settings -> Privacy & security -> Camera -> Let desktop apps access your camera** is enabled and close other video apps (Teams/Zoom/Camera) before starting streams.
- **Clean Shutdown:** Click **Stop Camera** (or **Close Session**) in the dashboard, then press `Ctrl+C` in the terminal. See [RUN_LOCALLY.md](RUN_LOCALLY.md) for full troubleshooting.

---

## 🧪 8. Testing & Verification

Run the complete automated regression suite:
```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```
- **Automated Regression Result**: **91 / 91 tests passing** (`0` failures, `0` errors, `0` skipped — isolated temp SQLite DBs & synthetic embeddings/frames, including `test_production_readiness.py`, enrollment failure-injection, and RBAC hardening tests).
- **Live TLS Handshake**: `.\.venv\Scripts\python.exe tests/test_https_live_handshake.py` -> `ok` (`https://localhost:8503/_stcore/health`).
- **Docker In-Container Universal Camera Suite**: `docker exec kprit_smart_attendance python -m unittest tests.test_universal_camera_support -v` -> **4 / 4 passing**.

### Evaluation Plots (Generated from `tests/verification_evaluation.py` in `reports/`)
- [FAR vs FRR Tradeoff](reports/far_frr_tradeoff.png)
- [Similarity Distribution](reports/similarity_distribution.png)
- [Confusion Matrix](reports/confusion_matrix.png)

---

## 🔒 9. Security, Privacy, Limitations & Future Work

### Security & Privacy Safeguards
- No plaintext passwords, session secrets, raw RTSP credentials, raw `512`-D vectors, or personal student images are committed to Git (`.gitignore` excludes `.env`, `database/*.db`, `data/embeddings/`, `data/enrollment/`, `data/photos/`, `certs/*.pem`, `certs/*.key`, and `data/exports/*.csv`).
- CSV downloads apply formula-injection neutralization (`database/attendance_queries.sanitize_csv_dataframe`).
- Student consent is mandatory during enrollment, and `delete_student_biometrics()` purges `.npy`, `_angles.npy`, and `.jpg` files on retention removal.

### Current Limitations & Future Enhancements
- **No Liveness / Anti-Spoofing (PAD)**: Printed-photo or screen-replay attacks require adding active blink/motion challenge or passive PAD inference before unattended deployment.
- **Institutional RTSP Trial Pending**: Tested locally on laptop USB `CAP_DSHOW` webcam and unmocked loopback HTTP/MJPEG `CAP_FFMPEG` streams; multi-camera campus LAN CCTV testing requires college IT access.
- **Future Enhancements**: Passive/active liveness detection, asynchronous RTSP decoding workers with GPU (`CUDAExecutionProvider`) scaling, and automated institutional CA TLS provisioning.

---

## 📚 10. Documentation Index

- [Architecture Overview](docs/ARCHITECTURE.md) & [System Architecture](docs/SYSTEM_ARCHITECTURE.md)
- [Camera Setup Guide](docs/CAMERA_SETUP_GUIDE.md)
- [Classroom Attendance Workflow](docs/CLASSROOM_ATTENDANCE_WORKFLOW.md)
- [Privacy & Security Architecture](docs/PRIVACY_AND_SECURITY.md) & [Security Audit Report](docs/SECURITY_AUDIT_REPORT.md)
- [Database Documentation](docs/DATABASE_DOCUMENTATION.md)
- [User Guide](docs/USER_GUIDE.md) & [Deployment Guide](docs/DEPLOYMENT_GUIDE.md)
- [Camera & Live Attendance Report](reports/CAMERA_AND_LIVE_ATTENDANCE_COMPLETION_REPORT.md)
- [Final Project Completion Report](FINAL_PROJECT_COMPLETION_REPORT.md)
