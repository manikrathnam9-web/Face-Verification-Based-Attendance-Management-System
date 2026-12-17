@echo off
setlocal enabledelayedexpansion
title KPRIT Smart Classroom Attendance — HTTPS Launcher

cd /d "%~dp0"

echo ============================================================================
echo   KPRIT Smart Classroom Attendance Management System — Local Launch
echo ============================================================================
echo.

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] Virtual environment .venv not found. Run setup_project.bat first.
    pause
    exit /b 1
)

if not exist ".env" (
    echo [ERROR] .env file not found. Run setup_project.bat and configure ADMIN_PASSWORD / KIOSK_PASSWORD.
    pause
    exit /b 1
)

echo [1/3] Checking database integrity ...
".venv\Scripts\python.exe" -c "import sqlite3; from app.attendance import create_database, DATABASE_PATH; create_database(); c=sqlite3.connect(DATABASE_PATH); print('[OK] SQLite integrity:', c.execute('PRAGMA integrity_check').fetchone()[0]); c.close()"
if errorlevel 1 (
    echo [ERROR] Database check failed.
    pause
    exit /b 1
)

echo [2/3] Checking host webcam availability ...
".venv\Scripts\python.exe" -c "from app.camera_manager import detect_available_cameras; cams = detect_available_cameras(max_index=2, require_all=False); print('[OK] Webcam ready:', cams[0]['label'] if cams else 'No USB webcam detected (IP/RTSP streams still supported)')"

echo [3/3] Starting native Windows HTTPS dashboard ...
echo.
echo   Local URL: https://localhost:8501
echo   Browser Note: Self-signed local HTTPS certificates trigger a browser warning.
echo                 Click "Advanced" -^> "Proceed to localhost (unsafe)" to continue.
echo   Shutdown:     Press Ctrl+C in this window to stop the server and release cameras cleanly.
echo.

".venv\Scripts\python.exe" main.py --dashboard --https
set EXIT_CODE=%errorlevel%

echo.
echo [INFO] Application stopped (exit code %EXIT_CODE%). All camera resources released.
pause
exit /b %EXIT_CODE%
