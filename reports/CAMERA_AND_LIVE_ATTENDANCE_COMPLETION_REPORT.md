# Camera & Live Attendance Completion Report
## KPRIT Smart Classroom Attendance Management System

**Report Date:** 2026-12-18  
**Environment:** Windows `10-10.0.19045-SP0` | Host `Python 3.13.12` | OpenCV `5.0.0` | InsightFace `1.0.1` (`buffalo_l`, `w600k_r50.onnx`, `CPUExecutionProvider`) | Docker `Python 3.11-slim` + `nginx:alpine`

> **Status Legend (Strict Usage):**
> - **IMPLEMENTED:** Code exists in repository.
> - **AUTOMATED TESTED:** Automated unit/integration tests passed using temporary DBs and synthetic/mocked inputs.
> - **HARDWARE VERIFIED:** Verified directly against physical camera hardware on this host.
> - **INTEGRATION VERIFIED:** Verified end-to-end with physical camera hardware driving the database attendance pipeline for an enrolled subject.

---

## 1. Existing Camera Architecture Audit

Inspection of [app/camera_manager.py](file:///c:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/app/camera_manager.py), [app/camera_worker.py](file:///c:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/app/camera_worker.py), [app/enrollment.py](file:///c:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/app/enrollment.py), [app/face_engine.py](file:///c:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/app/face_engine.py), [app/attendance_runner.py](file:///c:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/app/attendance_runner.py), [app/classroom_ui.py](file:///c:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/app/classroom_ui.py), and [app/dashboard.py](file:///c:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/app/dashboard.py) identified and resolved the following gaps:
1. Windows USB webcams were opened with generic `cv2.VideoCapture(source)` instead of preferring `cv2.CAP_DSHOW` / `cv2.CAP_MSMF`, lacked safe webcam auto-probing (`detect_available_cameras`), and lacked explicit Start / Stop / Retry controls and standardized `CONNECTED` / `DISCONNECTED` / `INITIALIZING` / `ERROR` status indicators.
2. Concurrent workers could attempt to open the same USB device index or `camera_id` simultaneously without a device conflict lock.
3. Multi-angle enrollment averaged extra images into one vector without storing dedicated pose templates (`_angles.npy`) or reporting accepted/rejected per-angle diagnostics, and `check_quality()` lacked ROI brightness bounds (`< 25.0` dark / `> 240.0` overexposed).
4. `LiveAttendanceTracker` did not fetch full extended academic columns (`academic_year`, `current_year`, `photo_path`), validate session branch/year/semester/section eligibility dynamically via live SQLite lookup, or emit standardized `result_code` labels (`RECOGNIZED`, `UNKNOWN`, `UNCERTAIN`, `PENDING_REVIEW`, `DUPLICATE`, `ERROR`).

Pre-modification SQLite backup created and verified:
* `C:\Users\pc\OneDrive\Desktop\Face_Verification_Attendance_Backups\camera_phase_20261218_024726\attendance.db` (`PRAGMA integrity_check == ok`).

---

## 2. Files Created and Modified
* **Modified:** [database/academic_schema.py](file:///c:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/database/academic_schema.py), [app/academic_manager.py](file:///c:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/app/academic_manager.py), [app/camera_manager.py](file:///c:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/app/camera_manager.py), [app/camera_worker.py](file:///c:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/app/camera_worker.py), [app/session_manager.py](file:///c:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/app/session_manager.py), [app/face_engine.py](file:///c:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/app/face_engine.py), [app/enrollment.py](file:///c:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/app/enrollment.py), [app/attendance_runner.py](file:///c:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/app/attendance_runner.py), [app/classroom_ui.py](file:///c:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/app/classroom_ui.py), [app/dashboard.py](file:///c:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/app/dashboard.py), [FINAL_PROJECT_COMPLETION_REPORT.md](file:///c:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/FINAL_PROJECT_COMPLETION_REPORT.md)
* **Created:** [tests/test_camera_and_live_e2e.py](file:///c:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/tests/test_camera_and_live_e2e.py), [tests/test_universal_camera_support.py](file:///c:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/tests/test_universal_camera_support.py), [reports/CAMERA_AND_LIVE_ATTENDANCE_COMPLETION_REPORT.md](file:///c:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/reports/CAMERA_AND_LIVE_ATTENDANCE_COMPLETION_REPORT.md)

---

## 3. Webcam Indexes Detected (Host Hardware Probe)
* `detect_available_cameras(max_index=2)` on Native Windows Python (`.\.venv\Scripts\python.exe`):
  * **Index `0`:** **Detected & Opened** via `cv2.CAP_DSHOW` (`640x480`, `789.5–835.8 ms` initial open).
  * **Indexes `1` & `2`:** Unavailable across `CAP_DSHOW`, `CAP_MSMF`, and `CAP_ANY` cleanly (closed and released without hang).

---

## 4. Actual Laptop Webcam Capture Status & Frame Evidence
* **Direct Hardware Capture (`camera_mgr.open_camera_with_backoff` + `cap.read`):** **HARDWARE VERIFIED** — Opened host index `0` (`CAP_DSHOW`), captured `6/6` real BGR frames (`shape=(480, 640, 3)`), released device cleanly (`RELEASED: True`).
* **Background Worker Live Stream (`WorkerRegistry.start_worker` on index `0`):** **HARDWARE VERIFIED** — Transitioned cleanly to `connection_state="CONNECTED"`, processed real `(480, 640, 3)` frame through `LiveAttendanceTracker` (`quality_filter` + InsightFace `buffalo_l` detection in `166.43 ms` post-init), and released cleanly (`connection_state="DISCONNECTED"` after `stop_all()`).
* **Room Lighting Note:** During the late-night test (`~02:55 AM`, `mean_luma = 0.66`), `0` faces appeared in the dark frame (`FACES DETECTED: 0`, `AUTO_RECORDED: 0`). End-to-end attendance marking with a **live consenting human face + enrolled database student** under normal ambient lighting has **not yet** been executed (`INTEGRATION VERIFIED` remains pending live illuminated demonstration with a consenting participant).

---

## 5. Multi-Angle Enrollment & Recognition Results
* `check_quality()` brightness validation (`25.0 <= mean_luma <= 240.0`): **IMPLEMENTED & AUTOMATED TESTED** (`test_02_quality_brightness_and_multiangle_enrollment_matching`).
* Multi-angle template storage (`{student_id}.npy` normalized centroid + `{student_id}_angles.npy` `(K, 512)` stack across `front`, `left`, `right`, `up`, `down`) with backward compatibility for single-template students and accepted/rejected `sample_summary`: **IMPLEMENTED & AUTOMATED TESTED** (`3/3` in `tests/test_camera_and_live_e2e.py`).
* `FaceEngine.identify_1_to_n()` per-student multi-template max scoring (`t=0.58`, `m=0.05` preserved without inter-angle margin collision): **IMPLEMENTED & AUTOMATED TESTED**.

---

## 6. Database Lookup, Attendance & Faculty Live Workflow
* Authoritative SQLite lookup (`resolve_enrolled_student_db_record(student_id, session_id)`): **IMPLEMENTED & AUTOMATED TESTED** — returns `roll_number`, `name`, `department`, `branch`, `academic_year`, `current_year`, `semester`, `section`, `photo_path`; blocks inactive students, wrong-section students, and `CLOSED` sessions.
* Attendance transaction safety & explicit face outcome codes (`RECOGNIZED`, `UNKNOWN`, `UNCERTAIN`, `PENDING_REVIEW`, `DUPLICATE`, `ERROR`): **IMPLEMENTED & AUTOMATED TESTED** — `LiveAttendanceTracker` verified in `test_03_db_lookup_section_guard_closed_session_and_e2e_workflow`.
* Faculty live controls (**Detect Host Webcams**, **Start Camera**, **Stop Camera**, **Retry Camera**, `@st.fragment(run_every=1.5)` feed auto-refresh, rich DB student cards, Uncertain Review Queue, Mandatory-Reason Manual Corrections, Session CSV Export): **IMPLEMENTED & AUTOMATED TESTED** (`AppTest`).

---

## 7. Universal Classroom Camera Support & Protocol Readiness

Strict separation of validation status across source types:
1. **Protocol Compatibility Implemented (`UniversalCameraSource` in [app/camera_manager.py](file:///c:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/app/camera_manager.py)):**
   * Supports **Built-in Laptop Webcams** (`BUILTIN_WEBCAM`), **External USB Webcams** (`USB_WEBCAM` / `USB`), **Network IP Cameras** (`IP_CAMERA` / `IP`), **RTSP CCTV Cameras** (`RTSP`), and **Authorized FFmpeg/OpenCV Network Streams** (`NETWORK_STREAM`).
   * USB backends prefer `CAP_DSHOW -> CAP_MSMF -> CAP_ANY`; network/IP/RTSP streams prefer `CAP_FFMPEG -> CAP_ANY` (OpenCV `5.0.0` with prebuilt `FFMPEG: YES` and `DirectShow: YES`).
   * Strict classroom mapping (`cameras.classroom_id`, `cameras.last_frame_at`, `is_camera_authorized_for_classroom`) + `WorkerRegistry` supporting **1 or more camera workers per classroom** while rejecting cross-classroom cameras (`CameraAuthorizationError`) and preventing duplicate workers or duplicate attendance rows (`uq_attendance_student_session`) and duplicate pending uncertain review entries.
2. **Camera Connection Tested (Host Hardware + Local Authorized IP/MJPEG Stream):**
   * **Host Built-in Webcam (`Index 0`, `CAP_DSHOW`):** `detect_available_cameras()` & `preview_camera_snapshot()` succeeded (`640x480`, `424.34–640.86 ms`). Indexes `1–2` reported unavailable cleanly.
   * **Local Authorized HTTP/MJPEG Network Video Stream (`CAP_FFMPEG`):** Unmocked loopback stream opened via `preview_camera_snapshot()` (`320x240`, `84.56 ms`, `HEALTHY`), confirming real OpenCV/FFmpeg network stream decoding without mocking.
   * **RTSP CCTV Credential Injection & Reconnect Backoff:** **AUTOMATED TESTED** in [tests/test_multiclassroom_system.py](file:///c:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/tests/test_multiclassroom_system.py) and [tests/test_universal_camera_support.py](file:///c:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/tests/test_universal_camera_support.py) using mocked `VideoCapture` and env-var secrets (`os.getenv`).
3. **Actual Classroom CCTV Hardware Verified:** **Pending institutional college LAN/camera credentials.** Actual physical college wall-mounted RTSP/IP CCTV hardware was not attached to this developer workstation.
4. **End-to-End Illuminated Classroom Attendance Integration Verified:** **Automated tested (synthetic embeddings/mocked RTSP+USB workers)**; physical live illuminated human attendance remains pending demo with consenting participants.

---

## 8. Native Windows vs. Docker Camera Access Status
* **Native Windows Python (`.\.venv\Scripts\python.exe main.py --dashboard --https`):** **HARDWARE VERIFIED** — Built-in laptop USB webcam index `0` opens reliably via DirectShow (`cv2.CAP_DSHOW`).
* **Docker Desktop Linux Container (`kprit_smart_attendance`):** Container probe returned `docker_dev_video: []`, `docker_cap0_opened: False`. Windows Docker Desktop WSL2/Hyper-V does not expose host USB DirectShow webcams into Linux containers. Docker supports institutional IP/RTSP camera URLs directly; for built-in laptop webcam demonstrations, launch natively via `main.py --dashboard --https` (which shares the exact codebase, `database/attendance.db`, `certs/`, and `.env`).

---

## 9. Full Regression & Security Verification
* **Unit / Integration Regression (`.\.venv\Scripts\python.exe -m unittest discover -s tests -v`):** **82 / 82 passing** (`47.433s`, `0` failures, `0` errors, `0` skipped; isolated temp DBs and synthetic embeddings/frames).
* **Live TLS Handshake (`tests/test_https_live_handshake.py`):** Verified `https://localhost:8503/_stcore/health -> ok`.
* **Security & Privacy Checks:** RBAC admin-only enrollment, consent gating (`consent_status == 'yes'`), biometric retention deletion (`delete_student_biometrics` cleans `.npy`, `_angles.npy`, `.jpg`), no raw embeddings/RTSP passwords in UI/logs, CSV formula sanitization active, documented lack of dedicated PAD/liveness detector.

---

## 10. Remaining Limitations
1. Real-world illuminated human-face-to-database attendance verification (`INTEGRATION VERIFIED`) requires running a live demonstration with a consenting participant in front of the laptop camera after room lighting is adequate.
2. Live institutional IP/RTSP college camera testing awaits campus IT credentials and classroom camera access.
3. No automated liveness / Presentation Attack Detection (PAD); live kiosks must operate under faculty supervision.

---

## 11. Exact Steps for Live Presentation Demonstration (Laptop Webcam)
1. **Verify Camera & Environment (Native Windows):** Ensure `.env` has strong `ADMIN_PASSWORD` and `KIOSK_PASSWORD`, no other video app (Zoom/Teams/Camera) is holding the webcam, and room lighting is bright enough for facial detection (`mean_luma >= 25`).
2. **Start Portal Locally with Built-In Webcam Support over HTTPS:**
   ```powershell
   .\.venv\Scripts\python.exe main.py --dashboard --https
   ```
   Open `https://localhost:8501` in Chrome/Edge (accept local self-signed TLS if untrusted).
3. **Multi-Angle Enrollment (Admin):**
   * Sign in as **Administrator** -> go to **Student Management -> ✍️ Enroll New Student**.
   * Fill real academic details (Student ID, unique Roll Number, Name, Branch, Year, Semester, Section), check informed consent, capture **Front-Facing Primary Portrait** + optional **Slight Left / Right / Up / Down** angles, and click **Commit Student Enrollment**.
4. **Live Classroom Session (Admin or Faculty):**
   * Go to **Student Management** (ensure Classroom + Subject + Faculty profile exist), then open **Live Attendance & Verification**.
   * Select classroom, subject, faculty, and cohort -> click **Start Attendance Session**.
   * Click **🔎 Detect Host Webcams** (confirms `Webcam Index 0 (640x480, CAP_DSHOW)`), choose **Direct Host Webcam Index 0**, and click **▶️ Start Camera**.
   * Stand in front of the laptop webcam -> observe `CONNECTED`, bounding box stabilization (`STABILIZING` -> `RECOGNIZED`), live DB student card (`Name`, `Roll`, `Branch`, `AY`, `Yr/Sem`, `Sec`, `Confidence`, `Timestamp`), and incremented **Present** count; repeat frames show `DUPLICATE` without creating extra records.
5. **Review, Export & Close:**
   * Approve/dismiss any uncertain cases with mandatory reason, click **🔒 Close Session & Finalize Absentees** (stops camera and marks unmarked eligible students `ABSENT`), and download the CSV attendance report.
