# Deployment Guide
## KPRIT Face Verification-Based Smart Attendance System

---

## 1. Environment Configuration

Copy `.env.example` to `.env` and populate secrets before running locally or in containers:
```ini
ADMIN_USERNAME=admin
ADMIN_PASSWORD=<strong-unique-admin-password>
KIOSK_USERNAME=kiosk
KIOSK_PASSWORD=<strong-unique-kiosk-password>
SESSION_TIMEOUT_MINUTES=30
SHOW_EVAL_CREDENTIALS=false
VERIFICATION_THRESHOLD=0.58
MIN_MARGIN=0.05
CONSECUTIVE_FRAMES=3
WEBCAM_INDEX=0
ATTENDANCE_START_TIME=09:00:00
ON_TIME_CUTOFF_TIME=09:30:00
LATE_CUTOFF_TIME=09:40:00
```
Missing `ADMIN_PASSWORD` or `KIOSK_PASSWORD` safely halts startup with `AuthenticationConfigurationError`.

---

## 2. Local Execution (Windows / Linux)

### HTTP (Local Development Only)
```powershell
.\.venv\Scripts\python.exe main.py --dashboard
```

### HTTPS / TLS (Recommended for Browser Camera Permissions)
```powershell
.\.venv\Scripts\python.exe run_https.py
# or:
.\.venv\Scripts\python.exe main.py --dashboard --https
```
- Auto-generates RSA-2048 self-signed certificates (`certs/cert.pem`, `certs/key.pem`) via `scripts/generate_ssl_certs.py` if missing.
- **Self-Signed Certificate Notice**: Browsers show an initial security warning on `https://localhost:8501` unless trusted via `scripts/trust_cert_windows.bat` or replaced with CA-signed certificates (e.g., Let's Encrypt).

---

## 3. Docker & Nginx TLS Deployment

### Architecture
```text
Client Browser (HTTPS :443 / HTTP :80 -> 301 HTTPS)
   └── nginx-proxy (nginx:alpine, TLS 1.2/1.3 termination)
         └── smart-attendance (python:3.11-slim, Streamlit HTTP :8501)
               ├── ./data:/app/data
               ├── ./database:/app/database
               ├── ./reports:/app/reports
               └── insightface_models:/root/.insightface
```

### Container Hardening Highlights
- `.dockerignore` excludes `.env`, `certs/*.pem`, `certs/*.key`, `database/*.db`, `data/embeddings/*.npy`, `data/enrollment/*.json`, `data/exports/*.csv`, and `chief-ai/`.
- `Dockerfile` runs Streamlit internally over HTTP (`--server.sslCertFile="" --server.sslKeyFile=""`) so Nginx handles TLS termination cleanly and `HEALTHCHECK` succeeds on `http://localhost:8501/_stcore/health`, with `STOPSIGNAL SIGTERM` for graceful shutdown.
- `docker-compose.yml` loads `.env` via `env_file: - .env` and persists InsightFace `buffalo_l` models in a named Docker volume (`insightface_models`).

### Startup Commands & Local Docker Status
1. Ensure `.env` (defining `ADMIN_PASSWORD` and `KIOSK_PASSWORD` for clean first-admin bootstrap) and `certs/cert.pem` + `certs/key.pem` exist (`python main.py --generate-certs` for local/staging).
2. Confirm clean data folders (`data/embeddings/`, `data/enrollment/`, `data/exports/`, `data/test_images/`) and initialized empty `database/attendance.db`.
3. Build and start:
   ```bash
   docker compose up -d --build
   docker compose ps
   docker compose logs -f smart-attendance
   ```
4. Optional fast model seeding (avoids slow initial download inside container when host cache exists):
   ```powershell
   docker cp "$env:USERPROFILE\.insightface\models\buffalo_l" kprit_smart_attendance:/root/.insightface/models/buffalo_l
   ```
5. **Docker Verification Status (Verified Post-Cleanup on Docker Engine `29.10.2` / Docker Compose `v5.8.1`)**:
   - **Image Build & Startup**: Rebuilt `face_verification_attendance-smart-attendance:latest` (`python:3.11-slim`) via `docker compose up -d --build`; `kprit_smart_attendance` reached `(healthy)` status (`/_stcore/health`) and `kprit_attendance_nginx` (`nginx:alpine`) started on ports `80` and `443`.
   - **Volume & Bind-Mount Audit**: `docker volume ls` confirmed only `face_verification_attendance_insightface_models` (`/root/.insightface` weights only), while `./data`, `./database`, and `./reports` bind mounts verified zero students, zero attendance rows, and empty `data/` subfolders inside `/app`.
   - **In-Container CPU Inference & Restart Persistence**: `FaceEngine().initialize()` + `w600k_r50.onnx` `get_feat()` passed on `CPUExecutionProvider` (`(512,)` valid embedding). Across `docker compose restart smart-attendance`, `kprit_smart_attendance` returned to `(healthy)`, database counts remained `{students: 0, attendance: 0, users: 2, auth_audit_logs: 0}`, HTTP `:80` redirected `301`, and `https://localhost/_stcore/health` returned `200 ok`.
   - External cloud/VPS deployment with a trusted CA/Let's Encrypt certificate remains target-environment specific.

---

## 4. Database Persistence, Backup & Restore

- Persistent directories: `database/attendance.db` (`19` tables), `data/enrollment/`, `data/embeddings/`, `data/photos/`, `data/exports/`.
- Online backup command:
  ```powershell
  .\.venv\Scripts\python.exe -c "from app.attendance import backup_database; print(backup_database())"
  ```
- Pre-Phase-6 backup preserved at `database/attendance_pre_phase6_backup.db`.
- Restore: Stop application services, copy the desired backup `.db` over `database/attendance.db`, and verify row counts before restarting.

---

## 5. Production Checklist
- [ ] Set strong unique `ADMIN_PASSWORD` and `KIOSK_PASSWORD` in `.env` (never commit `.env`).
- [ ] Keep `SHOW_EVAL_CREDENTIALS=false`.
- [ ] Replace self-signed certs in `certs/` with trusted CA/Let's Encrypt certificates for public/campus domains.
- [ ] Verify `buffalo_l` model availability inside container/host `~/.insightface/models/buffalo_l`.
- [ ] Schedule regular backups of `database/attendance.db` and `data/embeddings/`.
