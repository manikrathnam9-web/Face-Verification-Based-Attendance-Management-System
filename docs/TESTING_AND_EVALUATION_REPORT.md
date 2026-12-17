# Testing & Biometric Evaluation Report
## Face Verification-Based Smart Attendance System

---

## 1. Test Environment
- **Operating System**: Windows
- **Python Environment**: `.venv` — Python `3.13.12`
- **Key Libraries**: `insightface 1.0.1`, `onnxruntime 1.28.0` (`CPUExecutionProvider`), `opencv-python 5.0.0.93`, `streamlit 1.61.1`, `numpy 2.5.2`, `pandas 3.0.5`, `cryptography 50.0.2`
- **Model Pipeline**: InsightFace `buffalo_l` (`det_10g.onnx` + `w600k_r50.onnx`, `512`-D embeddings)

---

## 2. Automated Test Suite Results

All 11 automated test suites (`71 / 71` checks) pass via `.venv\Scripts\python.exe` after all multi-classroom upgrades (using synthetic student records and synthetic `512`-D embeddings so no personal photos reside in the workspace):

| # | Test Suite | Scope Covered | Passed / Total | Duration |
| :---: | :--- | :--- | :---: | :---: |
| 1 | `tests/test_attendance_db_and_analytics.py` | Non-VERIFIED rejection, duplicate prevention, 8-thread concurrency, FK enforcement, rollback, migration on copy of `attendance_pre_phase6_backup.db`, configurable punctuality, daily/monthly/absentee/student-% analytics, CSV export | **8 / 8** | — |
| 2 | `tests/test_auth_rbac.py` | Hash preservation across `init_auth_db()`, 4-role RBAC permissions & nav, user CRUD, privilege-escalation block, login throttling & lockout, audit logs, backend student data isolation, SQLi resistance | **6 / 6** | — |
| 3 | `tests/test_dashboard_and_lifecycle.py` | Student edit/deactivate/safe-delete lifecycle, Faculty/Student/Admin Streamlit `AppTest` navigation & RBAC tab isolation, Punctuality/History views, `main.py --help` & `--summary` | **5 / 5** | — |
| 4 | `tests/test_enrollment.py` | Valid enrollment, metadata/consent/path-traversal checks, duplicate ID rejection, duplicate-face & `0.6668`-pair collision rejection, invalid/multi-face/quality/embedding rejection, corrupted `.npy` skip, atomic DB/file rollback, clean empty prod DB check | **9 / 9** | — |
| 5 | `tests/test_face_engine.py` | Singleton & `CPUExecutionProvider`, `w600k_r50.onnx`, mocked load failure & `is_ready()`, invalid images, quality filtering, `512`-D validation/normalization, cosine similarity, ambiguity & corrupted candidate handling, `w600k_r50` CPU forward pass | **9 / 9** | — |
| 6 | `tests/test_https_live_handshake.py` | Live Streamlit HTTPS startup on port `8503`, TLS handshake with `certs/cert.pem`, `/_stcore/health` `ok`, clean shutdown | **1 / 1** | — |
| 7 | `tests/test_live_attendance.py` | Isolated-DB `LiveAttendanceTracker` identification, unknown rejection, multi-face composite frame, duplicate prevention across 10 frames, `cv2.VideoCapture(0)` open/grab/release, punctuality boundaries | **7 / 7** | — |
| 8 | `tests/test_security_and_https.py` | PBKDF2 100k iterations, env credential fail-safe, session inactivity timeout, RSA-2048 SAN cert, `.gitignore`, consent enforcement, Nginx TLS headers (isolated auth DB) | **7 / 7** | — |
| 9 | `tests/test_sidebar_and_navigation.py` | Unauthenticated login screen, Admin 6-page navigation, Admin badge CSS, Kiosk restricted sidebar, sidebar toggle CSS | **5 / 5** | — |
| 10 | `tests/test_verification.py` | 1:1 genuine/impostor/unknown/consent/corrupt/multi-face/quality/model-error checks, `0.6668`-pair `UNCERTAIN` handling, consecutive-frame stabilization & reset, multi-face dedup, mocked camera errors, no raw embeddings exposed | **7 / 7** | — |
| 11 | `tests/test_multiclassroom_system.py` | Same-day multi-session dual uniqueness, extended roll-number enrollment & multi-image + biometric deletion, faculty classroom isolation, RTSP secret redaction & backoff, cohort-scoped multi-face -> uncertain review -> correction -> close-to-absent, background camera worker, Admin/Faculty UI `AppTest` | **7 / 7** | — |

