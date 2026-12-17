# Security Audit Report
## Face Verification-Based Smart Attendance System

---

## 1. Authentication & Password Security
- **Hashing Algorithm**: `PBKDF2-HMAC-SHA256` (`hashlib.pbkdf2_hmac`) with `100,000` iterations and a unique 16-byte (`32` hex characters) CSPRNG salt (`secrets.token_hex(16)`) per account.
- **Timing-Safe Verification**: Uses `secrets.compare_digest()` to prevent timing side-channel attacks.
- **Credential Management**: Bootstrap `admin` and `kiosk` passwords are read exclusively from environment variables (`ADMIN_PASSWORD`, `KIOSK_PASSWORD`). Missing credentials raise `AuthenticationConfigurationError` rather than falling back to defaults.
- **Bootstrap Hash Preservation**: `init_auth_db()` verifies whether the stored hash already matches the configured environment password before updating, preventing unnecessary re-hashing on every Streamlit rerun.
- **Password Policy**: Admin-created and reset user passwords enforce minimum length `8` with at least one letter and one digit/symbol.

---

## 2. Role-Based Access Control (RBAC)

| Role | Permitted Capabilities | Explicitly Blocked |
| :--- | :--- | :--- |
| `admin` | Full dashboard, student enrollment/edit/deactivate/safe-delete, user & RBAC CRUD, audit logs, attendance history, punctuality reports, CSV export, live kiosk. | Cannot deactivate primary `admin`, cannot delete built-in `admin`/`kiosk`, cannot delete students with attendance history. |
| `faculty` | Dashboard overview, live attendance & verification, read-only student directory & templates, attendance history, punctuality/monthly reports, CSV export. | Cannot enroll/edit/deactivate/delete students, cannot create/modify/delete users, cannot view security audit logs. |
| `student` | Strictly scoped **My Attendance Portal** (own profile, personal attendance history, attendance %, monthly summary). | Cannot view other students' records (enforced by `PermissionError` in `get_scoped_student_portal_data()`), no kiosk/admin access. |
| `kiosk` | **Live Attendance & Verification** terminal only. | No dashboard analytics, no student management, no attendance history export, no user management. |

---

## 3. Session, Brute-Force & Input Protections
- **Session Token Regeneration**: Every successful web login generates a fresh 256-bit `session_token` (`secrets.token_urlsafe(32)`) and clears all session keys on `logout()`.
- **Inactivity Timeout**: `check_session_timeout()` enforces `SESSION_TIMEOUT_MINUTES` (default `30`), auto-logging out idle sessions.
- **Login Rate Limiting**: `_FAILED_LOGIN_STATE` tracks failed attempts per username under a `threading.Lock`; `5` consecutive failures trigger a `60`-second temporary lockout (`LOGIN_LOCKOUT` logged).
- **SQL Injection Prevention**: All database reads/writes across `app/` and `database/` use parameterized SQL placeholders (`?`).
- **Path Traversal Prevention**: `enroll_student()` enforces `^[A-Za-z0-9_-]{2,32}$` on `student_id` before constructing `.json` and `.npy` paths.
- **XSS Mitigation**: Usernames, full names, student names, and logout notices rendered in custom HTML blocks are escaped with `html.escape()`.

---

## 4. Biometric Data & Transport Security
- **Informed Consent Gate**: Enrollment strictly requires explicit consent (`yes`/`y`/`true`); deactivating a student sets `consent_status = 'inactive'` and excludes them from live matching.
- **Safe Deserialization**: All `.npy` reads use `np.load(..., allow_pickle=False)` and pass `face_engine.validate_embedding()`.
- **Zero Sensitive Data Exposure**: `list_users()`, verification outputs, analytics responses, CSV exports, and logs never return password hashes, salts, session tokens, or raw 512-D embeddings.
- **Transport Security (HTTPS/TLS)**:
  - Standalone launcher (`run_https.py`) serves Streamlit over TLS using RSA-2048+ certificates with SAN (`localhost`, `127.0.0.1`, `host.docker.internal`).
  - Nginx reverse proxy (`nginx/nginx.conf`) enforces HTTP→HTTPS `301` redirect, `TLSv1.2`/`TLSv1.3`, HSTS, `X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN`, and `Permissions-Policy: camera=(self)`.
- **Secret Hygiene**: `.gitignore` and `.dockerignore` exclude `.env`, `certs/*.pem`, `certs/*.key`, `database/*.db`, `data/embeddings/*.npy`, and `data/enrollment/*.json`.

---

## 5. Known Vulnerabilities & Remaining Limitations
1. **No Presentation Attack Detection (PAD / Liveness)**: The system does not include anti-spoofing hardware (IR/depth) or a validated neural liveness classifier; printed photos or mobile screens could pass quality checks if unattended. **Mitigation**: Supervised kiosk operation or future integration of a validated PAD model.
2. **At-Rest Embedding Storage**: `.npy` vectors are stored unencrypted on local disk (protected by OS file permissions and `.gitignore`/`.dockerignore` rather than application-level AES encryption).
3. **In-Memory Rate Limiting**: Login lockout state is stored per-process in memory (resets on server restart; sufficient for single-instance deployment).
4. **Self-Signed Local Certificates**: Development certs trigger browser warnings until trusted (`scripts/trust_cert_windows.bat`) or replaced by Let's Encrypt / institutional CA certs behind Nginx.
