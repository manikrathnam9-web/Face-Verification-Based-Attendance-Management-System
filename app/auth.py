import os
import sys

# Suppress harmless Windows asyncio Proactor [WinError 10054] connection reset exceptions
if sys.platform == "win32":
    try:
        from asyncio.proactor_events import _ProactorBasePipeTransport
        _orig_call_connection_lost = _ProactorBasePipeTransport._call_connection_lost
        def _silent_call_connection_lost(self, exc=None):
            try:
                _orig_call_connection_lost(self, exc)
            except (ConnectionResetError, OSError):
                pass
        _ProactorBasePipeTransport._call_connection_lost = _silent_call_connection_lost
    except Exception:
        pass

import re
import html
import time
import threading
import sqlite3
import hashlib
import secrets
import base64
import textwrap
from datetime import datetime
import streamlit as st
from app.demo_mode import demo_write_guard, is_public_demo_mode

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

LOGO_PATH = os.path.join(PROJECT_ROOT, "assets", "kprit_logo.png")

# Iterations for PBKDF2
PBKDF2_ITERATIONS = 100_000


def load_dotenv_if_exists(dotenv_path: str = None) -> None:
    """Loads environment variables from a .env file if present, without external dependencies."""
    if dotenv_path is None:
        dotenv_path = os.path.join(PROJECT_ROOT, ".env")
    if os.path.isfile(dotenv_path):
        try:
            with open(dotenv_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue
                    if "=" in line:
                        key, val = line.split("=", 1)
                        key = key.strip()
                        val = val.strip().strip("'\"")
                        if key and key not in os.environ:
                            os.environ[key] = val
        except Exception:
            pass


# Automatically load local .env if present
load_dotenv_if_exists()
from app.runtime_config import get_database_path
DATABASE_PATH = get_database_path()


class AuthenticationConfigurationError(RuntimeError):
    """Raised when required authentication credentials are not configured in the environment."""
    pass


def get_required_credentials() -> tuple[str, str]:
    """
    Reads administrator and kiosk passwords exclusively from environment variables.
    Fails safely with AuthenticationConfigurationError if either credential is missing or empty.
    Never provides hardcoded fallback passwords.
    Returns: (admin_password, kiosk_password)
    """
    admin_pw = os.getenv("ADMIN_PASSWORD")
    kiosk_pw = os.getenv("KIOSK_PASSWORD")

    missing = []
    if not admin_pw or not str(admin_pw).strip():
        missing.append("ADMIN_PASSWORD")
    if not kiosk_pw or not str(kiosk_pw).strip():
        missing.append("KIOSK_PASSWORD")

    if missing:
        missing_vars = ", ".join(f"'{v}'" for v in missing)
        raise AuthenticationConfigurationError(
            f"Authentication Configuration Error: Missing required environment variable(s): {missing_vars}. "
            f"Administrator and kiosk passwords must be configured exclusively via environment variables. "
            f"No hardcoded fallback passwords are permitted."
        )

    return admin_pw.strip(), kiosk_pw.strip()


def get_demo_credentials() -> dict:
    """
    Reads public demo usernames and passwords exclusively from environment variables.
    Used ONLY when PUBLIC_DEMO_MODE=true; strictly separated from local production credentials.
    """
    demo_admin_user = os.getenv("DEMO_ADMIN_USERNAME", "demo_admin").strip().lower() or "demo_admin"
    demo_admin_pw = str(os.getenv("DEMO_ADMIN_PASSWORD") or "").strip()
    demo_fac_user = os.getenv("DEMO_FACULTY_USERNAME", "demo_faculty").strip().lower() or "demo_faculty"
    demo_fac_pw = str(os.getenv("DEMO_FACULTY_PASSWORD") or "").strip()
    demo_stu_user = os.getenv("DEMO_STUDENT_USERNAME", "demo_student").strip().lower() or "demo_student"
    demo_stu_pw = str(os.getenv("DEMO_STUDENT_PASSWORD") or "").strip()

    if not demo_admin_pw:
        raise AuthenticationConfigurationError(
            "Public Demo Configuration Error: Missing required 'DEMO_ADMIN_PASSWORD' environment variable."
        )

    return {
        "admin": (demo_admin_user, demo_admin_pw),
        "faculty": (demo_fac_user, demo_fac_pw),
        "student": (demo_stu_user, demo_stu_pw),
    }


# Security and Session Configuration from Environment
DEFAULT_SESSION_TIMEOUT_MINUTES = int(os.getenv("SESSION_TIMEOUT_MINUTES", "30"))
SHOW_EVAL_CREDENTIALS = os.getenv("SHOW_EVAL_CREDENTIALS", "false").strip().lower() in ("true", "1", "yes")
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin").strip().lower()
KIOSK_USERNAME = os.getenv("KIOSK_USERNAME", "kiosk").strip().lower()

# RBAC Roles & Permissions
VALID_ROLES = ("admin", "faculty", "kiosk", "student")
USERNAME_PATTERN = re.compile(r"^[a-zA-Z0-9_.-]{3,32}$")

ROLE_PERMISSIONS = {
    "admin": frozenset({
        "view_dashboard",
        "live_attendance",
        "view_students",
        "enroll_students",
        "edit_students",
        "deactivate_students",
        "delete_students",
        "manage_users",
        "view_attendance_history",
        "export_reports",
        "view_punctuality",
        "view_system_info",
    }),
    "faculty": frozenset({
        "view_dashboard",
        "live_attendance",
        "view_students",
        "view_attendance_history",
        "export_reports",
        "view_punctuality",
        "view_system_info",
    }),
    "kiosk": frozenset({
        "live_attendance",
    }),
    "student": frozenset({
        "view_personal_attendance",
    }),
}

# Login brute-force protection
MAX_LOGIN_ATTEMPTS = 5
LOCKOUT_SECONDS = 60
_LOGIN_ATTEMPT_LOCK = threading.Lock()
_FAILED_LOGIN_STATE = {}  # username -> {"count": int, "locked_until": float}


def has_permission(role: str, permission: str) -> bool:
    """Check whether a role grants the specified permission."""
    perms = ROLE_PERMISSIONS.get(str(role or "").strip().lower(), frozenset())
    return permission in perms


def get_allowed_nav_options(role: str) -> list[str]:
    """Return navigation options permitted for the authenticated role."""
    r = str(role or "").strip().lower()
    if r == "kiosk":
        return ["📸 Live Attendance & Verification"]
    if r == "student":
        return ["🎓 My Attendance Portal"]
    if r in ("admin", "faculty"):
        return [
            "📊 Dashboard",
            "📸 Live Attendance & Verification",
            "👥 Student Management",
            "📋 Attendance History",
            "⏰ Punctuality Analytics",
            "ℹ️ System Information",
        ]
    return []


def clear_login_attempts(username: str = None) -> None:
    """Clear login rate-limit state for one user or all users."""
    with _LOGIN_ATTEMPT_LOCK:
        if username is None:
            _FAILED_LOGIN_STATE.clear()
        else:
            _FAILED_LOGIN_STATE.pop(str(username).strip().lower(), None)


def get_login_lockout_remaining(username: str) -> int:
    """Return remaining lockout seconds for username (0 if not locked)."""
    uname = str(username or "").strip().lower()
    if not uname:
        return 0
    now = time.time()
    with _LOGIN_ATTEMPT_LOCK:
        entry = _FAILED_LOGIN_STATE.get(uname)
        if not entry:
            return 0
        locked_until = entry.get("locked_until", 0.0)
        if locked_until > now:
            return int(locked_until - now) + 1
        if locked_until > 0.0:
            _FAILED_LOGIN_STATE.pop(uname, None)
        return 0


def _record_failed_login(username: str) -> int:
    """Record a failed login attempt and return lockout seconds if triggered."""
    uname = str(username or "").strip().lower()
    if not uname:
        return 0
    now = time.time()
    with _LOGIN_ATTEMPT_LOCK:
        entry = _FAILED_LOGIN_STATE.get(uname, {"count": 0, "locked_until": 0.0})
        if entry.get("locked_until", 0.0) > now:
            return int(entry["locked_until"] - now) + 1
        count = entry.get("count", 0) + 1
        if count >= MAX_LOGIN_ATTEMPTS:
            locked_until = now + LOCKOUT_SECONDS
            _FAILED_LOGIN_STATE[uname] = {"count": 0, "locked_until": locked_until}
            return LOCKOUT_SECONDS
        _FAILED_LOGIN_STATE[uname] = {"count": count, "locked_until": 0.0}
        return 0


def validate_password_strength(password: str) -> tuple[bool, str]:
    """Validate password complexity for user-managed accounts."""
    if not isinstance(password, str) or len(password) < 8:
        return False, "Password must be at least 8 characters long."
    if not any(c.isalpha() for c in password):
        return False, "Password must include at least one letter."
    if not any(c.isdigit() or not c.isalnum() for c in password):
        return False, "Password must include at least one digit or special character."
    return True, "Password meets policy requirements."


def get_db_connection():
    """Returns a SQLite connection to attendance.db with foreign keys enabled."""
    db_dir = os.path.dirname(DATABASE_PATH) or "."
    os.makedirs(db_dir, exist_ok=True)
    conn = sqlite3.connect(DATABASE_PATH, timeout=10.0)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def hash_password(password: str, salt: str = None) -> tuple:
    """
    Hashes a plaintext password using PBKDF2-HMAC-SHA256 with an individual salt.
    Returns (hex_hash, salt).
    """
    if salt is None:
        salt = secrets.token_hex(16)

    hash_bytes = hashlib.pbkdf2_hmac(
        hash_name="sha256",
        password=password.encode("utf-8"),
        salt=salt.encode("utf-8"),
        iterations=PBKDF2_ITERATIONS
    )
    return hash_bytes.hex(), salt


def _ensure_users_schema(cur) -> None:
    """Create users table if missing and safely add RBAC/activation columns if needed."""
    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            username TEXT PRIMARY KEY,
            password_hash TEXT NOT NULL,
            salt TEXT NOT NULL,
            role TEXT NOT NULL,
            full_name TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)
    cur.execute("PRAGMA table_info(users)")
    existing_cols = {row[1] for row in cur.fetchall()}
    if "is_active" not in existing_cols:
        cur.execute("ALTER TABLE users ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1")
    if "linked_student_id" not in existing_cols:
        cur.execute("ALTER TABLE users ADD COLUMN linked_student_id TEXT DEFAULT NULL")

    cur.execute("""
        CREATE TABLE IF NOT EXISTS auth_audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_time TEXT NOT NULL,
            username TEXT NOT NULL,
            event_type TEXT NOT NULL,
            role TEXT,
            details TEXT
        )
    """)


