# Public Demo & Local Launch Completion Report
## Face Verification-Based Attendance Management System (`Face_Verification_Attendance`)

**Report Date:** 2026-12-18  

---

### 1. Architecture & Cloud Hosting Design
- **Containerized Application:** Existing [Dockerfile](file:///C:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/Dockerfile) (`python:3.11-slim`, OpenCV + InsightFace `buffalo_l` CPU) updated to honor dynamic cloud `$PORT` injection (`${PORT:-8501}`) while preserving internal port `8501` for Docker Compose + [nginx.conf](file:///C:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/nginx/nginx.conf).
- **Proxy Hardening:** [nginx.conf](file:///C:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/nginx/nginx.conf) explicitly blocks `/database`, `/data`, `/certs`, `/backups`, `/.env`, and `/.git` (`403`).
- **Cloud Hosting Blueprint:** [render.yaml](file:///C:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/render.yaml) + [.env.demo.example](file:///C:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/.env.demo.example) target a Render Docker Web Service (`healthCheckPath: /_stcore/health`, platform-managed TLS/HTTPS, generated secrets, `PUBLIC_DEMO_MODE=true`).

### 2. Public Demo URL & Verification Status
- **Public Cloud Deployment Status:** **Pending Owner Hosting Authorization / Cloud Account Connection.**
  - Hosting CLIs (`render`, `flyctl`, `railway`, `heroku`, `gcloud`) were verified `NOT_INSTALLED` on this workstation, so no cloud service or paid resource was created without owner authorization.
  - **Portfolio Behavior:** Project 01 on `https://manik-portfolio-zeta.vercel.app` displays **`Live Demo Pending`** (non-broken status badge) and a clear note in the Case Study modal rather than linking to `localhost` or an unverified URL.

### 3. Public Demo Security Restrictions (`PUBLIC_DEMO_MODE=true`)
Implemented in [demo_mode.py](file:///C:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/app/demo_mode.py) and enforced in [enrollment.py](file:///C:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/app/enrollment.py), [attendance.py](file:///C:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/app/attendance.py), [session_manager.py](file:///C:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/app/session_manager.py), [auth.py](file:///C:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/app/auth.py), and [dashboard.py](file:///C:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/app/dashboard.py):
- **Isolated Synthetic Database:** Uses `/app/database/demo_attendance.db` with clearly labeled synthetic records (`DEMO_01` – `"Aarav Demo (Synthetic)"`, `DEMO_02` – `"Diya Demo (Synthetic)"`, `DEMO_03` – `"Rohan Demo (Synthetic)"`, `CR_DEMO_101`). Zero real student records or real biometric photos exist.
- **Read-Only Write Guards:** Biometric enrollment, student modification/deletion, attendance recording, session start/close/review/correction, and user account creation/reset/deletion are blocked with `demo_blocked: True`.
- **RBAC Preserved:** PBKDF2 authentication, rate limiting, and session timeouts remain active.
- **Honest Cloud Limitation:** Cloud-hosted OpenCV containers cannot access a visitor's local webcam.

### 4. Windows Local Launch Workflow
Created [setup_project.bat](file:///C:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/setup_project.bat), [start_project.bat](file:///C:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/start_project.bat), and [RUN_LOCALLY.md](file:///C:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/RUN_LOCALLY.md), and updated [README.md](file:///C:/Users/pc/OneDrive/Desktop/Face_Verification_Attendance/README.md):
1. `.\setup_project.bat` — creates or reuses `.venv`, installs `requirements.txt`, copies `.env.example` -> `.env` only if missing, initializes non-destructive SQLite schema, and probes local cameras.
2. Set `ADMIN_PASSWORD` and `KIOSK_PASSWORD` in `.env`.
3. `.\start_project.bat` (runs `.\.venv\Scripts\python.exe main.py --dashboard --https`) — checks SQLite integrity, probes host webcam, prints `https://localhost:8501`, explains the self-signed certificate browser prompt (*Advanced -> Proceed to localhost*), and shuts down cleanly on `Ctrl+C`.

### 5. Webcam Verification & Camera Limitations
- **Native Windows Built-in Webcam:** **HARDWARE VERIFIED** on host Index `0` (`cv2.CAP_DSHOW`, `640x480`, `HEALTHY`).
- **Loopback Network IP/MJPEG Stream:** **PROTOCOL VERIFIED** via unmocked `cv2.CAP_FFMPEG` (`320x240`, `84.56 ms`).
- **Docker Desktop Linux Container:** Cannot mount Windows DirectShow USB cameras (`cap0=False`); use `start_project.bat` / native Windows HTTPS for laptop webcam demos and Docker Compose for IP/RTSP streams.
- **Institutional Campus RTSP CCTV:** Protocol & env-secret injection automated-tested; physical college CCTV hardware remains pending campus LAN access.

### 6. Changed Files
- **Attendance Repository (`Face_Verification_Attendance`):**
  - Created: `app/demo_mode.py`, `render.yaml`, `.env.demo.example`, `setup_project.bat`, `start_project.bat`, `RUN_LOCALLY.md`, `tests/test_public_demo_mode.py`, `reports/PUBLIC_DEMO_AND_LOCAL_LAUNCH_REPORT.md`
  - Modified: `Dockerfile`, `nginx/nginx.conf`, `app/enrollment.py`, `app/attendance.py`, `app/session_manager.py`, `app/auth.py`, `app/dashboard.py`, `README.md`
- **Portfolio Repository (`C:\Users\pc\Downloads\MANIK PORTFOLIO\workspace`):**
  - Created: `components/run-locally-modal.tsx`
  - Modified: `data/portfolio.ts`, `components/project-card.tsx`, `components/project-modal.tsx`, `components/projects-section.tsx`

### 7. Test & Build Verification Results
- **Python Full Regression (`.\.venv\Scripts\python.exe -m unittest discover -s tests -v`):** **83 / 83 passed** (`47.629s`, `0` failures, `0` errors, `0` skipped — including `tests.test_public_demo_mode`).
- **Docker Compose & HTTPS:** `docker compose up -d --build` -> `kprit_smart_attendance` (`Up (healthy)`), `https://localhost/_stcore/health -> ok`, `tests/test_https_live_handshake.py` (`ok`).
- **Portfolio TypeScript & Production Build:** `npx.cmd tsc --noEmit` (`0` errors) and `npm.cmd run build` (`Next.js 16.5.1` static build passed).
- **Live Vercel Verification (`https://manik-portfolio-zeta.vercel.app` via Headless Chrome CDP):**
  - `6` projects rendered (`01` = `"Face Verification-Based Attendance Management System"`, `02`–`06` preserved).
  - Card shows **Case Study**, **Run Locally**, **GitHub** (`https://github.com/manikrathnam9-web/Face-Verification-Based-Attendance-Management-System`), and **Live Demo Pending**.
  - **Run Locally** modal opens cleanly with `setup_project.bat`, `start_project.bat`, and `https://localhost:8501`.
  - **Case Study** modal opens cleanly with `Run Locally` button and pending cloud demo note.
  - Desktop (`1440x900`) & Mobile (`390x844`): `overflowX: false`, `brokenImgs: []`, `CONSOLE_ERRORS: 0`, `JS_EXCEPTIONS: 0`.

### 8. Git Commit Hashes
- **Attendance Repo (`https://github.com/manikrathnam9-web/Face-Verification-Based-Attendance-Management-System`):** `49c0bbd9e9e50c3442c580dfd0f606e20bb0c7f2` (`49c0bbd`)
- **Portfolio Repo (`https://github.com/manikrathnam9-web/manik-portfolio`):** `a39b2149e66e6022741ca7ca8604674556ec0d38` (`a39b214`)

### 9. Remaining External Steps (Requires Owner Authorization)
1. **Deploy Public Demo (Optional Cloud Hosting):** Connect your Render account to `manikrathnam9-web/Face-Verification-Based-Attendance-Management-System`, deploy via `render.yaml`, set `DEMO_FACULTY_PASSWORD` / `DEMO_STUDENT_PASSWORD` in Render Secrets, verify `/_stcore/health`, and set `demoUrl` on Project 01 in `data/portfolio.ts` to activate the live link.
2. **Live Illuminated Human Demo & Campus CCTV Access:** Run `start_project.bat` locally with a consenting participant and test campus RTSP streams on institutional LAN.
