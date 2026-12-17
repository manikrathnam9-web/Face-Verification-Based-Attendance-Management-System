# Privacy, Biometric Protection & Security Architecture

## 1. Biometric Data & Consent Governance
- **Purpose Limitation**: Face embeddings (`data/embeddings/*.npy`) and student portraits (`data/photos/*.jpg`) are used solely for authorized classroom attendance; the system does not perform emotion, race, demographic, or background surveillance analysis.
- **Informed Consent & Manual Alternative**: Enrollment requires explicit consent (`consent_status='yes'`). Students without biometric enrollment/consent can always be marked by Faculty via audited manual attendance entry.
- **Retention & Biometric Deletion**: Administrators can invoke `delete_student_biometrics(student_id)` (or use the UI button in Edit/Deactivate Students) to delete a student's `.npy` vector and `.jpg` photograph while preserving non-biometric historical attendance logs.
- **Zero Plaintext Secret / Embedding Leakage**: Passwords use PBKDF2-HMAC-SHA256 (`100,000` iterations, random 32-char hex salt); RTSP passwords reside strictly in environment variables and are redacted via `redact_camera_secrets()`; APIs, UI cards, and CSV exports never include raw embeddings or password hashes.

## 2. Role-Based Access Control (RBAC) & Isolation
- **`admin`**: Full academic, classroom, camera, student, biometric deletion, RBAC user, and audit-log administration.
- **`faculty`**: Restricted to assigned classrooms, subjects, and personal teaching sessions (`get_authorized_classrooms_for_user`); mandatory reason enforced on every manual correction (`attendance_corrections`).
- **`student`**: Backend query isolation (`get_scoped_student_portal_data`) restricting access strictly to personal profile, subject-wise counts, and history.
- **`kiosk`**: Live verification interface only; zero access to academic/user configuration or historical reports.

## 3. Known Security & Hardware Limitation (PAD / Liveness)
- **No Liveness / Anti-Spoofing Classifier**: Presentation Attack Detection (PAD) against printed photos or mobile screens is **not** implemented in software. A cosine match verifies similarity against stored templates and **does not independently prove physical presence** without classroom supervision or faculty verification.