def log_auth_event(username: str, event_type: str, role: str = None, details: str = "") -> None:
    """Record a non-sensitive security/RBAC audit event in SQLite."""
    conn = None
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        _ensure_users_schema(cur)
        cur.execute("""
            INSERT INTO auth_audit_logs (event_time, username, event_type, role, details)
            VALUES (?, ?, ?, ?, ?)
        """, (
            datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            str(username or "unknown").strip().lower(),
            str(event_type).strip().upper(),
            str(role).strip().lower() if role else None,
            str(details or "")[:250],
        ))
        conn.commit()
    except sqlite3.Error:
        pass
    finally:
        if conn is not None:
            conn.close()


def get_auth_audit_logs(limit: int = 100, actor_role: str = "admin") -> list[dict]:
    """Return recent security audit logs (admin only)."""
    if not has_permission(actor_role, "manage_users"):
        return []
    init_auth_db()
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT id, event_time, username, event_type, role, details
            FROM auth_audit_logs
            ORDER BY id DESC
            LIMIT ?
        """, (max(1, int(limit)),))
        return [
            {
                "id": r[0],
                "event_time": r[1],
                "username": r[2],
                "event_type": r[3],
                "role": r[4],
                "details": r[5],
            }
            for r in cur.fetchall()
        ]
    finally:
        conn.close()


def _sync_env_bootstrap_account(
    cur,
    uname: str,
    raw_pw: str,
    role: str,
    full_name: str,
    created_at: str,
    linked_student_id: str = None,
) -> None:
    """Insert or sync env-configured bootstrap account only when hash differs."""
    cur.execute("SELECT password_hash, salt FROM users WHERE username = ?", (uname,))
    row = cur.fetchone()
    if row is None:
        p_hash, p_salt = hash_password(raw_pw)
        cur.execute("""
            INSERT INTO users (username, password_hash, salt, role, full_name, created_at, is_active, linked_student_id)
            VALUES (?, ?, ?, ?, ?, ?, 1, ?)
        """, (uname, p_hash, p_salt, role, full_name, created_at, linked_student_id))
    else:
        stored_hash, stored_salt = row
        check_hash, _ = hash_password(raw_pw, stored_salt)
        if not secrets.compare_digest(stored_hash, check_hash):
            new_hash, new_salt = hash_password(raw_pw)
            cur.execute("""
                UPDATE users
                SET password_hash = ?, salt = ?, is_active = 1, linked_student_id = COALESCE(?, linked_student_id)
                WHERE username = ?
            """, (new_hash, new_salt, linked_student_id, uname))


def init_auth_db():
    """
    Initializes the users table and seeds or synchronizes accounts exclusively from environment variables.
    Strictly separates local production accounts (PUBLIC_DEMO_MODE=false) from public demo accounts (PUBLIC_DEMO_MODE=true).
    """
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        _ensure_users_schema(cur)
        created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        if is_public_demo_mode():
            demo_creds = get_demo_credentials()
            da_user, da_pw = demo_creds["admin"]
            df_user, df_pw = demo_creds["faculty"]
            ds_user, ds_pw = demo_creds["student"]

            _sync_env_bootstrap_account(cur, da_user, da_pw, "admin", "Demo Administrator (Read-Only)", created_at)
            if df_pw:
                _sync_env_bootstrap_account(cur, df_user, df_pw, "faculty", "Dr. A. Demo (Synthetic)", created_at)
            if ds_pw:
                _sync_env_bootstrap_account(
                    cur, ds_user, ds_pw, "student", "Aarav Demo (Synthetic)", created_at,
                    linked_student_id="DEMO_01",
                )
        else:
            admin_password, kiosk_password = get_required_credentials()
            admin_u = os.getenv("ADMIN_USERNAME", ADMIN_USERNAME).strip().lower() or "admin"
            kiosk_u = os.getenv("KIOSK_USERNAME", KIOSK_USERNAME).strip().lower() or "kiosk"
            _sync_env_bootstrap_account(cur, admin_u, admin_password, "admin", "KPRIT Administrator", created_at)
            _sync_env_bootstrap_account(cur, kiosk_u, kiosk_password, "kiosk", "Campus Attendance Kiosk", created_at)

            fac_u = os.getenv("FACULTY_USERNAME", "").strip().lower()
            fac_pw = str(os.getenv("FACULTY_PASSWORD") or "").strip()
            if fac_u and fac_pw:
                _sync_env_bootstrap_account(cur, fac_u, fac_pw, "faculty", "KPRIT Faculty Member", created_at)

            stu_u = os.getenv("STUDENT_USERNAME", "").strip().lower()
            stu_pw = str(os.getenv("STUDENT_PASSWORD") or "").strip()
            stu_id = str(os.getenv("STUDENT_LINKED_ID") or "").strip() or None
            if stu_u and stu_pw:
                _sync_env_bootstrap_account(
                    cur, stu_u, stu_pw, "student", "KPRIT Student", created_at,
                    linked_student_id=stu_id,
                )

        conn.commit()
    finally:
        conn.close()


def verify_user(username: str, password: str) -> dict:
    """
    Verifies user credentials against SQLite user registry with rate-limiting and active status checks.
    Returns user profile dict if valid (without password_hash or salt), else None.
    """
    init_auth_db()
    if not username or not password:
        return None

    uname = str(username).strip().lower()
    if get_login_lockout_remaining(uname) > 0:
        return None

    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT username, password_hash, salt, role, full_name, is_active, linked_student_id
            FROM users
            WHERE username = ?
        """, (uname,))
        user = cur.fetchone()
    finally:
        conn.close()

    if not user:
        lock_sec = _record_failed_login(uname)
        log_auth_event(uname, "LOGIN_LOCKOUT" if lock_sec > 0 else "LOGIN_FAILED", details="Invalid username")
        return None

    u_name, stored_hash, salt, role, full_name, is_active, linked_student_id = user
    if not is_active:
        log_auth_event(u_name, "LOGIN_BLOCKED", role=role, details="Inactive account")
        return None

    computed_hash, _ = hash_password(password, salt)

    # Secure constant-time comparison
    if secrets.compare_digest(stored_hash, computed_hash):
        role_norm = str(role or "").strip().lower()

        if role_norm not in VALID_ROLES:
            log_auth_event(
                u_name,
                "LOGIN_BLOCKED",
                role=role,
                details="Unsupported account role",
            )
            return None

        clear_login_attempts(uname)
        log_auth_event(u_name, "LOGIN_SUCCESS", role=role_norm, details="Authenticated via PBKDF2")
        return {
            "username": u_name,
            "role": role_norm,
            "full_name": full_name,
            "linked_student_id": linked_student_id,
        }

    lock_sec = _record_failed_login(uname)
    log_auth_event(
        u_name,
        "LOGIN_LOCKOUT" if lock_sec > 0 else "LOGIN_FAILED",
        role=role,
        details="Invalid password" if lock_sec == 0 else f"Locked out for {lock_sec}s",
    )
    return None