* **Grand Total**: **71 / 71 passed** (`0` failed, `0` skipped, `0` errors). Also verified `tests/test_multiclassroom_system.py` (`7/7` in `3.501s`) inside the Python `3.11` Docker container.

---

## 3. Biometric Recognition & Threshold Evaluation

Archived local benchmark metrics (`tests/verification_evaluation.py` and `tests/threshold_evaluation.py`, stored prior to the clean student-data reset in `reports/`):
* **Genuine Samples (`N = 4`)**: `0.5809`, `0.6248`, `0.6419`, `0.6143` (Min = `0.5809`, Max = `0.6419`, Mean = `0.6155`).
* **Impostor Sample (`N = 1`)**: `0.1459`.
* **Operating Point (`t = 0.58`, `min_margin = 0.05`)**:
  * On that 5-sample archived set: `FAR = 0.00%`, `FRR = 0.00%`, separation margin = `0.4350` (`0.5809 - 0.1459`).
  * **Dataset Limitation**: Because only `4` genuine and `1` impostor samples were evaluated, those figures **do not** constitute a statistically significant real-world population accuracy guarantee. All personal photographs and student embeddings have since been removed from active workspace storage.
* **Ambiguity Guard Validation (`tests/test_verification.py`, `tests/test_enrollment.py`)**:
  * Verified with deterministic synthetic 512-D pairs having `0.6668` cosine similarity (`margin = 0.0059 < 0.05`) that ambiguous identifications return `UNCERTAIN` with zero attendance recorded.

### 3.2 Measured CPU Performance & Scaling Benchmark (`tests/benchmark_multiclassroom_cpu.py`)
Measured directly on the host `CPUExecutionProvider` (`buffalo_l`):
* **Model Initialization**: `4.646 s`
* **Detection (`det_10g.onnx`, `640x480`)**: `92.61 ms` mean
* **Recognition (`w600k_r50.onnx`, `112x112` crop)**: `33.56 ms` mean per face (`~260.41 ms` total for 5 simultaneous faces -> `~3.84` sampled FPS single-worker limit)
* **Cohort 1:N Cosine Search Overhead**: `1.57 ms` (`N=30`), `3.00 ms` (`N=60`), `5.73 ms` (`N=120`)
* **Container Resource Usage (`docker stats`)**: `smart-attendance` idle RSS `59.57 MiB` / `1.917 GiB` (`3.03%`)
* **Synthetic Boundary Evaluation (`N=60` genuine perturbations + `60` unknown against `30`-student cohort, `t=0.58`, `m=0.05`)**: `TP=60, FN=0, FP=0, TN=60` (`Precision=1.0`, `Recall=1.0`, `FAR=0.0`, `FRR=0.0`, `Unknown Rejection=1.0`) — *synthetic benchmark only; live college classroom accuracy depends on real lighting, pose, occlusion, and camera optics.*

---

## 4. Hardware & Presentation-Attack Verification Status
* **Verified on Local Hardware**: `test_live_attendance.py::test_06_camera_release` opened `cv2.VideoCapture(0)`, captured a frame, and released cleanly; CPU `buffalo_l` inference verified both on host Python `3.13.12` and inside `python:3.11-slim` Docker container.
* **Pending Authorized College Hardware**: Physical college classroom IP/RTSP streams, multi-student classroom angle/lighting/occlusion field tests, and simultaneous multi-room hardware stress tests remain pending on-site institutional camera authorization.
* **Liveness / Anti-Spoofing (PAD)**: Not implemented; printed photo or screen spoofing is mitigated only through supervised classroom operation and audited manual review.
