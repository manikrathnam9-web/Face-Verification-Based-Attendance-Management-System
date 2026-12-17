@echo off
setlocal enabledelayedexpansion
title KPRIT Smart Classroom Attendance — Local Setup

echo ============================================================================
echo   KPRIT Smart Classroom Attendance Management System — Windows Setup
echo ============================================================================
echo.

cd /d "%~dp0"

REM 1. Reuse existing .venv or create a new one safely
if exist ".venv\Scripts\python.exe" (
    echo [OK] Reusing existing virtual environment: .venv
) else (
    where python >nul 2>&1
    if errorlevel 1 (
        echo [ERROR] Python 3.11+ was not found in PATH. Install Python and re-run setup_project.bat.
        pause
        exit /b 1
    )
    echo [INFO] Creating virtual environment in .venv ...
    python -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create .venv.
        pause
        exit /b 1
    )
)

echo [INFO] Checking Python version inside .venv ...
".venv\Scripts\python.exe" --version

echo [INFO] Installing / verifying dependencies from requirements.txt ...
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo [ERROR] Dependency installation failed.
    pause
    exit /b 1
)

REM 2. Preserve existing .env; create from template only if missing
if exist ".env" (
    echo [OK] Preserving existing .env configuration.
) else (
    if exist ".env.example" (
        copy /Y ".env.example" ".env" >nul
        echo [NEW] Created .env from .env.example.
        echo [ACTION REQUIRED] Open .env and set strong ADMIN_PASSWORD and KIOSK_PASSWORD values!
    ) else (
        echo [WARN] .env.example not found; create .env manually before launching.
    )
)

REM 3. Non-destructive database schema & model check
echo [INFO] Verifying SQLite schema (non-destructive; preserves existing data) ...
".venv\Scripts\python.exe" -c "from app.attendance import create_database; create_database(); print('[OK] Database schema ready.')"
if errorlevel 1 (
    echo [ERROR] Database schema initialization failed.
    pause
    exit /b 1
)

".venv\Scripts\python.exe" -c "from app.auth import init_auth_db, AuthenticationConfigurationError; init_auth_db(); print('[OK] Authentication accounts verified.')" 2>nul
if errorlevel 1 (
    echo [WARN] Set ADMIN_PASSWORD and KIOSK_PASSWORD in .env before running start_project.bat.
)

echo [INFO] Probing local webcam availability ...
".venv\Scripts\python.exe" -c "from app.camera_manager import detect_available_cameras; cams = detect_available_cameras(max_index=2, require_all=True); print('[OK] Detected cameras:', [c['label'] for c in cams] if cams else 'None detected right now (check USB/privacy settings)')"

echo.
echo [DONE] Setup complete. Run start_project.bat to launch the application over HTTPS.
pause