def create_user_account(
    username: str,
    password: str,
    role: str = "faculty",
    full_name: str = "",
    linked_student_id: str = None,
    enforce_password_policy: bool = True,
    actor_role: str = "admin",
) -> dict:
    """Create a new RBAC user account safely without overwriting existing users (admin only)."""
    if not has_permission(actor_role, "manage_users"):
        return {"success": False, "message": "Authorization denied: Only administrators can create users."}
    demo_blocked = demo_write_guard("user account creation")
    if demo_blocked is not None:
        return demo_blocked
    init_auth_db()

    uname = str(username or "").strip().lower()
    role_norm = str(role or "").strip().lower()
    full_name_clean = " ".join(str(full_name or "").strip().split()) or uname
    linked_id = str(linked_student_id).strip() if linked_student_id and str(linked_student_id).strip() else None

    if not USERNAME_PATTERN.match(uname):
        return {"success": False, "message": "Username must be 3–32 characters (letters, digits, '.', '_', '-')."}
    if role_norm not in VALID_ROLES:
        return {"success": False, "message": f"Invalid role '{role}'. Must be one of {VALID_ROLES}."}
    if role_norm == "student" and not linked_id:
        return {"success": False, "message": "Student accounts must be linked to a Student ID."}

    if enforce_password_policy:
        pw_ok, pw_msg = validate_password_strength(password)
        if not pw_ok:
            return {"success": False, "message": pw_msg}
    elif not password:
        return {"success": False, "message": "Password cannot be empty."}

    conn = get_db_connection()
    try:
        cur = conn.cursor()
        _ensure_users_schema(cur)

        if linked_id is not None:
            cur.execute("SELECT student_id FROM students WHERE student_id = ?", (linked_id,))
            if cur.fetchone() is None:
                return {"success": False, "message": f"Linked Student ID '{linked_id}' does not exist."}

        p_hash, salt = hash_password(password)
        created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cur.execute("""
            INSERT INTO users (username, password_hash, salt, role, full_name, created_at, is_active, linked_student_id)
            VALUES (?, ?, ?, ?, ?, ?, 1, ?)
        """, (uname, p_hash, salt, role_norm, full_name_clean, created_at, linked_id))
        conn.commit()
        log_auth_event(uname, "USER_CREATED", role=role_norm, details=f"Created by role={actor_role}")
        return {"success": True, "message": f"User '{uname}' ({role_norm}) created successfully."}
    except sqlite3.IntegrityError:
        return {"success": False, "message": f"Username '{uname}' already exists."}
    finally:
        conn.close()


def create_user(username: str, password: str, role: str = "faculty", full_name: str = "", linked_student_id: str = None) -> bool:
    """Backward-compatible wrapper returning True if user creation succeeded, else False."""
    res = create_user_account(
        username=username,
        password=password,
        role=role,
        full_name=full_name,
        linked_student_id=linked_student_id,
        enforce_password_policy=False,
    )
    return bool(res.get("success"))


def list_users(actor_role: str = "admin") -> list[dict]:
    """List all users without exposing password hashes or salts (admin only)."""
    if not has_permission(actor_role, "manage_users"):
        return []
    init_auth_db()
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT username, role, full_name, is_active, linked_student_id, created_at
            FROM users
            ORDER BY role ASC, username ASC
        """)
        rows = cur.fetchall()
        return [
            {
                "username": r[0],
                "role": r[1],
                "full_name": r[2],
                "is_active": bool(r[3]),
                "linked_student_id": r[4],
                "created_at": r[5],
            }
            for r in rows
        ]
    finally:
        conn.close()


def update_user_details(
    username: str,
    full_name: str,
    role: str,
    linked_student_id: str = None,
    actor_role: str = "admin",
) -> dict:
    """Update a user's display name, role, or linked Student ID (admin only)."""
    if not has_permission(actor_role, "manage_users"):
        return {"success": False, "message": "Authorization denied: Only administrators can modify users."}
    init_auth_db()

    uname = str(username or "").strip().lower()
    role_norm = str(role or "").strip().lower()
    full_name_clean = " ".join(str(full_name or "").strip().split())
    linked_id = str(linked_student_id).strip() if linked_student_id and str(linked_student_id).strip() else None

    if not full_name_clean:
        return {"success": False, "message": "Full name cannot be empty."}
    if role_norm not in VALID_ROLES:
        return {"success": False, "message": f"Invalid role '{role}'. Must be one of {VALID_ROLES}."}
    if uname == ADMIN_USERNAME and role_norm != "admin":
        return {"success": False, "message": "Primary administrator role cannot be changed."}
    if uname == KIOSK_USERNAME and role_norm != "kiosk":
        return {"success": False, "message": "Built-in kiosk terminal role cannot be changed."}
    if role_norm == "student" and not linked_id:
        return {"success": False, "message": "Student accounts must be linked to a Student ID."}

    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT role FROM users WHERE username = ?", (uname,))
        row = cur.fetchone()
        if row is None:
            return {"success": False, "message": f"User '{uname}' not found."}
        if row[0] == "admin" and role_norm != "admin":
            cur.execute("SELECT COUNT(*) FROM users WHERE role = 'admin' AND is_active = 1")
            if cur.fetchone()[0] <= 1:
                return {"success": False, "message": "Cannot demote the last active administrator."}
        if linked_id is not None:
            cur.execute("SELECT student_id FROM students WHERE student_id = ?", (linked_id,))
            if cur.fetchone() is None:
                return {"success": False, "message": f"Linked Student ID '{linked_id}' does not exist."}

        cur.execute("""
            UPDATE users
            SET full_name = ?, role = ?, linked_student_id = ?
            WHERE username = ?
        """, (full_name_clean, role_norm, linked_id, uname))
        conn.commit()
        log_auth_event(uname, "USER_UPDATED", role=role_norm, details=f"Updated by role={actor_role}")
        return {"success": True, "message": f"User '{uname}' updated."}
    finally:
        conn.close()


def set_user_active(username: str, is_active: bool, actor_role: str = "admin") -> dict:
    """Activate or deactivate a non-bootstrap user account (admin only)."""
    if not has_permission(actor_role, "manage_users"):
        return {"success": False, "message": "Authorization denied: Only administrators can modify user status."}
    demo_blocked = demo_write_guard("user status modification")
    if demo_blocked is not None:
        return demo_blocked
    init_auth_db()
    uname = str(username or "").strip().lower()
    if uname == ADMIN_USERNAME and not is_active:
        return {"success": False, "message": "Primary administrator account cannot be deactivated."}

    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT role FROM users WHERE username = ?", (uname,))
        row = cur.fetchone()
        if row is None:
            return {"success": False, "message": f"User '{uname}' not found."}
        if row[0] == "admin" and not is_active:
            cur.execute("SELECT COUNT(*) FROM users WHERE role = 'admin' AND is_active = 1")
            if cur.fetchone()[0] <= 1:
                return {"success": False, "message": "Cannot deactivate the last active administrator."}
        cur.execute("UPDATE users SET is_active = ? WHERE username = ?", (1 if is_active else 0, uname))
        conn.commit()
        log_auth_event(uname, "USER_STATUS_CHANGED", role=row[0], details=f"is_active={bool(is_active)}")
        return {"success": True, "message": f"User '{uname}' {'activated' if is_active else 'deactivated'}."}
    finally:
        conn.close()


def update_user_password(username: str, new_password: str, actor_role: str = "admin") -> dict:
    """Reset password for an existing user account with strength validation (admin only)."""
    if not has_permission(actor_role, "manage_users"):
        return {"success": False, "message": "Authorization denied: Only administrators can reset passwords."}
    demo_blocked = demo_write_guard("password reset")
    if demo_blocked is not None:
        return demo_blocked
    init_auth_db()
    uname = str(username or "").strip().lower()
    pw_ok, pw_msg = validate_password_strength(new_password)
    if not pw_ok:
        return {"success": False, "message": pw_msg}

    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT role FROM users WHERE username = ?", (uname,))
        row = cur.fetchone()
        if row is None:
            return {"success": False, "message": f"User '{uname}' not found."}
        p_hash, salt = hash_password(new_password)
        cur.execute("UPDATE users SET password_hash = ?, salt = ? WHERE username = ?", (p_hash, salt, uname))
        conn.commit()
        clear_login_attempts(uname)
        log_auth_event(uname, "PASSWORD_RESET", role=row[0], details=f"Reset by role={actor_role}")
        return {"success": True, "message": f"Password updated for '{uname}'."}
    finally:
        conn.close()


def delete_user(username: str, actor_role: str = "admin") -> dict:
    """Delete a non-bootstrap user account (admin only)."""
    if not has_permission(actor_role, "manage_users"):
        return {"success": False, "message": "Authorization denied: Only administrators can delete users."}
    demo_blocked = demo_write_guard("user account deletion")
    if demo_blocked is not None:
        return demo_blocked
    init_auth_db()
    uname = str(username or "").strip().lower()
    if uname in (ADMIN_USERNAME, KIOSK_USERNAME):
        return {"success": False, "message": f"Built-in system account '{uname}' cannot be deleted."}

    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("DELETE FROM users WHERE username = ?", (uname,))
        if cur.rowcount == 0:
            return {"success": False, "message": f"User '{uname}' not found."}
        conn.commit()
        clear_login_attempts(uname)
        log_auth_event(uname, "USER_DELETED", details=f"Deleted by role={actor_role}")
        return {"success": True, "message": f"User '{uname}' deleted."}
    finally:
        conn.close()


