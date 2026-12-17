# Database Documentation
## SQLite Schema, Constraints, Migrations & Recovery (`database/attendance.db`)

---

## 1. Overview

The application uses SQLite (`database/attendance.db`) with `PRAGMA foreign_keys = ON` and `busy_timeout = 10000` (10s lock wait) enabled on connections.

---

## 2. Tables & Columns

### 2.1 `students`
Stores enrolled student profiles and biometric consent status.

| Column | Type | Constraints | Notes |
| :--- | :--- | :--- | :--- |
| `student_id` | `TEXT` | `PRIMARY KEY` | Validated `^[A-Za-z0-9_-]{2,32}$` |
| `name` | `TEXT` | `NOT NULL` | Student full name |
| `department` | `TEXT` | `NOT NULL` | Department code (e.g., `CSE-DS`) |
| `year` | `TEXT` | `NOT NULL` | Academic year |
| `consent_status` | `TEXT` | `NOT NULL` | `'yes'` (active) or `'inactive'` (deactivated) |
| `created_at` | `TEXT` | `NOT NULL` | Local timestamp `YYYY-MM-DD HH:MM:SS` |

### 2.2 `attendance`
Stores verified attendance events. Only `VERIFIED` entries are accepted by `app/attendance.py:record_attendance()`.

| Column | Type | Constraints | Notes |
| :--- | :--- | :--- | :--- |
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` | Record identifier |
| `student_id` | `TEXT` | `NOT NULL`, `FOREIGN KEY -> students(student_id) ON UPDATE CASCADE ON DELETE RESTRICT` | Prevents orphan attendance or accidental history loss |
| `name` | `TEXT` | `NOT NULL` | Student name snapshot |
| `department` | `TEXT` | `NOT NULL` | Department snapshot |
| `attendance_date` | `TEXT` | `NOT NULL` | `YYYY-MM-DD` |
| `entry_time` | `TEXT` | `NOT NULL` | `HH:MM:SS` |
| `similarity_score` | `REAL` | `NOT NULL` | Cosine similarity score (finite) |
| `verification_status` | `TEXT` | `NOT NULL` | `'VERIFIED'` |

### 2.3 `users`
Stores authentication credentials and RBAC assignments. Passwords are stored exclusively as PBKDF2-HMAC-SHA256 hashes with per-user salts.

| Column | Type | Constraints | Notes |
| :--- | :--- | :--- | :--- |
| `username` | `TEXT` | `PRIMARY KEY` | Normalized lowercase (`^[a-zA-Z0-9_.-]{3,32}$`) |
| `password_hash` | `TEXT` | `NOT NULL` | 64-char hex digest (100,000 PBKDF2 iterations) |
| `salt` | `TEXT` | `NOT NULL` | 32-char hex random salt |
| `role` | `TEXT` | `NOT NULL` | `'admin'`, `'faculty'`, `'kiosk'`, or `'student'` |
| `full_name` | `TEXT` | `NOT NULL` | Display name |
| `created_at` | `TEXT` | `NOT NULL` | Creation timestamp |
| `is_active` | `INTEGER` | `NOT NULL DEFAULT 1` | `1` = active, `0` = deactivated |
| `linked_student_id` | `TEXT` | `DEFAULT NULL` | Required for `student` role data scoping |

### 2.4 `auth_audit_logs`
Records non-sensitive security and administrative audit events.

| Column | Type | Constraints | Notes |
| :--- | :--- | :--- | :--- |
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` | Event ID |
| `event_time` | `TEXT` | `NOT NULL` | `YYYY-MM-DD HH:MM:SS` |
| `username` | `TEXT` | `NOT NULL` | Target or actor username |
| `event_type` | `TEXT` | `NOT NULL` | `LOGIN_SUCCESS`, `LOGIN_FAILED`, `LOGIN_LOCKOUT`, `USER_CREATED`, etc. |
| `role` | `TEXT` | Nullable | Role context |
| `details` | `TEXT` | Nullable | Truncated non-sensitive event summary |

