import os

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def get_app_env() -> str:
    """
    Return normalized runtime environment: 'public_demo', 'production', or 'development'.
    PUBLIC_DEMO_MODE=true always forces 'public_demo'.
    """
    if os.getenv("PUBLIC_DEMO_MODE", "false").strip().lower() in ("true", "1", "yes"):
        return "public_demo"
    env_val = os.getenv("APP_ENV", "development").strip().lower()
    if env_val in ("production", "prod"):
        return "production"
    if env_val in ("public_demo", "demo"):
        return "public_demo"
    return "development"


def get_storage_root() -> str:
    """Return configurable persistent root directory (defaults to repository root)."""
    raw = os.getenv("STORAGE_ROOT", "").strip()
    return os.path.abspath(raw) if raw else PROJECT_ROOT


def get_database_path() -> str:
    """Resolve SQLite database path from ATTENDANCE_DB_PATH or STORAGE_ROOT/database/attendance.db."""
    explicit = os.getenv("ATTENDANCE_DB_PATH", "").strip()
    if explicit:
        return explicit
    return os.path.join(get_storage_root(), "database", "attendance.db")


def get_data_dir(subdir: str) -> str:
    """Resolve persistent data directory (embeddings, enrollment, photos, exports) under STORAGE_ROOT."""
    return os.path.join(get_storage_root(), "data", subdir)