def logout(reason: str = None):
    """Clears authentication session state, stops active camera workers, and reruns cleanly."""
    uname = st.session_state.get("username")
    role = st.session_state.get("role")
    if uname:
        log_auth_event(uname, "LOGOUT", role=role, details=reason or "User signed out")
    try:
        from app.camera_worker import worker_registry
        worker_registry.stop_all()
    except Exception:
        pass
    st.session_state["authenticated"] = False
    st.session_state["username"] = None
    st.session_state["role"] = None
    st.session_state["full_name"] = None
    st.session_state["camera_active"] = False
    st.session_state.pop("active_classroom_session_id", None)
    st.session_state.pop("ses_cam_preview", None)
    st.session_state.pop("ses_cam_test_msg", None)
    st.session_state.pop("admin_cam_preview", None)
    st.session_state.pop("linked_student_id", None)
    st.session_state.pop("session_token", None)
    st.session_state.pop("login_time", None)
    st.session_state.pop("last_activity", None)
    if reason:
        st.session_state["logout_reason"] = reason
    else:
        st.session_state.pop("logout_reason", None)
    st.rerun()


def check_session_timeout(timeout_minutes: int = DEFAULT_SESSION_TIMEOUT_MINUTES) -> bool:
    """
    Checks if the active authenticated session has exceeded the inactivity threshold.
    If expired, clears session state, sets expiration warning, and returns False.
    If active, updates 'last_activity' timestamp and returns True.
    """
    if not st.session_state.get("authenticated", False):
        return True

    now_ts = datetime.now().timestamp()
    last_act = st.session_state.get("last_activity", now_ts)
    max_inactivity_sec = timeout_minutes * 60

    if (now_ts - last_act) > max_inactivity_sec:
        logout(reason=f"Session timed out due to {timeout_minutes} minutes of inactivity. Please sign in again.")
        return False

    st.session_state["last_activity"] = now_ts
    return True


def get_logo_base64() -> str:
    """Returns base64 data URI of the KPRIT logo if it exists."""
    if os.path.exists(LOGO_PATH):
        try:
            with open(LOGO_PATH, "rb") as f:
                encoded = base64.b64encode(f.read()).decode("utf-8")
                return f"data:image/png;base64,{encoded}"
        except Exception:
            return ""
    return ""


def get_campus_photo_base64() -> tuple[str, str]:
    """Return `(data_uri, filename)` when an authorized KPRIT campus asset exists."""
    assets_dir = os.path.dirname(LOGO_PATH)
    for fname, mime in (
        ("kprit_campus.jpg", "image/jpeg"),
        ("kprit_campus.jpeg", "image/jpeg"),
        ("kprit_campus.png", "image/png"),
        ("kprit_campus.webp", "image/webp"),
    ):
        candidate = os.path.join(assets_dir, fname)
        if os.path.exists(candidate):
            try:
                with open(candidate, "rb") as f:
                    encoded = base64.b64encode(f.read()).decode("utf-8")
                    return f"data:{mime};base64,{encoded}", fname
            except Exception:
                return "", ""
    return "", ""


def render_html(content: str):
    """
    Renders raw HTML or SVG safely in Streamlit without CommonMark code-block escaping.
    Uses native st.html if supported (Streamlit 1.34+), falling back to stripped st.markdown.
    """
    clean_content = textwrap.dedent(content).strip()
    if hasattr(st, "html"):
        st.html(clean_content)
    else:
        st.markdown(clean_content, unsafe_allow_html=True)