### 2.5 Extended Multi-Classroom Relational Tables (`database/academic_schema.py`)
In addition to `students`, `attendance`, `users`, and `auth_audit_logs`, `create_database()` initializes `15` normalized academic and session tables (`19` total SQLite tables):
- **`student_academic_profiles`**: 1:1 FK (`student_id -> students`) storing `roll_number` (`uq_student_roll_number` unique when non-empty), `full_name`, `department`, `branch`, `academic_year`, `current_year`, `semester`, `section`, `email`, `phone`, `photo_path`, `account_status`, `updated_at`.
- **`departments`**, **`branches`**, **`academic_years`**, **`semesters`**, **`sections`**: Normalized institutional hierarchy with FK constraints.
- **`faculty`**, **`subjects`**, **`faculty_subject_assignments`**: Faculty profiles (optionally linked to `users.username`), subject definitions (`subject_code` UNIQUE), and unique faculty-subject-cohort-classroom assignments.
- **`cameras` & `classrooms`**: Authorized USB/IP/RTSP camera endpoints storing `env_secret_key` references (zero plaintext passwords) and classroom-to-camera assignments.
- **`timetable_slots` & `attendance_sessions`**: Conflict-checked weekly slots and session headers (`ACTIVE` / `CLOSED`) enforced by unique index `uq_active_classroom_session ON attendance_sessions(classroom_id) WHERE status = 'ACTIVE'`.
- **`recognition_events` & `attendance_corrections`**: Persistent `UNCERTAIN` review queue (`PENDING` -> `APPROVED` / `DISMISSED`) and immutable mandatory-reason manual correction audit trail.

### 2.6 Attendance Extension Columns & Dual Uniqueness Indexes
- Added nullable session columns to `attendance`: `session_id`, `classroom_id`, `subject_id`, `faculty_id`, `attendance_status` (`PRESENT` / `LATE` / `ABSENT` / `MANUALLY_VERIFIED`), and `source`.
- **Dual Partial Unique Indexes**:
  - Legacy non-session daily mode (`session_id IS NULL`): `uq_attendance_verified_student_date ON (student_id, attendance_date) WHERE verification_status = 'VERIFIED' AND session_id IS NULL`
  - Multi-classroom session mode (`session_id IS NOT NULL`): `uq_attendance_student_session ON (student_id, session_id) WHERE session_id IS NOT NULL` — allowing a student to be marked present across multiple classroom periods on the same date while blocking duplicates within any session.

---

## 3. Core Indexes & Uniqueness Constraints

| Index Name | Table | Definition | Purpose |
| :--- | :--- | :--- | :--- |
| `idx_attendance_student_date` | `attendance` | `(student_id, attendance_date, verification_status)` | Fast daily duplicate & history lookups |
| `idx_attendance_date` | `attendance` | `(attendance_date)` | Fast daily/monthly date-range scans |
| `uq_attendance_verified_student_date` | `attendance` | `UNIQUE (student_id, attendance_date) WHERE verification_status = 'VERIFIED'` | Engine-level enforcement of max 1 verified entry per student per day |

---

## 4. Schema Migration Strategy

`app/attendance.py:migrate_database()` upgrades legacy `attendance` tables lacking the `FOREIGN KEY` constraint safely:
1. Checks `PRAGMA foreign_key_list(attendance)`. If FK exists, ensures indexes and returns.
2. Verifies zero orphan `student_id`s and zero duplicate `(student_id, attendance_date)` rows exist.
3. Inside `BEGIN IMMEDIATE`, copies all rows (preserving exact `id`s) to `attendance_migrated`, swaps tables, creates all indexes, validates `PRAGMA foreign_key_check(attendance)`, and commits (or rolls back atomically on any error).
4. `app/auth.py:_ensure_users_schema()` uses non-destructive `ALTER TABLE users ADD COLUMN ...` for `is_active` and `linked_student_id`.

---

## 5. Clean Initial State, Backup & Restore Procedures

### Clean Initial Database State
`database/attendance.db` has been reset and `VACUUM`ed with all schema tables, foreign-key constraints, and indexes preserved:
- `students`: `0` rows
- `attendance`: `0` rows
- `auth_audit_logs`: `0` rows
- `users`: bootstrapped `admin` and `kiosk` accounts initialized from `.env` via `app/auth.py:init_auth_db()` (PBKDF2-HMAC-SHA256 hashes only; zero hardcoded credentials)

### Create an Online Backup
```powershell
.\.venv\Scripts\python.exe -c "from app.attendance import backup_database; print(backup_database())"
```
Original historical pre-Phase-6 snapshot remains untouched at `database/attendance_pre_phase6_backup.db` for migration regression testing. External timestamped pre-cleanup backups are stored outside active application directories.

### Restore from Backup
Stop any running Streamlit/CLI/container process, back up the current file, and copy the verified `.db` backup over `database/attendance.db` before restarting.