def render_login_screen():
    """
    Renders an enterprise-grade biometric authentication portal for KPRIT.
    Features:
    - Dedicated full-width canvas with hidden sidebar
    - Balanced, responsive two-column SaaS layout
    - Native SVG biometric face scanner illustration
    - Lucide vector eye / eye-off password visibility toggle without 'visibility' text
    - High-contrast inputs and unified elevated login card
    """
    try:
        init_auth_db()
    except AuthenticationConfigurationError as e:
        render_html(f"""
        <div style="background: rgba(239, 68, 68, 0.15); border: 1.5px solid rgba(239, 68, 68, 0.4); border-radius: 12px; padding: 1.5rem; margin: 2rem auto; max-width: 650px; color: #fca5a5; font-size: 0.92rem; line-height: 1.6; text-align: left;">
            <div style="font-weight: 700; color: #ef4444; font-size: 1.15rem; margin-bottom: 8px; display: flex; align-items: center; gap: 8px;">
                <span>🚨</span> Authentication Configuration Error
            </div>
            <div>{e}</div>
            <div style="margin-top: 12px; padding-top: 10px; border-top: 1px solid rgba(239, 68, 68, 0.25); font-size: 0.82rem; color: #cbd5e1;">
                💡 <b>Resolution:</b> Set <code>ADMIN_PASSWORD</code> and <code>KIOSK_PASSWORD</code> in your <code>.env</code> file or host environment before starting the portal.
            </div>
        </div>
        """)
        st.stop()

    # Injected Enterprise CSS Stylesheet
    render_html("""
    <style>
        @import url('https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700;800&display=swap');
        @import url('https://fonts.googleapis.com/css2?family=Material+Symbols+Rounded:opsz,wght,FILL,GRAD@20..48,100..700,0..1,-50..200');

        /* Login Screen Only: Hide sidebar, expand toggle, and Streamlit Deploy toolbar */
        [data-testid="stSidebar"],
        [data-testid="stSidebarCollapseButton"],
        [data-testid="stExpandSidebarButton"],
        [data-testid="collapsedControl"],
        [data-testid="stAppDeployButton"],
        [data-testid="stToolbarActions"] {
            display: none !important;
            visibility: hidden !important;
        }

        #MainMenu, footer {
            visibility: hidden !important;
            height: 0 !important;
        }

        /* Dark Navy Canvas */
        @keyframes kpritFadeSlideUp {
            from { opacity: 0; transform: translateY(14px); }
            to { opacity: 1; transform: translateY(0); }
        }
        @keyframes kpritGradientShift {
            0% { background-position: 0% 50%; }
            50% { background-position: 100% 50%; }
            100% { background-position: 0% 50%; }
        }
        @keyframes kpritFloatParticle {
            0%, 100% { transform: translateY(0px) translateX(0px); opacity: 0.35; }
            50% { transform: translateY(-16px) translateX(8px); opacity: 0.72; }
        }
        @keyframes kpritLogoSpinY {
            0% {
                transform: rotateY(0deg);
                filter: drop-shadow(0 0 5px rgba(6, 182, 212, 0.22));
            }
            50% {
                transform: rotateY(180deg);
                filter: drop-shadow(0 0 14px rgba(34, 211, 238, 0.58));
            }
            100% {
                transform: rotateY(360deg);
                filter: drop-shadow(0 0 5px rgba(6, 182, 212, 0.22));
            }
        }
        @keyframes kpritRingSpin {
            from { transform: translate(-50%, -50%) rotate(0deg); }
            to { transform: translate(-50%, -50%) rotate(360deg); }
        }
        @keyframes kpritRingSpinReverse {
            from { transform: translate(-50%, -50%) rotate(360deg); }
            to { transform: translate(-50%, -50%) rotate(0deg); }
        }
        @keyframes kpritScanBeam {
            0% { top: 10%; opacity: 0.18; }
            15% { opacity: 0.95; }
            50% { top: 84%; opacity: 1; }
            85% { opacity: 0.95; }
            100% { top: 10%; opacity: 0.18; }
        }
        @keyframes kpritFaceGlowPulse {
            0%, 100% {
                filter: drop-shadow(0 0 8px rgba(34, 211, 238, 0.35));
                opacity: 0.94;
            }
            50% {
                filter: drop-shadow(0 0 18px rgba(56, 189, 248, 0.68));
                opacity: 1;
            }
        }
        @keyframes kpritScannerDot {
            0%, 100% { transform: translateY(0px) scale(0.9); opacity: 0.35; }
            50% { transform: translateY(-10px) scale(1.15); opacity: 0.85; }
        }

        .stApp {
            background: radial-gradient(circle at 12% 18%, rgba(37, 99, 235, 0.24) 0%, transparent 45%),
                        radial-gradient(circle at 86% 80%, rgba(6, 182, 212, 0.18) 0%, transparent 44%),
                        linear-gradient(135deg, #0B1220 0%, #14213D 55%, #0B1220 100%) !important;
            background-size: 160% 160% !important;
            animation: kpritGradientShift 18s ease infinite;
            font-family: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif !important;
            min-height: 100vh;
            position: relative;
        }

        .kprit-particles {
            position: fixed;
            inset: 0;
            pointer-events: none;
            overflow: hidden;
            z-index: 0;
        }
        .kprit-particle {
            position: absolute;
            border-radius: 9999px;
            background: radial-gradient(circle, rgba(6, 182, 212, 0.55) 0%, rgba(37, 99, 235, 0.1) 70%, transparent 100%);
            animation: kpritFloatParticle 9s ease-in-out infinite;
        }

        /* Responsive Container */
        .block-container {
            max-width: 1220px !important;
            padding-top: 2.2rem !important;
            padding-bottom: 2.5rem !important;
            padding-left: 2rem !important;
            padding-right: 2rem !important;
            position: relative;
            z-index: 1;
            animation: kpritFadeSlideUp 0.45s cubic-bezier(0.16, 1, 0.3, 1) both;
        }

        /* Typography & Badges */
        .inst-badge {
            display: inline-flex;
            align-items: center;
            gap: 6px;
            background: rgba(37, 99, 235, 0.16);
            color: #60a5fa;
            border: 1px solid rgba(59, 130, 246, 0.35);
            padding: 4px 12px;
            border-radius: 9999px;
            font-size: 0.72rem;
            font-weight: 700;
            letter-spacing: 0.06em;
            text-transform: uppercase;
            margin-bottom: 0.4rem;
        }

        .hero-title {
            color: #ffffff;
            font-size: 2.15rem;
            font-weight: 800;
            line-height: 1.22;
            letter-spacing: -0.025em;
            margin-top: 0.2rem;
            margin-bottom: 0.75rem;
        }

        .gradient-accent {
            background: linear-gradient(135deg, #38bdf8 0%, #2563eb 100%);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
        }

        .hero-desc {
            color: #94a3b8;
            font-size: 0.92rem;
            line-height: 1.6;
            margin-bottom: 1.25rem;
        }

        /* Fixed Rectangular KPRIT Logo Box + Smooth 3D Y-Axis Rotation */
        .kprit-logo-box {
            background: rgba(255, 255, 255, 0.96);
            padding: 8px 10px;
            border-radius: 14px;
            border: 1.5px solid rgba(6, 182, 212, 0.48);
            box-shadow: 0 8px 20px rgba(0, 0, 0, 0.35), 0 0 16px rgba(6, 182, 212, 0.18);
            display: inline-flex;
            align-items: center;
            justify-content: center;
            flex-shrink: 0;
            perspective: 720px;
            transition: border-color 0.25s ease, box-shadow 0.25s ease;
        }
        .kprit-logo-box:hover {
            border-color: rgba(34, 211, 238, 0.85);
            box-shadow: 0 10px 24px rgba(0, 0, 0, 0.42), 0 0 22px rgba(34, 211, 238, 0.42);
        }
        .kprit-logo-spin {
            width: 68px;
            height: 78px;
            object-fit: contain;
            display: block;
            transform-style: preserve-3d;
            backface-visibility: visible;
            animation: kpritLogoSpinY 9s cubic-bezier(0.45, 0.05, 0.55, 0.95) infinite;
            will-change: transform, filter;
        }
        .kprit-logo-box:hover .kprit-logo-spin {
            filter: drop-shadow(0 0 18px rgba(34, 211, 238, 0.78));
        }

        /* Futuristic AI Face Scanner Panel */
        .biometric-scanner-panel {
            position: relative;
            display: grid;
            grid-template-columns: minmax(185px, 215px) 1fr;
            gap: 1rem;
            align-items: center;
            margin-bottom: 1.25rem;
            padding: 1rem 1.15rem;
            border-radius: 14px;
            background:
                radial-gradient(circle at 28% 50%, rgba(37, 99, 235, 0.24) 0%, rgba(7, 17, 36, 0.92) 62%),
                linear-gradient(135deg, #071124 0%, #0b1730 55%, #071124 100%);
            border: 1px solid rgba(34, 211, 238, 0.34);
            box-shadow: 0 14px 32px -10px rgba(0, 0, 0, 0.7), inset 0 0 28px rgba(37, 99, 235, 0.14);
            overflow: hidden;
        }
        .kprit-scanner-stage {
            position: relative;
            width: 196px;
            height: 196px;
            margin: 0 auto;
            border-radius: 12px;
            background: radial-gradient(circle at 50% 50%, rgba(34, 211, 238, 0.11) 0%, rgba(7, 17, 36, 0.55) 70%, transparent 100%);
            display: flex;
            align-items: center;
            justify-content: center;
            overflow: hidden;
        }
        .kprit-scanner-ring {
            position: absolute;
            top: 50%;
            left: 50%;
            width: 176px;
            height: 176px;
            border-radius: 9999px;
            border: 1.5px dashed rgba(34, 211, 238, 0.52);
            border-top-color: #38bdf8;
            border-right-color: rgba(37, 99, 235, 0.75);
            animation: kpritRingSpin 14s linear infinite;
            pointer-events: none;
        }
        .kprit-scanner-ring-inner {
            position: absolute;
            top: 50%;
            left: 50%;
            width: 152px;
            height: 152px;
            border-radius: 9999px;
            border: 1px solid rgba(56, 189, 248, 0.25);
            border-left-color: rgba(34, 211, 238, 0.75);
            animation: kpritRingSpinReverse 10s linear infinite;
            pointer-events: none;
        }
        .kprit-face-mesh-img {
            position: relative;
            z-index: 2;
            width: 138px;
            height: 156px;
            object-fit: contain;
            display: block;
            animation: kpritFaceGlowPulse 3.6s ease-in-out infinite;
        }
        .kprit-scan-beam {
            position: absolute;
            left: 16%;
            right: 16%;
            height: 3px;
            z-index: 3;
            border-radius: 9999px;
            background: linear-gradient(90deg, transparent 0%, #22d3ee 25%, #67e8f9 50%, #3b82f6 75%, transparent 100%);
            box-shadow: 0 0 12px 2px rgba(34, 211, 238, 0.75), 0 0 24px 4px rgba(37, 99, 235, 0.45);
            animation: kpritScanBeam 3.2s ease-in-out infinite;
            pointer-events: none;
        }
        .kprit-scan-dot {
            position: absolute;
            border-radius: 9999px;
            background: rgba(56, 189, 248, 0.85);
            box-shadow: 0 0 8px rgba(34, 211, 238, 0.8);
            animation: kpritScannerDot 4.5s ease-in-out infinite;
            pointer-events: none;
            z-index: 1;
        }
        .kprit-tech-panel {
            display: flex;
            flex-direction: column;
            gap: 0.45rem;
            min-width: 0;
        }
        .kprit-tech-header {
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 8px;
            flex-wrap: wrap;
        }
        .kprit-tech-title {
            font-size: 0.76rem;
            font-weight: 700;
            letter-spacing: 0.07em;
            text-transform: uppercase;
            color: #38bdf8;
        }
        .kprit-tech-status {
            font-size: 0.7rem;
            font-weight: 700;
            color: #34d399;
            letter-spacing: 0.05em;
        }
        .kprit-tech-list {
            display: grid;
            grid-template-columns: 1fr;
            gap: 0.32rem;
            margin: 0;
            padding: 0;
            list-style: none;
        }
        .kprit-tech-item {
            display: flex;
            justify-content: space-between;
            align-items: center;
            gap: 8px;
            font-size: 0.75rem;
            line-height: 1.35;
            color: #cbd5e1;
            padding: 0.24rem 0.5rem;
            border-radius: 6px;
            background: rgba(15, 23, 42, 0.62);
            border: 1px solid rgba(56, 189, 248, 0.14);
        }
        .kprit-tech-key {
            color: #94a3b8;
            font-weight: 500;
        }
        .kprit-tech-val {
            color: #e0f2fe;
            font-weight: 600;
            text-align: right;
        }

        /* 4 Feature Highlights Grid */
        .features-grid {
            display: grid;
            grid-template-columns: repeat(2, 1fr);
            gap: 0.85rem;
        }
        .feature-card {
            background: rgba(20, 33, 61, 0.62);
            backdrop-filter: blur(10px);
            -webkit-backdrop-filter: blur(10px);
            border: 1px solid rgba(255, 255, 255, 0.10);
            border-radius: 12px;
            padding: 0.88rem 1rem;
            transition: transform 0.22s ease, border-color 0.22s ease, box-shadow 0.22s ease, background 0.22s ease;
        }
        .feature-card:hover {
            border-color: rgba(6, 182, 212, 0.45);
            background: rgba(20, 33, 61, 0.84);
            transform: translateY(-3px);
            box-shadow: 0 12px 24px -10px rgba(6, 182, 212, 0.25);
        }
        .campus-placeholder-card {
            background: rgba(11, 18, 32, 0.72);
            backdrop-filter: blur(10px);
            -webkit-backdrop-filter: blur(10px);
            border: 1px dashed rgba(6, 182, 212, 0.42);
            border-radius: 12px;
            padding: 0.85rem 1rem;
            margin-top: 0.9rem;
            color: #cbd5e1;
            font-size: 0.79rem;
            line-height: 1.48;
        }
        .feature-title {
            display: flex;
            align-items: center;
            gap: 7px;
            font-size: 0.84rem;
            font-weight: 700;
            color: #f1f5f9;
            margin-bottom: 3px;
        }
        .feature-desc {
            font-size: 0.76rem;
            color: #94a3b8;
            line-height: 1.45;
        }

        /* Unified Glassmorphism Authentication Card */
        [data-testid="stForm"] {
            background: rgba(11, 18, 32, 0.78) !important;
            backdrop-filter: blur(18px) !important;
            -webkit-backdrop-filter: blur(18px) !important;
            border: 1px solid rgba(255, 255, 255, 0.14) !important;
            border-radius: 18px !important;
            padding: 2.2rem 2rem !important;
            box-shadow: 0 25px 50px -12px rgba(0, 0, 0, 0.78), 0 0 0 1px rgba(6, 182, 212, 0.14) !important;
            transition: border-color 0.25s ease, box-shadow 0.25s ease !important;
        }
        [data-testid="stForm"]:hover {
            border-color: rgba(6, 182, 212, 0.34) !important;
        }

        .card-pill {
            display: inline-flex;
            align-items: center;
            gap: 5px;
            background: rgba(37, 99, 235, 0.16);
            color: #60a5fa;
            border: 1px solid rgba(59, 130, 246, 0.35);
            font-size: 0.72rem;
            font-weight: 700;
            padding: 4px 11px;
            border-radius: 9999px;
            letter-spacing: 0.05em;
            text-transform: uppercase;
            margin-bottom: 0.75rem;
        }

        .card-title {
            color: #ffffff !important;
            font-size: 1.45rem !important;
            font-weight: 700 !important;
            letter-spacing: -0.02em !important;
            margin-top: 0 !important;
            margin-bottom: 0.35rem !important;
        }

        .card-sub {
            color: #94a3b8 !important;
            font-size: 0.86rem !important;
            margin-bottom: 0 !important;
            line-height: 1.45 !important;
        }

        /* High-Contrast Inputs */
        [data-testid="stTextInput"] label,
        [data-testid="stTextInput"] label p,
        [data-testid="stTextInput"] label span {
            color: #f1f5f9 !important;
            font-size: 0.83rem !important;
            font-weight: 600 !important;
            margin-bottom: 6px !important;
        }

        [data-baseweb="input"] {
            background-color: #ffffff !important;
            border: 1.5px solid #cbd5e1 !important;
            border-radius: 10px !important;
            transition: all 0.2s ease !important;
            height: 44px !important;
            box-shadow: 0 1px 2px 0 rgba(0, 0, 0, 0.05) !important;
        }

        [data-baseweb="input"]:focus-within {
            border-color: #2563eb !important;
            box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.28) !important;
        }

        [data-baseweb="input"] input {
            color: #0f172a !important;
            font-size: 0.92rem !important;
            font-weight: 500 !important;
            padding: 0.6rem 0.95rem !important;
            padding-right: 42px !important;
            background: transparent !important;
        }

        [data-baseweb="input"] input::placeholder {
            color: #94a3b8 !important;
            font-weight: 400 !important;
        }

        /* -------------------------------------------------------------
           REMOVE UNWANTED 'PRESS ENTER TO SUBMIT FORM' HELPER
           Hides Streamlit's InputInstructions helper tag beside inputs
           while strictly preserving native Enter-key form submission
           ------------------------------------------------------------- */
        [data-testid="InputInstructions"] {
            display: none !important;
            visibility: hidden !important;
            height: 0 !important;
            width: 0 !important;
            overflow: hidden !important;
        }

        /* -------------------------------------------------------------
           LUCIDE EYE-ICON PASSWORD VISIBILITY TOGGLE FIX
           Completely replaces the raw ligature word 'visibility' with an SVG icon
           ------------------------------------------------------------- */
        [data-testid="stTextInput"] button,
        [data-baseweb="input"] button {
            background: transparent !important;
            border: none !important;
            box-shadow: none !important;
            width: 34px !important;
            height: 34px !important;
            padding: 0 !important;
            margin: 0 !important;
            margin-right: 6px !important;
            cursor: pointer !important;
            display: inline-flex !important;
            align-items: center !important;
            justify-content: center !important;
            position: relative !important;
            color: transparent !important;
            font-size: 0 !important;
            outline: none !important;
        }

        /* Suppress any raw ligature text such as 'visibility' */
        [data-testid="stTextInput"] button *,
        [data-baseweb="input"] button * {
            display: none !important;
            visibility: hidden !important;
            font-size: 0 !important;
            line-height: 0 !important;
            color: transparent !important;
            width: 0 !important;
            height: 0 !important;
            overflow: hidden !important;
        }

        /* Closed-Eye Icon (Lucide Eye-Off) when password is masked */
        [data-testid="stTextInput"] button::after,
        [data-baseweb="input"] button::after {
            content: '' !important;
            display: inline-block !important;
            width: 20px !important;
            height: 20px !important;
            background-repeat: no-repeat !important;
            background-position: center !important;
            background-size: 19px 19px !important;
            background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='24' height='24' viewBox='0 0 24 24' fill='none' stroke='%2364748b' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M9.88 9.88a3 3 0 1 0 4.24 4.24'/%3E%3Cpath d='M10.73 5.08A10.43 10.43 0 0 1 12 5c7 0 10 7 10 7a13.16 13.16 0 0 1-1.67 2.68'/%3E%3Cpath d='M6.61 6.61A13.526 13.526 0 0 0 2 12s3 7 10 7a9.74 9.74 0 0 0 5.39-1.61'/%3E%3Cline x1='2' x2='22' y1='2' y2='22'/%3E%3C/svg%3E") !important;
            opacity: 0.75 !important;
            transition: opacity 0.15s ease, transform 0.15s ease !important;
        }

        /* Open-Eye Icon (Lucide Eye in Royal Blue) when password is unmasked */
        [data-testid="stTextInput"]:has(input[type="text"]) button::after,
        [data-baseweb="input"]:has(input[type="text"]) button::after,
        [data-testid="stTextInput"] button[aria-label*="Hide"]::after,
        [data-baseweb="input"] button[aria-label*="Hide"]::after,
        [data-testid="stTextInput"] button[title*="Hide"]::after,
        [data-baseweb="input"] button[title*="Hide"]::after {
            background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='24' height='24' viewBox='0 0 24 24' fill='none' stroke='%232563eb' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M2 12s3-7 10-7 10 7 10 7-3 7-10 7-10-7-10-7Z'/%3E%3Ccircle cx='12' cy='12' r='3'/%3E%3C/svg%3E") !important;
            opacity: 1 !important;
        }

        [data-testid="stTextInput"] button:hover::after,
        [data-baseweb="input"] button:hover::after {
            opacity: 1 !important;
            transform: scale(1.1) !important;
        }

        /* Full-Width Royal Blue Login Button */
        [data-testid="stFormSubmitButton"] button,
        .stButton button[kind="primary"],
        .stButton button {
            background: linear-gradient(135deg, #2563eb 0%, #1d4ed8 100%) !important;
            color: #ffffff !important;
            font-weight: 600 !important;
            font-size: 0.96rem !important;
            padding: 0.72rem 1.25rem !important;
            border-radius: 10px !important;
            border: 1px solid rgba(255, 255, 255, 0.15) !important;
            box-shadow: 0 4px 14px 0 rgba(37, 99, 235, 0.45) !important;
            transition: all 0.2s ease !important;
            width: 100% !important;
            margin-top: 0.6rem !important;
            cursor: pointer !important;
        }
        [data-testid="stFormSubmitButton"] button:hover,
        .stButton button:hover {
            background: linear-gradient(135deg, #1d4ed8 0%, #1e40af 100%) !important;
            box-shadow: 0 6px 20px 0 rgba(37, 99, 235, 0.6) !important;
            transform: translateY(-1px) !important;
        }

        /* Evaluation Credentials Box */
        .eval-box {
            background: rgba(15, 23, 42, 0.85);
            border: 1px solid rgba(255, 255, 255, 0.1);
            border-radius: 12px;
            padding: 1rem 1.15rem;
            margin-top: 1.25rem;
            box-shadow: 0 4px 12px rgba(0, 0, 0, 0.25);
        }
        .eval-title {
            font-size: 0.74rem;
            font-weight: 700;
            color: #94a3b8;
            text-transform: uppercase;
            letter-spacing: 0.06em;
            margin-bottom: 0.6rem;
            display: flex;
            align-items: center;
            gap: 6px;
        }
        .eval-row {
            display: flex;
            justify-content: space-between;
            align-items: center;
            font-size: 0.82rem;
            color: #cbd5e1;
            margin-bottom: 0.45rem;
        }
        .eval-role {
            color: #94a3b8;
            font-weight: 500;
        }
        .eval-badge {
            background: rgba(30, 41, 59, 0.95);
            color: #38bdf8;
            padding: 2px 8px;
            border-radius: 4px;
            font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
            font-size: 0.78rem;
            border: 1px solid rgba(56, 189, 248, 0.28);
        }

        /* Security Footer */
        .security-footer {
            text-align: center;
            font-size: 0.72rem;
            color: #64748b;
            margin-top: 1.15rem;
            line-height: 1.5;
        }

        @media (max-width: 960px) {
            .block-container {
                padding-left: 1rem !important;
                padding-right: 1rem !important;
            }
            .hero-title {
                font-size: 1.75rem !important;
            }
            .features-grid {
                grid-template-columns: 1fr !important;
            }
            .biometric-scanner-panel {
                grid-template-columns: 1fr !important;
                text-align: left;
            }
            .kprit-scanner-stage {
                width: 172px;
                height: 172px;
            }
            .kprit-scanner-ring {
                width: 156px;
                height: 156px;
            }
            .kprit-scanner-ring-inner {
                width: 134px;
                height: 134px;
            }
            .kprit-face-mesh-img {
                width: 122px;
                height: 138px;
            }
            [data-testid="stHorizontalBlock"] {
                flex-direction: column-reverse !important;
                gap: 1.5rem !important;
            }
            [data-testid="stHorizontalBlock"] > [data-testid="stColumn"],
            [data-testid="stHorizontalBlock"] > [data-testid="column"] {
                width: 100% !important;
                min-width: 0 !important;
                flex: 1 1 100% !important;
            }
            [data-testid="stForm"] {
                padding: 1.5rem 1.25rem !important;
            }
        }
        @media (prefers-reduced-motion: reduce) {
            *, *::before, *::after {
                animation-duration: 0.01ms !important;
                animation-iteration-count: 1 !important;
                transition-duration: 0.01ms !important;
            }
        }
    </style>
    """)

    campus_uri, campus_file = get_campus_photo_base64()
    if campus_uri:
        render_html(f"""
        <style>
            .stApp {{
                background:
                    linear-gradient(135deg, rgba(11, 18, 32, 0.78) 0%, rgba(20, 33, 61, 0.68) 50%, rgba(11, 18, 32, 0.84) 100%),
                    radial-gradient(circle at 18% 20%, rgba(37, 99, 235, 0.22), transparent 48%),
                    radial-gradient(circle at 82% 80%, rgba(6, 182, 212, 0.18), transparent 44%),
                    url("{campus_uri}") center/cover no-repeat fixed !important;
            }}
        </style>
        """)

    # Subtle decorative light particles (non-interactive, honors reduced motion)
    render_html("""
    <div class="kprit-particles" aria-hidden="true">
        <div class="kprit-particle" style="width:10px;height:10px;top:16%;left:9%;animation-delay:0s;"></div>
        <div class="kprit-particle" style="width:14px;height:14px;top:72%;left:6%;animation-delay:2.2s;"></div>
        <div class="kprit-particle" style="width:8px;height:8px;top:24%;left:46%;animation-delay:4.1s;"></div>
        <div class="kprit-particle" style="width:12px;height:12px;top:82%;left:52%;animation-delay:1.4s;"></div>
        <div class="kprit-particle" style="width:9px;height:9px;top:14%;left:90%;animation-delay:3.3s;"></div>
    </div>
    """)

    # Balanced Two-Column Layout
    col_left, col_right = st.columns([1.18, 1], gap="large")

    # ==================================================
    # LEFT SECTION – Branding, Visual Identity & Features
    # ==================================================
    with col_left:
        logo_data = get_logo_base64()
        logo_html = (
            f'<div class="kprit-logo-box">'
            f'<img class="kprit-logo-spin" src="{logo_data}" alt="KPRIT Logo" />'
            f'</div>'
        ) if logo_data else ''

        render_html(f"""
        <div style="display: flex; align-items: center; gap: 14px; margin-bottom: 1.1rem;">
            {logo_html}
            <div>
                <div style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 0.35rem;">
                    <span class="inst-badge" style="margin-bottom: 0;">🏛️ KPRIT • UGC AUTONOMOUS</span>
                    <span class="inst-badge" style="background: rgba(16, 185, 129, 0.16); color: #34d399; border-color: rgba(16, 185, 129, 0.4); margin-bottom: 0;">🔒 HTTPS SECURE (TLS 1.3)</span>
                </div>
                <div style="font-size: 1.02rem; font-weight: 700; color: #f8fafc; letter-spacing: -0.01em;">
                    KOMMURI PRATAP REDDY INSTITUTE OF TECHNOLOGY
                </div>
                <div style="font-size: 0.8rem; color: #94a3b8; font-weight: 500;">
                    Department of CSE (Data Science / AI & ML) • Hyderabad
                </div>
            </div>
        </div>
        """)

        # Headline & Professional Description
        render_html("""
        <h1 class="hero-title">
            <span class="gradient-accent">SMART CLASSROOM</span><br>
            ATTENDANCE
        </h1>
        <div style="font-size:0.95rem; font-weight:700; color:#06B6D4; letter-spacing:0.04em; text-transform:uppercase; margin-bottom:0.55rem;">
            AI-Powered Automated Attendance Management System
        </div>
        <p class="hero-desc">
            Role-based institutional platform for Admin, Faculty, and Students — uniting multi-face 512-D InsightFace recognition, authorized KPRIT classroom cameras, cohort-scoped verification, and auditable session analytics.
        </p>
        """)

        # Futuristic AI Wireframe Face Scanner (Watermark-free inline SVG + CSS beam/ring/particle animations)
        _face_wireframe_svg = """<svg viewBox="0 0 200 220" width="200" height="220" xmlns="http://www.w3.org/2000/svg">
            <defs>
                <linearGradient id="face-wire" x1="0" y1="0" x2="1" y2="1">
                    <stop offset="0%" stop-color="#67e8f9"/>
                    <stop offset="55%" stop-color="#38bdf8"/>
                    <stop offset="100%" stop-color="#2563eb"/>
                </linearGradient>
                <radialGradient id="face-core" cx="50%" cy="46%" r="50%">
                    <stop offset="0%" stop-color="rgba(34, 211, 238, 0.24)"/>
                    <stop offset="100%" stop-color="rgba(37, 99, 235, 0)"/>
                </radialGradient>
            </defs>
            <ellipse cx="100" cy="108" rx="64" ry="84" fill="url(#face-core)"/>
            <!-- Outer upright head wireframe -->
            <path d="M 100 22 C 64 22 44 50 42 86 C 40 120 50 156 70 178 C 82 191 91 197 100 197 C 109 197 118 191 130 178 C 150 156 160 120 158 86 C 156 50 136 22 100 22 Z"
                  fill="none" stroke="url(#face-wire)" stroke-width="2"/>
            <!-- Forehead & facial symmetry wireframe mesh -->
            <path d="M 62 52 L 100 34 L 138 52 M 48 82 L 74 68 L 100 72 L 126 68 L 152 82"
                  fill="none" stroke="rgba(56, 189, 248, 0.52)" stroke-width="1.2"/>
            <line x1="100" y1="22" x2="100" y2="197" stroke="rgba(34, 211, 238, 0.35)" stroke-width="1" stroke-dasharray="3 3"/>
            <!-- Brows & eye sockets -->
            <path d="M 56 80 Q 73 72 88 80" fill="none" stroke="#67e8f9" stroke-width="1.6"/>
            <path d="M 112 80 Q 127 72 144 80" fill="none" stroke="#67e8f9" stroke-width="1.6"/>
            <ellipse cx="73" cy="92" rx="13" ry="6.5" fill="rgba(34, 211, 238, 0.14)" stroke="#22d3ee" stroke-width="1.5"/>
            <ellipse cx="127" cy="92" rx="13" ry="6.5" fill="rgba(34, 211, 238, 0.14)" stroke="#22d3ee" stroke-width="1.5"/>
            <circle cx="73" cy="92" r="3.2" fill="#67e8f9"/>
            <circle cx="127" cy="92" r="3.2" fill="#67e8f9"/>
            <!-- Cheekbone & nose bridge geometry -->
            <path d="M 46 106 L 73 92 L 100 124 L 127 92 L 154 106" fill="none" stroke="rgba(56, 189, 248, 0.55)" stroke-width="1.2"/>
            <path d="M 100 72 L 94 122 L 100 128 L 106 122 L 100 72" fill="rgba(34, 211, 238, 0.10)" stroke="#38bdf8" stroke-width="1.4"/>
            <path d="M 48 128 L 72 126 L 100 128 L 128 126 L 152 128" fill="none" stroke="rgba(56, 189, 248, 0.45)" stroke-width="1.1"/>
            <!-- Mouth & jaw contour triangulation -->
            <path d="M 78 148 Q 100 140 122 148 Q 100 158 78 148 Z" fill="rgba(34, 211, 238, 0.12)" stroke="#22d3ee" stroke-width="1.4"/>
            <path d="M 54 142 L 78 148 L 80 182 M 146 142 L 122 148 L 120 182 M 78 148 L 100 194 L 122 148"
                  fill="none" stroke="rgba(56, 189, 248, 0.48)" stroke-width="1.15"/>
            <!-- Facial landmark nodes -->
            <circle cx="100" cy="34" r="2.6" fill="#67e8f9"/>
            <circle cx="62" cy="52" r="2.5" fill="#38bdf8"/>
            <circle cx="138" cy="52" r="2.5" fill="#38bdf8"/>
            <circle cx="73" cy="92" r="2.2" fill="#e0f2fe"/>
            <circle cx="127" cy="92" r="2.2" fill="#e0f2fe"/>
            <circle cx="100" cy="126" r="3" fill="#22d3ee"/>
            <circle cx="78" cy="148" r="2.6" fill="#38bdf8"/>
            <circle cx="122" cy="148" r="2.6" fill="#38bdf8"/>
            <circle cx="100" cy="172" r="2.4" fill="#67e8f9"/>
            <circle cx="100" cy="195" r="2.8" fill="#22d3ee"/>
        </svg>"""
        _face_wireframe_b64 = base64.b64encode(_face_wireframe_svg.encode("utf-8")).decode("utf-8")
        render_html(f"""
        <div class="biometric-scanner-panel">
            <div class="kprit-scanner-stage" aria-label="AI Facial Recognition Scanner">
                <div class="kprit-scanner-ring" aria-hidden="true"></div>
                <div class="kprit-scanner-ring-inner" aria-hidden="true"></div>
                <span class="kprit-scan-dot" style="width:4px;height:4px;top:18%;left:20%;animation-delay:0.2s;" aria-hidden="true"></span>
                <span class="kprit-scan-dot" style="width:5px;height:5px;top:24%;right:16%;animation-delay:1.1s;" aria-hidden="true"></span>
                <span class="kprit-scan-dot" style="width:4px;height:4px;bottom:22%;left:18%;animation-delay:2.0s;" aria-hidden="true"></span>
                <span class="kprit-scan-dot" style="width:4px;height:4px;bottom:18%;right:22%;animation-delay:0.8s;" aria-hidden="true"></span>
                <img class="kprit-face-mesh-img" src="data:image/svg+xml;base64,{_face_wireframe_b64}" alt="AI Wireframe Facial Recognition Scanner" />
                <div class="kprit-scan-beam" aria-hidden="true"></div>
            </div>
            <div class="kprit-tech-panel">
                <div class="kprit-tech-header">
                    <span class="kprit-tech-title">● Biometric Pipeline</span>
                    <span class="kprit-tech-status">● ENGINE READY</span>
                </div>
                <ul class="kprit-tech-list">
                    <li class="kprit-tech-item"><span class="kprit-tech-key">Model Pack</span><span class="kprit-tech-val">InsightFace buffalo_l</span></li>
                    <li class="kprit-tech-item"><span class="kprit-tech-key">Embeddings</span><span class="kprit-tech-val">ArcFace 512-D</span></li>
                    <li class="kprit-tech-item"><span class="kprit-tech-key">Face Detector</span><span class="kprit-tech-val">SCRFD-10GF</span></li>
                    <li class="kprit-tech-item"><span class="kprit-tech-key">Inference</span><span class="kprit-tech-val">ONNX Runtime CPU</span></li>
                    <li class="kprit-tech-item"><span class="kprit-tech-key">Matching</span><span class="kprit-tech-val">Cosine (0.58 / 0.05)</span></li>
                    <li class="kprit-tech-item"><span class="kprit-tech-key">Stabilization</span><span class="kprit-tech-val">3-Frame Verification</span></li>
                </ul>
            </div>
        </div>
        """)

        # 4 Feature Highlights Grid
        render_html("""
        <div class="features-grid">
            <div class="feature-card">
                <div class="feature-title">
                    <span style="color: #38bdf8;">🎯</span> Face Verification
                </div>
                <div class="feature-desc">
                    512-D ArcFace template matching with SCRFD-10GF detection and margin disambiguation.
                </div>
            </div>
            <div class="feature-card">
                <div class="feature-title">
                    <span style="color: #38bdf8;">⚡</span> Automated Attendance
                </div>
                <div class="feature-desc">
                    Zero-touch live webcam kiosk processing with consecutive-frame stabilization.
                </div>
            </div>
            <div class="feature-card">
                <div class="feature-title">
                    <span style="color: #38bdf8;">⏰</span> Punctuality Analytics
                </div>
                <div class="feature-desc">
                    Real-time timetable compliance categorization (On Time / Late / Very Late).
                </div>
            </div>
            <div class="feature-card">
                <div class="feature-title">
                    <span style="color: #38bdf8;">🔒</span> Secure Management
                </div>
                <div class="feature-desc">
                    Role-based access with PBKDF2 encryption, session guards and audit logging.
                </div>
            </div>
        </div>
        """)

    # ==================================================
    # RIGHT SECTION – Unified Modern Authentication Card
    # ==================================================
    with col_right:
        logout_notice = st.session_state.get("logout_reason")
        if logout_notice:
            safe_notice = html.escape(str(logout_notice))
            render_html(f"""
            <div style="background: rgba(239, 68, 68, 0.15); border: 1px solid rgba(239, 68, 68, 0.35); border-radius: 10px; padding: 0.75rem 1rem; margin-bottom: 1rem; color: #fca5a5; font-size: 0.85rem; display: flex; align-items: center; gap: 8px;">
                <span style="font-size: 1.1rem;">⚠️</span> <span>{safe_notice}</span>
            </div>
            """)

        login_succeeded = False
        with st.form("login_form", clear_on_submit=False):
            render_html("""
            <div style="margin-bottom: 1.35rem;">
                <span class="card-pill">🏛️ KPRIT – UGC Autonomous</span>
                <h2 class="card-title">Sign In to Attendance Terminal</h2>
                <p class="card-sub">Secure access for administrators, faculty, students, and campus kiosks.</p>
            </div>
            """)

            username_input = st.text_input(
                "Username / Station ID",
                placeholder="Enter username (e.g. admin, kiosk, faculty)" if not is_public_demo_mode() else "Enter demo username (demo_admin, demo_faculty, demo_student)",
                key="login_username"
            ).strip()

            password_input = st.text_input(
                "Password",
                type="password",
                placeholder="Enter terminal password",
                key="login_password"
            )

            st.write("")
            submit_clicked = st.form_submit_button("🚀 Sign In to Dashboard", width="stretch")

            if submit_clicked:
                if not username_input or not password_input:
                    st.error("Please enter both username and password.")
                else:
                    lock_rem = get_login_lockout_remaining(username_input)
                    if lock_rem > 0:
                        st.error(f"🔒 Too many failed login attempts. Try again in {lock_rem}s.")
                    else:
                        with st.spinner("Authenticating credentials..."):
                            user_profile = verify_user(username_input, password_input)
                            if user_profile:
                                now_ts = datetime.now().timestamp()
                                st.session_state["authenticated"] = True
                                st.session_state["session_token"] = secrets.token_urlsafe(32)
                                st.session_state["username"] = user_profile["username"]
                                st.session_state["role"] = user_profile["role"]
                                st.session_state["full_name"] = user_profile["full_name"]
                                st.session_state["linked_student_id"] = user_profile.get("linked_student_id")
                                st.session_state["login_time"] = now_ts
                                st.session_state["last_activity"] = now_ts
                                st.session_state.pop("logout_reason", None)
                                login_succeeded = True
                            else:
                                lock_after = get_login_lockout_remaining(username_input)
                                if lock_after > 0:
                                    st.error(f"🔒 Too many failed attempts. Account temporarily locked for {lock_after}s.")
                                else:
                                    st.error("❌ Invalid credentials. Please verify your Station ID and password.")

        if login_succeeded:
            st.rerun()

        # Clean Environment Status / Evaluation Credentials Section
        if is_public_demo_mode():
            d_adm = html.escape(os.getenv("DEMO_ADMIN_USERNAME", "demo_admin"))
            d_fac = html.escape(os.getenv("DEMO_FACULTY_USERNAME", "demo_faculty"))
            d_stu = html.escape(os.getenv("DEMO_STUDENT_USERNAME", "demo_student"))
            render_html(f"""
            <div class="eval-box">
                <div class="eval-title">🌐 Public Portfolio Demo (Read-Only Synthetic Sandbox)</div>
                <div class="eval-row">
                    <span class="eval-role">Demo Admin / Faculty / Student:</span>
                    <div><span class="eval-badge">{d_adm}</span> <span class="eval-badge">{d_fac}</span> <span class="eval-badge">{d_stu}</span></div>
                </div>
                <div style="font-size:0.74rem; color:#94a3b8; margin-top:6px;">
                    Passwords are managed via Render environment secrets; enrollment &amp; DB writes are disabled.
                </div>
            </div>
            <div class="security-footer">
                🔒 256-Bit TLS 1.3 Encryption • 100,000-Iteration PBKDF2-SHA256 • ArcFace 512-D
            </div>
            """)
        elif SHOW_EVAL_CREDENTIALS:
            safe_admin = html.escape(os.getenv("ADMIN_USERNAME", ADMIN_USERNAME))
            safe_kiosk = html.escape(os.getenv("KIOSK_USERNAME", KIOSK_USERNAME))
            render_html(f"""
            <div class="eval-box">
                <div class="eval-title">🔑 Local Evaluation Usernames (.env Passwords)</div>
                <div class="eval-row">
                    <span class="eval-role">Administrator:</span>
                    <div><span class="eval-badge">{safe_admin}</span> <span style="color:#64748b;">/</span> <span class="eval-badge">••••••••</span></div>
                </div>
                <div class="eval-row" style="margin-bottom: 0;">
                    <span class="eval-role">Campus Kiosk Terminal:</span>
                    <div><span class="eval-badge">{safe_kiosk}</span> <span style="color:#64748b;">/</span> <span class="eval-badge">••••••••</span></div>
                </div>
            </div>
            <div class="security-footer">
                🔒 256-Bit TLS 1.3 Encryption • 100,000-Iteration PBKDF2-SHA256 • ArcFace 512-D
            </div>
            """)
        else:
            render_html("""
            <div class="eval-box" style="text-align: center; color: #94a3b8; font-size: 0.8rem; padding: 0.85rem 1rem;">
                🛡️ Local Institutional Terminal: Sign in with your <code>.env</code> (<code>admin</code> / <code>kiosk</code>) or RBAC credentials.
            </div>
            <div class="security-footer">
                🔒 256-Bit TLS 1.3 Encryption • 100,000-Iteration PBKDF2-SHA256 • ArcFace 512-D
            </div>
            """)


if __name__ == "__main__":
    try:
        init_auth_db()
        admin_test_pw, kiosk_test_pw = get_required_credentials()
        res_admin = verify_user(ADMIN_USERNAME, admin_test_pw)
        print("Admin verification test:", "SUCCESS" if res_admin else "FAILED")
        res_kiosk = verify_user(KIOSK_USERNAME, kiosk_test_pw)
        print("Kiosk verification test:", "SUCCESS" if res_kiosk else "FAILED")
    except AuthenticationConfigurationError as err:
        print(f"[Auth Self-Test] Safe configuration stop: {err}")
