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

import html
import time
import sqlite3
from datetime import datetime
import numpy as np
import pandas as pd
import streamlit as st
import cv2
from PIL import Image

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from app.face_engine import face_engine, DEFAULT_VERIFICATION_THRESHOLD, DEFAULT_MIN_MARGIN
from app.demo_mode import is_public_demo_mode, seed_synthetic_demo_dataset
import app.attendance as attendance_mod
from app.attendance import record_attendance, has_attended_today, create_database
from app.enrollment import (
    enroll_student,
    update_student_details,
    set_student_active_status,
    delete_student,
    delete_student_biometrics,
    get_student_directory,
)
from app.verification import verify_student
from app.attendance_runner import load_enrolled_students, LiveAttendanceTracker
from app.camera_manager import open_camera_with_backoff, detect_available_cameras
from app.classroom_ui import (
    render_platform_banner,
    render_admin_infrastructure_kpis,
    render_faculty_dashboard_panel,
    render_live_classroom_session_tab,
    render_admin_academic_setup_tab,
    render_classroom_and_camera_tab,
    render_timetable_tab,
    render_session_reports_analytics_tab,
)
from database.punctuality import (
    classify_punctuality,
    get_punctuality_summary,
    get_student_punctuality,
    get_punctuality_config,
)
from database.attendance_queries import (
    get_today_attendance_count,
    get_total_students,
    get_daily_attendance_summary,
    get_absent_students,
    get_student_attendance_summary,
    get_monthly_attendance_report,
    get_department_attendance_summary,
    get_scoped_student_portal_data,
    sanitize_csv_dataframe,
)
from app.auth import (
    render_login_screen,
    logout,
    init_auth_db,
    check_session_timeout,
    AuthenticationConfigurationError,
    has_permission,
    get_allowed_nav_options,
    list_users,
    create_user_account,
    update_user_details,
    set_user_active,
    update_user_password,
    delete_user,
    get_auth_audit_logs,
    VALID_ROLES,
)

from app.runtime_config import get_data_dir, get_database_path
DATABASE_PATH = get_database_path()
attendance_mod.DATABASE_PATH = DATABASE_PATH
EXPORTS_DIR = get_data_dir("exports")
REPORTS_DIR = os.path.join(PROJECT_ROOT, "reports")
LOGO_PATH = os.path.join(PROJECT_ROOT, "assets", "kprit_logo.png")

# --------------------------------------------------
# Streamlit Page Config & Enterprise Design System
# --------------------------------------------------
st.set_page_config(
    page_title="SMART CLASSROOM ATTENDANCE — Multi-Face AI Platform",
    page_icon=LOGO_PATH if os.path.exists(LOGO_PATH) else "🏛️",
    layout="wide",
    initial_sidebar_state="expanded"
)

# Custom Design System (CSS)
st.markdown("""
<style>
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700;800&display=swap');

    /* ========================================================
       1. GLOBAL BASELINE, KPRIT PALETTE & ACCESSIBLE ANIMATIONS
       ======================================================== */
    @keyframes fadeSlideUp {
        from { opacity: 0; transform: translateY(10px); }
        to { opacity: 1; transform: translateY(0); }
    }
    @keyframes kpritPulse {
        0%, 100% { box-shadow: 0 0 0 0 rgba(6, 182, 212, 0.55); }
        50% { box-shadow: 0 0 0 7px rgba(6, 182, 212, 0); }
    }
    @keyframes kpritVerifiedGlow {
        from { box-shadow: 0 0 0 3px rgba(16, 185, 129, 0.35); transform: scale(0.99); }
        to { box-shadow: 0 4px 12px rgba(15, 23, 42, 0.08); transform: scale(1); }
    }
    @keyframes kpritUncertainWarn {
        0%, 100% { border-color: #f59e0b; }
        50% { border-color: #fbbf24; }
    }
    @property --kprit-num {
        syntax: '<integer>';
        initial-value: 0;
        inherits: false;
    }
    @keyframes kpritCountUp {
        from { --kprit-num: 0; }
        to { --kprit-num: var(--target, 0); }
    }
    .kpi-num-anim {
        display: inline-block;
        --kprit-num: var(--target, 0);
        animation: kpritCountUp 0.75s cubic-bezier(0.16, 1, 0.3, 1) both;
        counter-reset: kpritnum var(--kprit-num);
    }
    .kpi-num-anim::after {
        content: counter(kpritnum);
    }
    .kpi-sr-fallback {
        position: absolute;
        width: 1px;
        height: 1px;
        overflow: hidden;
        clip: rect(0, 0, 0, 0);
        white-space: nowrap;
    }

    @media (prefers-reduced-motion: reduce) {
        *, *::before, *::after {
            animation-duration: 0.001ms !important;
            animation-iteration-count: 1 !important;
            transition-duration: 0.001ms !important;
        }
    }

    html, body, .stApp {
        background-color: #F4F7FC !important;
        color: #0B1220 !important;
        font-family: 'Inter', -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif !important;
        -webkit-font-smoothing: antialiased;
    }

    /* All text elements default to high-contrast dark navy text on soft light canvas */
    .stMarkdown, .stText, p, h1, h2, h3, h4, h5, h6, label {
        color: #0B1220;
    }

    .stCaption, small, .kpi-sub {
        color: #475569 !important;
    }

    .kprit-cam-pulse-live {
        display: inline-block;
        width: 9px;
        height: 9px;
        border-radius: 9999px;
        background: #06B6D4;
        margin-right: 6px;
        animation: kpritPulse 2s ease-in-out infinite;
    }
    .kprit-cam-offline {
        display: inline-block;
        width: 9px;
        height: 9px;
        border-radius: 9999px;
        background: #ef4444;
        margin-right: 6px;
    }
    .kprit-card-verified {
        animation: kpritVerifiedGlow 0.45s ease-out both;
    }
    .kprit-card-uncertain {
        animation: kpritUncertainWarn 2.4s ease-in-out infinite;
    }

    /* Preserve Material Icon Fonts */
    .material-symbols-rounded, .material-symbols-outlined, .material-icons, [class*="material-symbols"] {
        font-family: 'Material Symbols Rounded', 'Material Symbols Outlined', 'Material Icons' !important;
    }

    /* ========================================================
       2. STREAMLIT HEADER & SIDEBAR TOGGLE SYSTEM (EXPAND & COLLAPSE)
       ======================================================== */
    /* Keep header container present and transparent so stExpandSidebarButton is accessible */
    header[data-testid="stHeader"],
    header {
        background: transparent !important;
        visibility: visible !important;
        display: flex !important;
        align-items: center !important;
        height: 3.2rem !important;
        z-index: 999990 !important;
        pointer-events: none !important; /* Prevents transparent header from blocking clicks */
    }

    /* Allow pointer events on interactive children in header */
    header[data-testid="stHeader"] *,
    header * {
        pointer-events: auto !important;
    }

    /* Hide only unwanted top-right chrome (hamburger, deploy, status widget, footer) */
    #MainMenu,
    footer,
    [data-testid="stAppDeployButton"],
    [data-testid="stToolbarActions"],
    [data-testid="stStatusWidget"],
    [data-testid="stDecoration"] {
        display: none !important;
        visibility: hidden !important;
        height: 0 !important;
        width: 0 !important;
    }

    /* Fluid Responsive Container (Auto-adjusts width when sidebar opens/closes) */
    .block-container {
        padding-top: 1.5rem !important;
        padding-bottom: 2.5rem !important;
        padding-left: 2.5rem !important;
        padding-right: 2.5rem !important;
        max-width: 100% !important;
        width: 100% !important;
        box-sizing: border-box !important;
        transition: padding 0.2s ease !important;
    }

    /* Sidebar Expand / Reopen Button (In Header when Collapsed) */
    [data-testid="stExpandSidebarButton"],
    [data-testid="stExpandSidebarButton"] button,
    [data-testid="collapsedControl"],
    [data-testid="collapsedControl"] button {
        visibility: visible !important;
        display: inline-flex !important;
        align-items: center !important;
        justify-content: center !important;
        opacity: 1 !important;
        background: #0f172a !important;
        color: #ffffff !important;
        border: 1.5px solid #2563eb !important;
        border-radius: 8px !important;
        padding: 6px 10px !important;
        box-shadow: 0 4px 12px rgba(15, 23, 42, 0.3) !important;
        cursor: pointer !important;
        z-index: 999999 !important;
        pointer-events: auto !important;
        transition: all 0.2s ease !important;
        margin-left: 0.75rem !important;
        margin-top: 0.35rem !important;
    }

    [data-testid="stExpandSidebarButton"]:hover,
    [data-testid="stExpandSidebarButton"] button:hover,
    [data-testid="collapsedControl"]:hover,
    [data-testid="collapsedControl"] button:hover {
        background: #2563eb !important;
        border-color: #60a5fa !important;
        box-shadow: 0 6px 16px rgba(37, 99, 235, 0.5) !important;
        transform: scale(1.05) !important;
    }

    [data-testid="stExpandSidebarButton"] svg,
    [data-testid="stExpandSidebarButton"] span,
    [data-testid="collapsedControl"] svg,
    [data-testid="collapsedControl"] span {
        color: #ffffff !important;
        fill: #ffffff !important;
    }

    /* Sidebar Collapse Button (Inside Sidebar Header) */
    [data-testid="stSidebarCollapseButton"],
    [data-testid="stSidebarCollapseButton"] button {
        visibility: visible !important;
        display: flex !important;
        align-items: center !important;
        justify-content: center !important;
        opacity: 1 !important;
        background: #1e293b !important;
        color: #ffffff !important;
        border: 1px solid #334155 !important;
        border-radius: 8px !important;
        padding: 6px !important;
        cursor: pointer !important;
        transition: all 0.2s ease !important;
    }

    [data-testid="stSidebarCollapseButton"]:hover,
    [data-testid="stSidebarCollapseButton"] button:hover {
        background: #2563eb !important;
        border-color: #3b82f6 !important;
        color: #ffffff !important;
    }

    [data-testid="stSidebarCollapseButton"] svg,
    [data-testid="stSidebarCollapseButton"] span {
        color: #ffffff !important;
        fill: #ffffff !important;
    }

    /* Responsive Adjustments for Laptops, Tablets, and Phones */
    @media (max-width: 1366px) {
        .block-container {
            padding-left: 1.5rem !important;
            padding-right: 1.5rem !important;
        }
        .kpi-container {
            grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)) !important;
        }
    }
    @media (max-width: 768px) {
        .block-container {
            padding-left: 0.85rem !important;
            padding-right: 0.85rem !important;
            padding-top: 3.6rem !important;
        }
        .kpi-container {
            grid-template-columns: 1fr !important;
        }
    }

    /* ========================================================
       3. FORM INSTRUCTIONS TOOLTIP SUPPRESSION
       Hides 'Press Enter to submit form' without breaking Enter submission
       ======================================================== */
    [data-testid="InputInstructions"] {
        display: none !important;
        visibility: hidden !important;
        height: 0 !important;
        width: 0 !important;
        overflow: hidden !important;
    }

    /* ========================================================
       4. GLOBAL BUTTON COLOR SYSTEM (100% CONTRAST IN ALL STATES)
       ======================================================== */
    .stButton > button,
    [data-testid="stFormSubmitButton"] > button,
    [data-testid="stDownloadButton"] > button {
        border-radius: 8px !important;
        font-weight: 600 !important;
        font-size: 0.88rem !important;
        padding: 0.6rem 1.15rem !important;
        transition: all 0.15s ease !important;
        cursor: pointer !important;
        text-align: center !important;
    }

    /* Primary Buttons (Start Camera, Commit Enrollment, Download CSV) */
    .stButton > button[kind="primary"],
    .stButton > button[data-testid="stBaseButton-primary"],
    [data-testid="stFormSubmitButton"] > button,
    [data-testid="stDownloadButton"] > button {
        background: linear-gradient(135deg, #2563eb 0%, #1d4ed8 100%) !important;
        color: #ffffff !important;
        border: 1px solid #1d4ed8 !important;
        box-shadow: 0 2px 4px rgba(37, 99, 235, 0.25) !important;
    }
    .stButton > button[kind="primary"] *,
    .stButton > button[data-testid="stBaseButton-primary"] *,
    [data-testid="stFormSubmitButton"] > button *,
    [data-testid="stDownloadButton"] > button * {
        color: #ffffff !important;
    }
    .stButton > button[kind="primary"]:hover,
    .stButton > button[data-testid="stBaseButton-primary"]:hover,
    [data-testid="stFormSubmitButton"] > button:hover,
    [data-testid="stDownloadButton"] > button:hover {
        background: linear-gradient(135deg, #1d4ed8 0%, #1e40af 100%) !important;
        color: #ffffff !important;
        border-color: #1e40af !important;
        box-shadow: 0 4px 10px rgba(37, 99, 235, 0.4) !important;
        transform: translateY(-1px);
    }
    .stButton > button[kind="primary"]:focus,
    [data-testid="stFormSubmitButton"] > button:focus,
    [data-testid="stDownloadButton"] > button:focus {
        box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.35) !important;
        outline: none !important;
    }

    /* Secondary / Default Buttons (Sync Live Data, Stop Camera, Attendance Actions) */
    .stButton > button[kind="secondary"],
    .stButton > button[data-testid="stBaseButton-secondary"],
    .stButton > button:not([kind="primary"]) {
        background: #ffffff !important;
        color: #1e293b !important;
        border: 1.5px solid #cbd5e1 !important;
        box-shadow: 0 1px 3px rgba(0, 0, 0, 0.06) !important;
    }
    .stButton > button[kind="secondary"] *,
    .stButton > button[data-testid="stBaseButton-secondary"] *,
    .stButton > button:not([kind="primary"]) * {
        color: #1e293b !important;
    }
    .stButton > button[kind="secondary"]:hover,
    .stButton > button[data-testid="stBaseButton-secondary"]:hover,
    .stButton > button:not([kind="primary"]):hover {
        background: #f1f5f9 !important;
        color: #0f172a !important;
        border-color: #94a3b8 !important;
        box-shadow: 0 2px 6px rgba(0, 0, 0, 0.1) !important;
        transform: translateY(-1px);
    }
    .stButton > button[kind="secondary"]:hover *,
    .stButton > button[data-testid="stBaseButton-secondary"]:hover *,
    .stButton > button:not([kind="primary"]):hover * {
        color: #0f172a !important;
    }
    .stButton > button[kind="secondary"]:focus,
    .stButton > button:not([kind="primary"]):focus {
        border-color: #2563eb !important;
        box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.2) !important;
        outline: none !important;
    }

    /* Disabled State for Buttons */
    .stButton > button:disabled,
    .stButton > button[disabled] {
        background: #f1f5f9 !important;
        color: #94a3b8 !important;
        border: 1px solid #e2e8f0 !important;
        box-shadow: none !important;
        cursor: not-allowed !important;
        opacity: 0.8 !important;
        transform: none !important;
    }
    .stButton > button:disabled *,
    .stButton > button[disabled] * {
        color: #94a3b8 !important;
    }

    /* ========================================================
       5. SIDEBAR NAVIGATION & PROFILE SYSTEM
       ======================================================== */
    [data-testid="stSidebar"] {
        background: linear-gradient(180deg, #0B1220 0%, #14213D 100%) !important;
        border-right: 1px solid #1e293b !important;
    }

    /* Sidebar Headings and Labels (No destructive universal wildcard) */
    [data-testid="stSidebar"] h1,
    [data-testid="stSidebar"] h2,
    [data-testid="stSidebar"] h3,
    [data-testid="stSidebar"] h4,
    [data-testid="stSidebar"] p,
    [data-testid="stSidebar"] span {
        color: #f1f5f9;
    }

    [data-testid="stSidebar"] hr {
        border-color: #1e293b !important;
    }

    [data-testid="stSidebar"] .stCaption,
    [data-testid="stSidebar"] small {
        color: #94a3b8 !important;
    }

    /* Sidebar Official KPRIT Logo Contrast Container */
    [data-testid="stSidebar"] [data-testid="stImage"] img {
        background: rgba(255, 255, 255, 0.96) !important;
        padding: 8px 12px !important;
        border-radius: 12px !important;
        border: 1px solid rgba(6, 182, 212, 0.35) !important;
        box-shadow: 0 6px 16px rgba(0, 0, 0, 0.28) !important;
    }

    /* Administrator Role Badge (Active Session Card in Sidebar) */
    [data-testid="stSidebar"] .admin-role-badge,
    .admin-role-badge {
        background-color: #1D4ED8 !important;
        color: #FFFFFF !important;
        border: 1px solid #3B82F6 !important;
        font-weight: 700 !important;
        border-radius: 9999px !important;
        padding: 4px 12px !important;
        display: inline-flex !important;
        align-items: center !important;
        gap: 5px !important;
        font-size: 0.72rem !important;
        letter-spacing: 0.03em !important;
        white-space: nowrap !important;
        box-shadow: 0 1px 3px rgba(0, 0, 0, 0.25) !important;
        line-height: 1.2 !important;
        transition: none !important;
    }

    [data-testid="stSidebar"] .admin-role-badge:hover,
    [data-testid="stSidebar"] .admin-role-badge:focus,
    .admin-role-badge:hover,
    .admin-role-badge:focus {
        background-color: #1D4ED8 !important;
        color: #FFFFFF !important;
        border-color: #3B82F6 !important;
    }
    [data-testid="stSidebar"] .status-pill-blue {
        background: #1D4ED8 !important;
        color: #FFFFFF !important;
        border-color: #3B82F6 !important;
    }
    [data-testid="stSidebar"] .status-pill-green {
        background: #047857 !important;
        color: #FFFFFF !important;
        border-color: #10b981 !important;
    }

    /* Sidebar Sign Out Button */
    [data-testid="stSidebar"] .stButton button {
        background: #1e293b !important;
        color: #ffffff !important;
        border: 1px solid #334155 !important;
        box-shadow: 0 1px 3px rgba(0, 0, 0, 0.25) !important;
        font-weight: 600 !important;
        width: 100% !important;
    }
    [data-testid="stSidebar"] .stButton button * {
        color: #ffffff !important;
    }
    [data-testid="stSidebar"] .stButton button:hover {
        background: linear-gradient(135deg, #dc2626 0%, #b91c1c 100%) !important;
        border-color: #ef4444 !important;
        color: #ffffff !important;
        box-shadow: 0 4px 10px rgba(220, 38, 38, 0.4) !important;
        transform: translateY(-1px);
    }
    [data-testid="stSidebar"] .stButton button:hover * {
        color: #ffffff !important;
    }

    /* Sidebar Navigation Radio Buttons */
    [data-testid="stSidebar"] .stRadio > div,
    [data-testid="stSidebar"] [role="radiogroup"] {
        background: transparent !important;
        background-color: transparent !important;
        border: none !important;
        box-shadow: none !important;
        padding: 0 !important;
        gap: 6px !important;
    }
    [data-testid="stSidebar"] .stRadio label {
        background: #1e293b !important;
        border: 1px solid #334155 !important;
        border-radius: 8px !important;
        padding: 0.65rem 0.95rem !important;
        margin-bottom: 2px !important;
        transition: all 0.15s ease !important;
        cursor: pointer !important;
        display: flex !important;
        align-items: center !important;
        font-weight: 600 !important;
        font-size: 0.88rem !important;
        color: #f8fafc !important;
    }
    [data-testid="stSidebar"] .stRadio label p,
    [data-testid="stSidebar"] .stRadio label span {
        color: #f8fafc !important;
        font-weight: 600 !important;
    }
    [data-testid="stSidebar"] .stRadio label:hover {
        background: #2563eb !important;
        border-color: #3b82f6 !important;
        color: #ffffff !important;
        transform: translateX(2px);
    }
    [data-testid="stSidebar"] .stRadio label:hover p,
    [data-testid="stSidebar"] .stRadio label:hover span {
        color: #ffffff !important;
    }
    [data-testid="stSidebar"] .stRadio label[data-checked="true"],
    [data-testid="stSidebar"] .stRadio label:has(input:checked) {
        background: linear-gradient(135deg, #2563eb 0%, #1d4ed8 100%) !important;
        border-color: #60a5fa !important;
        color: #ffffff !important;
        font-weight: 700 !important;
        box-shadow: 0 4px 8px -1px rgba(37, 99, 235, 0.4) !important;
    }
    [data-testid="stSidebar"] .stRadio label[data-checked="true"] p,
    [data-testid="stSidebar"] .stRadio label[data-checked="true"] span,
    [data-testid="stSidebar"] .stRadio label:has(input:checked) p,
    [data-testid="stSidebar"] .stRadio label:has(input:checked) span {
        color: #ffffff !important;
        font-weight: 700 !important;
    }

    /* Sidebar Expander & Configuration Controls */
    [data-testid="stSidebar"] [data-testid="stExpander"] {
        background: #1e293b !important;
        border: 1px solid #334155 !important;
        border-radius: 8px !important;
    }
    [data-testid="stSidebar"] [data-testid="stExpander"] summary {
        color: #f1f5f9 !important;
        font-weight: 600 !important;
    }
    [data-testid="stSidebar"] [data-testid="stExpander"] summary svg {
        fill: #94a3b8 !important;
    }
    [data-testid="stSidebar"] label,
    [data-testid="stSidebar"] .stSelectbox label,
    [data-testid="stSidebar"] .stSlider label,
    [data-testid="stSidebar"] .stNumberInput label {
        color: #cbd5e1 !important;
        font-size: 0.82rem !important;
        font-weight: 600 !important;
    }
    [data-testid="stSidebar"] [data-baseweb="input"] {
        background-color: #0f172a !important;
        border: 1px solid #334155 !important;
        border-radius: 8px !important;
    }
    [data-testid="stSidebar"] [data-baseweb="input"] input {
        color: #ffffff !important;
        font-weight: 600 !important;
    }
    [data-testid="stSidebar"] [data-baseweb="input"] button {
        background-color: #334155 !important;
        color: #ffffff !important;
        border: none !important;
    }
    [data-testid="stSidebar"] [data-baseweb="input"] button svg {
        fill: #ffffff !important;
    }

    /* ========================================================
       5. MAIN PAGE INPUTS, SELECTBOXES, DROPDOWNS & CHECKBOXES
       ======================================================== */
    [data-testid="stTextInput"] label,
    [data-testid="stSelectbox"] label,
    [data-testid="stNumberInput"] label,
    [data-testid="stFileUploader"] label,
    [data-testid="stCameraInput"] label {
        color: #0f172a !important;
        font-weight: 600 !important;
        font-size: 0.84rem !important;
        margin-bottom: 4px !important;
    }

    /* Light Surface Inputs (Search & Forms) */
    [data-testid="stAppViewContainer"] [data-baseweb="input"] {
        background-color: #ffffff !important;
        border: 1.5px solid #cbd5e1 !important;
        border-radius: 8px !important;
        box-shadow: 0 1px 2px rgba(0, 0, 0, 0.04) !important;
        transition: all 0.15s ease !important;
    }
    [data-testid="stAppViewContainer"] [data-baseweb="input"]:focus-within {
        border-color: #2563eb !important;
        box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.2) !important;
    }
    [data-testid="stAppViewContainer"] [data-baseweb="input"] input {
        color: #0f172a !important;
        font-weight: 500 !important;
        font-size: 0.9rem !important;
    }
    [data-testid="stAppViewContainer"] [data-baseweb="input"] input::placeholder {
        color: #64748b !important;
        font-weight: 400 !important;
    }

    /* Selectboxes */
    [data-testid="stSelectbox"] [data-baseweb="select"] > div {
        background-color: #ffffff !important;
        border: 1.5px solid #cbd5e1 !important;
        border-radius: 8px !important;
        color: #0f172a !important;
        font-weight: 600 !important;
        font-size: 0.88rem !important;
        box-shadow: 0 1px 2px rgba(0, 0, 0, 0.04) !important;
    }
    [data-testid="stSelectbox"] [data-baseweb="select"]:focus-within > div {
        border-color: #2563eb !important;
        box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.2) !important;
    }
    [data-testid="stSelectbox"] [data-baseweb="select"] * {
        color: #0f172a !important;
    }
    [data-testid="stSelectbox"] svg {
        fill: #475569 !important;
    }

    /* Dropdown Menus (Portal Popovers) */
    [data-baseweb="popover"],
    [data-baseweb="menu"],
    ul[role="listbox"] {
        background-color: #ffffff !important;
        border: 1px solid #cbd5e1 !important;
        border-radius: 8px !important;
        box-shadow: 0 10px 25px -5px rgba(0, 0, 0, 0.15) !important;
    }
    li[role="option"] {
        color: #0f172a !important;
        font-weight: 500 !important;
        font-size: 0.88rem !important;
        padding: 8px 12px !important;
    }
    li[role="option"]:hover,
    li[role="option"][aria-selected="true"] {
        background-color: #eff6ff !important;
        color: #1d4ed8 !important;
        font-weight: 600 !important;
    }

    /* Checkbox Labels */
    [data-testid="stCheckbox"] label {
        color: #1e293b !important;
        font-weight: 600 !important;
        font-size: 0.88rem !important;
        cursor: pointer !important;
    }
    [data-testid="stCheckbox"] label p {
        color: #1e293b !important;
        font-weight: 600 !important;
    }

    /* ========================================================
       6. HORIZONTAL RADIOS & TAB BARS (MAIN PAGE)
       ======================================================== */
    [data-testid="stAppViewContainer"] .stRadio > div[role="radiogroup"] {
        background: #f1f5f9 !important;
        padding: 4px !important;
        border-radius: 10px !important;
        border: 1px solid #e2e8f0 !important;
        gap: 4px !important;
    }
    [data-testid="stAppViewContainer"] .stRadio > div[role="radiogroup"] label {
        background: transparent !important;
        border-radius: 7px !important;
        padding: 6px 14px !important;
        color: #334155 !important;
        font-weight: 600 !important;
        font-size: 0.85rem !important;
        border: none !important;
        transition: all 0.15s ease !important;
        cursor: pointer !important;
    }
    [data-testid="stAppViewContainer"] .stRadio > div[role="radiogroup"] label p {
        color: #334155 !important;
        font-weight: 600 !important;
    }
    [data-testid="stAppViewContainer"] .stRadio > div[role="radiogroup"] label:hover {
        background: #e2e8f0 !important;
        color: #0f172a !important;
    }
    [data-testid="stAppViewContainer"] .stRadio > div[role="radiogroup"] label:hover p {
        color: #0f172a !important;
    }
    [data-testid="stAppViewContainer"] .stRadio > div[role="radiogroup"] label[data-checked="true"] {
        background: #ffffff !important;
        color: #2563eb !important;
        font-weight: 700 !important;
        box-shadow: 0 1px 3px rgba(0, 0, 0, 0.1) !important;
    }
    [data-testid="stAppViewContainer"] .stRadio > div[role="radiogroup"] label[data-checked="true"] p {
        color: #2563eb !important;
        font-weight: 700 !important;
    }

    /* Tabs as Elevated Pills */
    [data-baseweb="tab-list"] {
        background: #f1f5f9 !important;
        padding: 4px !important;
        border-radius: 10px !important;
        border: 1px solid #e2e8f0 !important;
        gap: 4px !important;
        margin-bottom: 1.25rem !important;
    }
    [data-baseweb="tab"] {
        background: transparent !important;
        border-radius: 7px !important;
        padding: 8px 16px !important;
        color: #475569 !important;
        font-weight: 600 !important;
        font-size: 0.88rem !important;
        border: none !important;
        transition: all 0.15s ease !important;
    }
    [data-baseweb="tab"] * {
        color: #475569 !important;
        font-weight: 600 !important;
    }
    [data-baseweb="tab"]:hover {
        background: #e2e8f0 !important;
        color: #0f172a !important;
    }
    [data-baseweb="tab"]:hover * {
        color: #0f172a !important;
    }
    [data-baseweb="tab"][aria-selected="true"] {
        background: #ffffff !important;
        box-shadow: 0 1px 3px rgba(0, 0, 0, 0.1) !important;
    }
    [data-baseweb="tab"][aria-selected="true"] * {
        color: #2563eb !important;
        font-weight: 700 !important;
    }
    [data-baseweb="tab-highlight"] {
        display: none !important;
    }

    /* ========================================================
       7. CARDS, KPI METRICS, BADGES & TABLES
       ======================================================== */
    /* KPI Cards */
    .kpi-container {
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
        gap: 1rem;
        margin-bottom: 1.5rem;
    }
    .kpi-card {
        background: rgba(255, 255, 255, 0.96);
        border: 1px solid rgba(37, 99, 235, 0.14);
        border-top: 3px solid #2563EB;
        border-radius: 14px;
        padding: 1.2rem 1rem;
        box-shadow: 0 4px 14px rgba(11, 18, 32, 0.05);
        transition: transform 0.2s ease, box-shadow 0.2s ease, border-color 0.2s ease;
        animation: fadeSlideUp 0.4s ease-out both;
        text-align: left;
    }
    .kpi-card:hover {
        transform: translateY(-3px);
        border-top-color: #06B6D4;
        box-shadow: 0 10px 22px -4px rgba(37, 99, 235, 0.15);
    }
    .kpi-title {
        font-size: 0.74rem;
        font-weight: 700;
        text-transform: uppercase;
        letter-spacing: 0.05em;
        color: #475569;
        margin-bottom: 0.35rem;
        display: flex;
        align-items: center;
        gap: 0.35rem;
    }
    .kpi-value {
        font-size: 2rem;
        font-weight: 800;
        color: #0f172a;
        line-height: 1.1;
        margin-bottom: 0.25rem;
    }
    .kpi-sub {
        font-size: 0.78rem;
        color: #64748b;
        font-weight: 500;
    }

    /* Badges & Pills */
    .status-pill {
        display: inline-flex;
        align-items: center;
        gap: 0.35rem;
        padding: 3px 10px;
        border-radius: 9999px;
        font-size: 0.75rem;
        font-weight: 700;
        letter-spacing: 0.02em;
    }
    .status-pill-green {
        background: #ecfdf5;
        color: #065f46;
        border: 1px solid #a7f3d0;
    }
    .status-pill-amber {
        background: #fffbeb;
        color: #92400e;
        border: 1px solid #fde68a;
    }
    .status-pill-cyan {
        background: #ecfeff;
        color: #155e75;
        border: 1px solid #a5f3fc;
    }
    .status-pill-orange {
        background: #fff7ed;
        color: #9a3412;
        border: 1px solid #fed7aa;
    }
    .status-pill-red {
        background: #fef2f2;
        color: #991b1b;
        border: 1px solid #fecaca;
    }
    .status-pill-blue {
        background: #eff6ff;
        color: #1e40af;
        border: 1px solid #bfdbfe;
    }

    /* Video Viewport Frame */
    .video-viewport-box {
        background: #020617;
        border-radius: 12px;
        padding: 8px;
        border: 1px solid #1e293b;
        box-shadow: 0 10px 15px -3px rgba(0, 0, 0, 0.3);
    }

    /* Dataframe Tables */
    [data-testid="stDataFrame"] {
        border-radius: 10px !important;
        border: 1px solid #cbd5e1 !important;
        background: #ffffff !important;
        box-shadow: 0 1px 3px rgba(0, 0, 0, 0.04) !important;
        overflow: hidden !important;
    }
</style>
""", unsafe_allow_html=True)

# Initialize databases
create_database()
if is_public_demo_mode():
    seed_synthetic_demo_dataset(DATABASE_PATH)
try:
    init_auth_db()
except AuthenticationConfigurationError as e:
    st.error(f"🚨 **Authentication Configuration Error:** {e}")
    st.info("💡 **Resolution:** Please configure `ADMIN_PASSWORD` and `KIOSK_PASSWORD` in your `.env` file or environment variables before running the application.")
    st.stop()

# --------------------------------------------------
# Security Gateway (Authentication Check & Inactivity Timeout)
# --------------------------------------------------
if not st.session_state.get("authenticated", False):
    render_login_screen()
    st.stop()

# Reject authenticated sessions with missing or unsupported RBAC roles.
session_role = st.session_state.get("role")
user_role = str(session_role or "").strip().lower()
if user_role not in VALID_ROLES:
    logout(reason="Invalid or missing session role. Please sign in again.")
    st.stop()

# Validate Session Inactivity Timeout Guard
if not check_session_timeout():
    st.stop()


# Authenticated Canvas Reset (clears login screen campus photo override on transition)
st.markdown("""
<style>
    html, body, .stApp {
        background: #F4F7FC !important;
        background-color: #F4F7FC !important;
        background-image: none !important;
        animation: none !important;
    }
</style>
""", unsafe_allow_html=True)


# --------------------------------------------------
# Database Utilities & Live Data Loaders
# --------------------------------------------------
def get_connection():
    conn = sqlite3.connect(DATABASE_PATH, timeout=10.0)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def load_students_df():
    conn = get_connection()
    try:
        df = pd.read_sql_query("""
            SELECT student_id, name, department, year, consent_status, created_at
            FROM students
            ORDER BY student_id ASC
        """, conn)
        return df
    finally:
        conn.close()


def load_attendance_df():
    conn = get_connection()
    try:
        df = pd.read_sql_query("""
            SELECT id, student_id, name, department, attendance_date, entry_time, similarity_score, verification_status
            FROM attendance
            ORDER BY attendance_date DESC, entry_time DESC
        """, conn)
        if not df.empty:
            df["punctuality"] = df["entry_time"].apply(classify_punctuality)
        return df
    finally:
        conn.close()


def load_today_attendance_df():
    """Fetch all attendance records logged today."""
    conn = get_connection()
    try:
        today_str = datetime.now().strftime("%Y-%m-%d")
        df = pd.read_sql_query("""
            SELECT id, student_id, name, department, attendance_date, entry_time, similarity_score, verification_status
            FROM attendance
            WHERE attendance_date = ?
            ORDER BY entry_time DESC
        """, conn, params=(today_str,))
        if not df.empty:
            df["punctuality"] = df["entry_time"].apply(classify_punctuality)
        return df
    finally:
        conn.close()



user_full_name = str(st.session_state.get("full_name", "User"))
username = str(st.session_state.get("username", "user"))
linked_student_id = st.session_state.get("linked_student_id")

# Enforce backend data scoping: students and kiosk never preload full institution tables unnecessarily
if user_role in ("admin", "faculty"):
    students_df = load_students_df()
    attendance_df = load_attendance_df()
else:
    students_df = load_students_df() if user_role == "kiosk" else pd.DataFrame()
    attendance_df = pd.DataFrame()

# --------------------------------------------------
# Sidebar: Navigation, Profile & Settings
# --------------------------------------------------
with st.sidebar:
    # Institution Brand Banner
    if os.path.exists(LOGO_PATH):
        st.image(LOGO_PATH, width=160)
    st.markdown("### **KPRIT Biometrics**")
    st.caption("Kommuri Pratap Reddy Institute of Technology\nDept. of CSE (DS / AI & ML) • UGC Autonomous")
    st.divider()

    safe_full_name = html.escape(user_full_name)
    safe_username = html.escape(username)
    if user_role == "admin":
        role_badge_class = "admin-role-badge"
        role_label = f"👑 ADMINISTRATOR ({safe_username})"
    elif user_role == "faculty":
        role_badge_class = "status-pill status-pill-blue"
        role_label = f"👩‍🏫 FACULTY ({safe_username})"
    elif user_role == "student":
        role_badge_class = "status-pill status-pill-green"
        role_label = f"🎓 STUDENT ({safe_username})"
    else:
        role_badge_class = "status-pill status-pill-blue"
        role_label = f"🖥️ KIOSK TERMINAL ({safe_username})"

    # User Profile Card
    st.markdown(f"""
    <div style="background: #1e293b; border-radius: 8px; padding: 12px 14px; border: 1px solid #334155; margin-bottom: 12px;">
        <div style="font-size: 0.7rem; color: #94a3b8; text-transform: uppercase; font-weight: 700; letter-spacing: 0.05em;">Active Session</div>
        <div style="font-weight: 700; font-size: 0.95rem; color: #ffffff; margin-top: 2px;">{safe_full_name}</div>
        <div style="margin-top: 6px; display: flex; align-items: center; gap: 6px; flex-wrap: wrap;">
            <span class="{role_badge_class}">
                {role_label}
            </span>
            <span class="status-pill" style="background: rgba(16, 185, 129, 0.18); color: #34d399; border: 1px solid rgba(16, 185, 129, 0.45); font-size: 0.72rem; padding: 2px 8px;">
                🔒 HTTPS / TLS
            </span>
        </div>
    </div>
    """, unsafe_allow_html=True)

    if st.button("🚪 Sign Out", width="stretch"):
        logout()

    st.divider()

    # Sidebar Navigation Menu (RBAC-filtered)
    st.markdown("<div style='font-size: 0.75rem; font-weight: 700; text-transform: uppercase; color: #94a3b8; letter-spacing: 0.05em; margin-bottom: 8px;'>Navigation Menu</div>", unsafe_allow_html=True)

    nav_options = get_allowed_nav_options(user_role)
    selected_nav = st.radio("Navigation", nav_options, label_visibility="collapsed")

    st.divider()

    # Verification Engine Settings Expander (Admin / Faculty / Kiosk only)
    active_threshold = DEFAULT_VERIFICATION_THRESHOLD
    active_margin = DEFAULT_MIN_MARGIN
    active_consecutive = 3
    active_cam_index = int(os.getenv("WEBCAM_INDEX", "0")) if str(os.getenv("WEBCAM_INDEX", "0")).isdigit() else 0

    if has_permission(user_role, "live_attendance"):
        with st.expander("⚙️ Biometric Engine Config", expanded=False):
            st.caption("Fine-tune ArcFace 512-D parameters and camera hardware.")

            active_threshold = st.slider(
                "Decision Threshold (t)",
                min_value=0.40,
                max_value=0.75,
                value=DEFAULT_VERIFICATION_THRESHOLD,
                step=0.01,
                help="Optimal calibrated threshold: 0.58"
            )
            active_margin = st.slider(
                "Ambiguity Margin (m)",
                min_value=0.01,
                max_value=0.20,
                value=DEFAULT_MIN_MARGIN,
                step=0.01,
                help="Minimum separation between best and second-best matches (default: 0.05)"
            )
            active_consecutive = st.slider(
                "Consecutive Frames (N)",
                min_value=1,
                max_value=10,
                value=3,
                step=1,
                help="Consecutive verified frames required before committing attendance (default: 3)"
            )
            active_cam_index = st.number_input(
                "Webcam Index",
                min_value=0,
                max_value=4,
                value=active_cam_index,
                step=1,
                help="Index 0 = Default Laptop Camera | Index 1/2 = Iriun Webcam or USB camera"
            )
            st.caption("💡 For Iriun Webcam, select Device Index 1 or 2.")

    st.caption("KPRIT Smart Attendance v3.1 • Enterprise Edition")


# --------------------------------------------------
# Top Institutional Header
# --------------------------------------------------
head_col1, head_col2 = st.columns([1, 8], vertical_alignment="center")
with head_col1:
    if os.path.exists(LOGO_PATH):
        st.image(LOGO_PATH, width=95)
with head_col2:
    st.markdown("""
    <div style="display: flex; flex-direction: column; justify-content: center;">
        <div style="display: flex; align-items: center; gap: 8px; margin-bottom: 2px; flex-wrap: wrap;">
            <span class="status-pill status-pill-blue">UGC AUTONOMOUS</span>
            <span class="status-pill status-pill-green">AICTE APPROVED</span>
            <span class="status-pill status-pill-cyan">NAAC ACCREDITED</span>
            <span class="status-pill" style="background: #ecfdf5; color: #047857; border: 1.5px solid #10b981; font-weight: 700; box-shadow: 0 1px 2px rgba(16,185,129,0.15);">
                🔒 HTTPS SECURED (TLS 1.3)
            </span>
        </div>
        <h3 style="margin: 0; color: #0f172a; font-weight: 700; font-size: 1.35rem;">KOMMURI PRATAP REDDY INSTITUTE OF TECHNOLOGY</h3>
        <p style="margin: 0; color: #64748b; font-size: 0.85rem; font-weight: 500;">
            Department of Computer Science & Engineering (Data Science / AI & ML) • Face Verification Smart Attendance
        </p>
    </div>
    """, unsafe_allow_html=True)

st.write("")


def _kpi_counter_html(val: int) -> str:
    """Return an animated integer counter span with accessible fallback text."""
    n = max(0, int(val or 0))
    return (
        f'<span style="position:relative;display:inline-block;">'
        f'<span class="kpi-num-anim" style="--target: {n};" aria-hidden="true"></span>'
        f'<span class="kpi-sr-fallback">{n}</span>'
        f'</span>'
    )


# ==================================================
# VIEW 1: 📊 MAIN DASHBOARD
# ==================================================
def render_main_dashboard():
    if not has_permission(user_role, "view_dashboard"):
        st.error("⛔ Access Denied: Your role does not permit viewing the institutional dashboard.")
        return

    render_platform_banner(
        "Institutional Attendance & Classroom Command Center",
        "Real-time multi-classroom face recognition metrics, faculty assignments, camera health, and punctuality compliance.",
    )
    if is_public_demo_mode():
        seed_synthetic_demo_dataset(attendance_mod.DATABASE_PATH)
        st.info(
            "🌐 **Public Hosted Demo Mode (Read-Only Synthetic Sandbox):** Exploring synthetic classroom analytics. "
            "Cloud hosting cannot access your local webcam, and biometric enrollment / database writes are disabled. "
            "Use **Run Locally** on Windows for live webcam & RTSP classroom automation."
        )

    if user_role == "admin":
        render_admin_infrastructure_kpis()
    elif user_role == "faculty":
        render_faculty_dashboard_panel(st.session_state.get("username", ""))
        st.divider()

    # Filter Toolbar
    f_col1, f_col2, f_col3 = st.columns([1.5, 1.5, 1], vertical_alignment="bottom")
    with f_col1:
        dates_list = sorted(attendance_df["attendance_date"].unique(), reverse=True) if not attendance_df.empty else []
        today_str = datetime.now().strftime("%Y-%m-%d")
        default_idx = dates_list.index(today_str) if today_str in dates_list else 0
        selected_date = st.selectbox("📅 Select Date Scope:", dates_list if dates_list else [today_str], index=default_idx)

    with f_col2:
        dept_list = ["All Departments"] + (sorted(students_df["department"].unique().tolist()) if not students_df.empty else [])
        selected_dept = st.selectbox("🏫 Filter Department:", dept_list)

    with f_col3:
        if st.button("🔄 Sync Live Data", width="stretch"):
            st.rerun()

    # Metrics Calculation from live database
    scoped_students = students_df if selected_dept == "All Departments" or students_df.empty else students_df[students_df["department"] == selected_dept]
    total_registered = len(scoped_students)
    active_students_df = scoped_students[scoped_students["consent_status"].str.lower() == "yes"] if not scoped_students.empty else pd.DataFrame()
    active_count = len(active_students_df)

    daily_sum = get_daily_attendance_summary(target_date=selected_date, department=selected_dept)
    present_today = daily_sum["present_count"]
    absent_today = daily_sum["absent_count"]
    att_rate = daily_sum["attendance_percentage"]
    on_time_count = daily_sum["on_time_count"]
    late_count = daily_sum["late_count"]
    very_late_count = daily_sum["very_late_count"]
    on_time_rate = (on_time_count / present_today * 100) if present_today > 0 else 0.0

    # High-impact Uniform KPI Cards
    st.markdown(f"""
    <div class="kpi-container">
        <div class="kpi-card">
            <div class="kpi-title">👥 Registered / Active</div>
            <div class="kpi-value">{_kpi_counter_html(total_registered)} <span style="font-size:1.1rem; color:#64748b;">/ {_kpi_counter_html(active_count)}</span></div>
            <div class="kpi-sub">Total profiles / active consent</div>
        </div>
        <div class="kpi-card">
            <div class="kpi-title" style="color: #059669;">✅ Present on Date</div>
            <div class="kpi-value" style="color: #059669;">{_kpi_counter_html(present_today)}</div>
            <div class="kpi-sub">Verified attendees ({selected_date})</div>
        </div>
        <div class="kpi-card">
            <div class="kpi-title" style="color: #dc2626;">❌ Absent on Date</div>
            <div class="kpi-value" style="color: #dc2626;">{_kpi_counter_html(absent_today)}</div>
            <div class="kpi-sub">{'Weekend date' if daily_sum['is_weekend'] else 'Pending verification'}</div>
        </div>
        <div class="kpi-card">
            <div class="kpi-title" style="color: #2563eb;">📈 Attendance Rate</div>
            <div class="kpi-value" style="color: #2563eb;">{att_rate:.1f}%</div>
            <div class="kpi-sub">Target: &ge; 85.0%</div>
        </div>
        <div class="kpi-card">
            <div class="kpi-title" style="color: #0d9488;">⏰ On-Time / Late</div>
            <div class="kpi-value" style="color: #0d9488;">{_kpi_counter_html(on_time_count)} <span style="font-size:1.1rem; color:#d97706;">/ {_kpi_counter_html(late_count + very_late_count)}</span></div>
            <div class="kpi-sub">{on_time_rate:.1f}% punctuality ({very_late_count} very late)</div>
        </div>
        <div class="kpi-card">
            <div class="kpi-title" style="color: #7c3aed;">🔒 Verified Logs</div>
            <div class="kpi-value" style="color: #7c3aed;">{_kpi_counter_html(len(attendance_df))}</div>
            <div class="kpi-sub">Total database events</div>
        </div>
    </div>
    """, unsafe_allow_html=True)

    # Visualizations Row
    punc_cfg = get_punctuality_config()
    c_chart1, c_chart2 = st.columns(2)
    with c_chart1:
        st.markdown("<h4 style='color: #0f172a; font-size: 1.1rem; font-weight: 600; margin-bottom: 0.5rem;'>⏰ Punctuality Classification</h4>", unsafe_allow_html=True)
        punc_data = pd.DataFrame({
            "Classification": [
                f"ON TIME (≤{punc_cfg['on_time_end'][:5]})",
                f"LATE ({punc_cfg['on_time_end'][:5]}–{punc_cfg['late_end'][:5]})",
                f"VERY LATE (≥{punc_cfg['late_end'][:5]})",
            ],
            "Students": [on_time_count, late_count, very_late_count]
        }).set_index("Classification")
        st.bar_chart(punc_data, color="#2563eb", width="stretch")

    with c_chart2:
        st.markdown("<h4 style='color: #0f172a; font-size: 1.1rem; font-weight: 600; margin-bottom: 0.5rem;'>🏫 Department-wise Attendance</h4>", unsafe_allow_html=True)
        if not attendance_df.empty:
            dept_chart = attendance_df[attendance_df["verification_status"] == "VERIFIED"].groupby("department").size().reset_index(name="Attendees").set_index("department")
            st.bar_chart(dept_chart, color="#06b6d4", width="stretch")
        else:
            st.info("No attendance records logged yet.")

    # Historical Attendance Trend
    st.markdown("<h4 style='color: #0f172a; font-size: 1.1rem; font-weight: 600; margin-top: 1rem; margin-bottom: 0.5rem;'>📅 Attendance Trend Across Dates</h4>", unsafe_allow_html=True)
    if not attendance_df.empty:
        trend = attendance_df[attendance_df["verification_status"] == "VERIFIED"].groupby("attendance_date").size().reset_index(name="Verified Attendees").set_index("attendance_date")
        st.line_chart(trend, color="#7c3aed", width="stretch")
    else:
        st.info("No trend data available.")

    # Recent Attendance Activity
    st.markdown("<h4 style='color: #0f172a; font-size: 1.1rem; font-weight: 600; margin-top: 1rem; margin-bottom: 0.5rem;'>🕒 Recent Attendance Activity</h4>", unsafe_allow_html=True)
    if not attendance_df.empty:
        recent_df = attendance_df.head(10)[
            ["student_id", "name", "department", "attendance_date", "entry_time", "similarity_score", "punctuality"]
        ].rename(columns={
            "student_id": "Student ID",
            "name": "Full Name",
            "department": "Department",
            "attendance_date": "Date",
            "entry_time": "Entry Time",
            "similarity_score": "Confidence",
            "punctuality": "Punctuality",
        })
        st.dataframe(recent_df, width="stretch", hide_index=True)
    else:
        st.info("No recent attendance activity recorded yet.")


# ==================================================
# VIEW 2: 📸 LIVE ATTENDANCE & VERIFICATION
# ==================================================
def render_live_attendance_view():
    render_platform_banner(
        "Live Classroom Attendance & Multi-Face Verification",
        "Operate classroom attendance sessions with authorized cameras, simultaneous face detection, uncertain review, and audited corrections.",
    )

    # Sub-mode selection tabs
    live_subtab = st.radio(
        "Mode:",
        [
            "🏫 Classroom Session & Multi-Face Camera",
            "🎥 Live Camera Stream (Real-Time Auto-Attendance)",
            "📸 Snapshot Capture (1:1 / 1:N)",
            "📁 Image File Upload",
        ],
        horizontal=True,
        label_visibility="collapsed"
    )

    if live_subtab == "🏫 Classroom Session & Multi-Face Camera":
        render_live_classroom_session_tab(
            user_role=user_role,
            username=st.session_state.get("username", ""),
            threshold=active_threshold,
            min_margin=active_margin,
            consecutive=active_consecutive,
        )
    elif live_subtab == "🎥 Live Camera Stream (Real-Time Auto-Attendance)":
        render_live_stream_terminal()
    elif live_subtab == "📸 Snapshot Capture (1:1 / 1:N)":
        render_snapshot_verification()
    else:
        render_file_upload_verification()


def render_live_stream_terminal():
    if "camera_active" not in st.session_state:
        st.session_state.camera_active = False

    import app.camera_manager as camera_mgr
    reg_cams = camera_mgr.list_cameras(active_only=True)
    stream_cam_opts = [f"USB Index {int(active_cam_index)} (Local Fallback)"] + [
        f"{c['camera_id']} | {c['camera_name']} ({c['source_label']})" for c in reg_cams
    ]
    chosen_stream_src = st.selectbox(
        "Universal Camera Source (Built-in / USB / IP / RTSP / Network Stream):",
        stream_cam_opts,
        key="live_terminal_cam_source",
    )
    selected_stream_cfg = {"source_type": "USB", "device_index": int(active_cam_index), "resolution_width": 640, "resolution_height": 480}
    if " | " in chosen_stream_src:
        sel_cid = chosen_stream_src.split(" | ", 1)[0]
        found_cfg = camera_mgr.get_camera(sel_cid)
        if found_cfg:
            selected_stream_cfg = found_cfg

    # Top Toolbar Card
    st.markdown('<div style="background: white; border: 1px solid #e2e8f0; border-radius: 12px; padding: 1rem 1.25rem; margin-bottom: 1.25rem; box-shadow: 0 1px 3px rgba(0,0,0,0.05);">', unsafe_allow_html=True)
    t_col1, t_col2, t_col3, t_col4 = st.columns([1.2, 1.2, 1.8, 1.8], vertical_alignment="center")

    with t_col1:
        if st.button("▶️ Start Camera", type="primary", disabled=st.session_state.camera_active, width="stretch"):
            st.session_state.camera_active = True
            st.rerun()

    with t_col2:
        if st.button("⏹️ Stop Camera", type="secondary", disabled=not st.session_state.camera_active, width="stretch"):
            st.session_state.camera_active = False
            st.rerun()

    with t_col3:
        auto_record_toggle = st.checkbox("⚡ Auto-Record to SQLite", value=True, help="Automatically write attendance entry on stable consecutive verification.")

    with t_col4:
        if st.session_state.camera_active:
            st.markdown("<div style='text-align: right;'><span class='status-pill status-pill-green'>🟢 LIVE FEED ACTIVE</span></div>", unsafe_allow_html=True)
        else:
            st.markdown("<div style='text-align: right;'><span class='status-pill status-pill-red'>🔴 CAMERA IDLE</span></div>", unsafe_allow_html=True)

    st.markdown('</div>', unsafe_allow_html=True)

    # Real-Time Main Stage: Left = Video Stream, Right = Biometric Feedback
    col_video, col_info = st.columns([1.35, 1])

    with col_video:
        st.markdown("<h4 style='color: #0f172a; font-weight: 600; font-size: 1.05rem; margin-bottom: 0.5rem;'>📹 Live Video Viewport</h4>", unsafe_allow_html=True)
        frame_placeholder = st.empty()
        status_alert_placeholder = st.empty()

    with col_info:
        st.markdown("<h4 style='color: #0f172a; font-weight: 600; font-size: 1.05rem; margin-bottom: 0.5rem;'>🎯 Live Biometric Analysis</h4>", unsafe_allow_html=True)
        info_card_placeholder = st.empty()
        log_feedback_placeholder = st.empty()

    st.divider()

    # Real-Time Live Today Roster
    st.markdown("<h4 style='color: #0f172a; font-weight: 600; font-size: 1.1rem; margin-bottom: 0.5rem;'>📋 Today's Live Attendance Roster</h4>", unsafe_allow_html=True)
    roster_placeholder = st.empty()

    today_df = load_today_attendance_df()
    def display_roster(df):
        if df.empty:
            roster_placeholder.info("No attendance entries recorded today yet.")
        else:
            roster_placeholder.dataframe(
                df[["student_id", "name", "department", "entry_time", "similarity_score", "verification_status", "punctuality"]],
                width="stretch",
                hide_index=True
            )
    display_roster(today_df)

    # Inactive Camera Placeholder
    if not st.session_state.camera_active:
        frame_placeholder.markdown("""
        <div style="background: #020617; border-radius: 12px; height: 380px; display: flex; flex-direction: column; align-items: center; justify-content: center; color: #94a3b8; border: 1px solid #1e293b;">
            <div style="font-size: 3rem; margin-bottom: 0.5rem;">📷</div>
            <div style="font-weight: 600; color: #f1f5f9; font-size: 1.1rem;">Camera Viewport Standby</div>
            <div style="font-size: 0.85rem; margin-top: 4px;">Click <b>▶️ Start Camera</b> above to begin real-time verification.</div>
            <div style="font-size: 0.78rem; color: #64748b; margin-top: 8px;">Supports Primary Laptop Webcam or Iriun Webcam (USB / Wi-Fi)</div>
        </div>
        """, unsafe_allow_html=True)

        info_card_placeholder.markdown(f"""
        <div style="background: white; border: 1px solid #e2e8f0; border-radius: 12px; padding: 1.25rem; box-shadow: 0 1px 3px rgba(0,0,0,0.05);">
            <div style="font-weight: 700; color: #0f172a; margin-bottom: 0.5rem; font-size: 0.95rem;">⚡ Biometric Engine Operational</div>
            <div style="font-size: 0.82rem; color: #475569; line-height: 1.6;">
                • Model: <b>InsightFace ArcFace buffalo_l (512-D)</b><br>
                • Operating Threshold (t): <code>{active_threshold}</code><br>
                • Ambiguity Margin (m): <code>{active_margin}</code><br>
                • Required Stability: <code>{active_consecutive} frames</code><br>
                • Anti-Duplicate Rule: <b>1 verified entry per student / day</b><br>
                • Camera Index: <code>{active_cam_index}</code>
            </div>
            <div style="margin-top: 1rem; padding: 0.75rem; background: #f8fafc; border-radius: 8px; border: 1px solid #e2e8f0; font-size: 0.75rem; color: #64748b;">
                💡 <b>Status Indicator Guide:</b><br>
                <span class="status-pill status-pill-green" style="margin-top:4px;">GREEN: VERIFIED & MARKED</span><br>
                <span class="status-pill status-pill-amber" style="margin-top:4px;">AMBER: ALREADY LOGGED TODAY</span><br>
                <span class="status-pill status-pill-cyan" style="margin-top:4px;">CYAN: VERIFYING</span><br>
                <span class="status-pill status-pill-orange" style="margin-top:4px;">ORANGE: UNKNOWN / UNCERTAIN</span><br>
                <span class="status-pill status-pill-red" style="margin-top:4px;">RED: UNKNOWN / REJECTED</span>
            </div>
        </div>
        """, unsafe_allow_html=True)
        return

    # CAMERA ACTIVE STREAMING LOOP (Universal USB / IP / RTSP / FFmpeg Stream)
    cap, open_err = open_camera_with_backoff(
        selected_stream_cfg,
        max_retries=2,
        base_delay_sec=0.2,
    )
    if cap is None or not cap.isOpened():
        st.session_state.camera_active = False
        frame_placeholder.error(
            f"❌ Unable to connect to camera source ({selected_stream_cfg.get('camera_id', f'USB {active_cam_index}')}): {open_err or 'Unavailable'}\n\n"
            "Troubleshooting Steps:\n"
            "1. If using the built-in laptop webcam on Windows, run via native Windows HTTPS launcher (`main.py --dashboard --https`) rather than Linux Docker Desktop.\n"
            "2. Ensure no other application (Zoom, Teams, Camera app, or another classroom session) is holding the webcam.\n"
            "3. For IP/RTSP streams, verify network reachability and environment secret variable."
        )
        return

    tracker = LiveAttendanceTracker(consecutive_required=active_consecutive)
    tracker.refresh_enrolled_students()

    try:
        while st.session_state.camera_active:
            ret, frame = cap.read()
            if not ret:
                status_alert_placeholder.warning("⚠️ Frame dropped from camera stream. Re-reading...")
                break

            annotated_frame, face_evals, newly_recorded = tracker.process_frame(
                frame=frame,
                threshold=active_threshold,
                min_margin=active_margin,
                auto_record=auto_record_toggle
            )

            # Display video frame
            rgb_frame = cv2.cvtColor(annotated_frame, cv2.COLOR_BGR2RGB)
            frame_placeholder.image(rgb_frame, channels="RGB", width="stretch")

            # Update Biometric Analysis Panel
            if len(face_evals) == 0:
                info_card_placeholder.markdown("""
                <div style="background: #fffbeb; border: 1px solid #fde68a; border-radius: 12px; padding: 1.25rem;">
                    <div style="display: flex; align-items: center; gap: 6px;">
                        <span class="status-pill status-pill-amber">SCANNING</span>
                        <b style="color: #92400e; font-size: 0.95rem;">Searching for Faces...</b>
                    </div>
                    <p style="margin-top: 0.5rem; margin-bottom: 0; color: #78350f; font-size: 0.85rem;">
                        Position face directly in front of camera with adequate lighting.
                    </p>
                </div>
                """, unsafe_allow_html=True)
            elif len(face_evals) > 1:
                # Multiple faces in frame
                multi_html = f"""
                <div style="background: #eff6ff; border: 1px solid #bfdbfe; border-radius: 12px; padding: 1.25rem;">
                    <div style="display: flex; align-items: center; gap: 6px; margin-bottom: 8px;">
                        <span class="status-pill status-pill-blue">MULTI-FACE</span>
                        <b style="color: #1e40af; font-size: 0.95rem;">{len(face_evals)} Faces Detected Simultaneously</b>
                    </div>
                    <div style="font-size: 0.82rem; color: #1e3a8a; margin-bottom: 8px;">Independent facial evaluation:</div>
                    <ul style="margin: 0; padding-left: 18px; font-size: 0.82rem; color: #1e3a8a;">
                """
                for fe in face_evals:
                    safe_name = html.escape(str(fe.get("name", "")))
                    safe_sid = html.escape(str(fe.get("student_id", "")))
                    if fe["verified"]:
                        badge = "ALREADY RECORDED" if fe["already_marked"] else ("VERIFIED" if fe["status"] == "VERIFIED" else "STABILIZING")
                        multi_html += f"<li><b>{safe_name}</b> ({safe_sid}) — Score: <code>{fe['score']:.2f}</code> [{badge}]</li>"
                    elif fe["is_ambiguous"]:
                        multi_html += f"<li><b>Ambiguous Match</b> — Margin: <code>{fe['score_margin']:.2f} < {active_margin}</code> [UNCERTAIN]</li>"
                    else:
                        multi_html += f"<li><b>Unknown Person</b> — Score: <code>{fe['score']:.2f}</code> [REJECTED]</li>"
                multi_html += "</ul></div>"
                info_card_placeholder.markdown(multi_html, unsafe_allow_html=True)
            else:
                fe = face_evals[0]
                if fe["verified"]:
                    if fe["already_marked"]:
                        pill_class = "status-pill-amber"
                        badge_text = "ALREADY LOGGED TODAY"
                        card_border = "#f59e0b"
                        card_bg = "#fffbeb"
                        card_text = "#92400e"
                    elif fe["status"] == "VERIFIED":
                        pill_class = "status-pill-green"
                        badge_text = "VERIFIED & MARKED"
                        card_border = "#10b981"
                        card_bg = "#ecfdf5"
                        card_text = "#065f46"
                    else:
                        pill_class = "status-pill-cyan"
                        badge_text = f"VERIFYING ({fe['consecutive_count']}/{fe['consecutive_required']})"
                        card_border = "#06b6d4"
                        card_bg = "#ecfeff"
                        card_text = "#155e75"

                    punc_color = "#059669" if fe["punctuality"] == "ON TIME" else ("#d97706" if fe["punctuality"] == "LATE" else "#dc2626")
                    safe_name = html.escape(str(fe.get("name", "")))
                    safe_sid = html.escape(str(fe.get("student_id", "")))
                    safe_dept = html.escape(str(fe.get("department", "")))
                    safe_punc = html.escape(str(fe.get("punctuality", "")))

                    info_card_placeholder.markdown(f"""
                    <div style="background: {card_bg}; border: 1.5px solid {card_border}; border-radius: 12px; padding: 1.25rem;">
                        <span class="status-pill {pill_class}">{badge_text}</span>
                        <h3 style="color: {card_text}; margin: 8px 0 2px 0; font-size: 1.25rem; font-weight: 700;">{safe_name}</h3>
                        <div style="font-size: 0.85rem; color: #475569; margin-bottom: 8px;">
                            <b>ID:</b> <code>{safe_sid}</code> &nbsp;|&nbsp; <b>Dept:</b> {safe_dept}
                        </div>
                        <div style="border-top: 1px solid rgba(0,0,0,0.06); padding-top: 8px; font-size: 0.82rem; color: #334155; line-height: 1.6;">
                            • Cosine Similarity: <b>{fe['score']:.4f}</b> (Threshold: {active_threshold})<br>
                            • Decision Margin: <b>+{fe['score_margin']:.4f}</b> (Margin: {active_margin})<br>
                            • Punctuality: <b style="color: {punc_color};">{safe_punc}</b><br>
                            • Frame Stability: <b>{fe['consecutive_count']}/{fe['consecutive_required']} frames</b>
                        </div>
                    </div>
                    """, unsafe_allow_html=True)
                elif fe["is_ambiguous"]:
                    info_card_placeholder.markdown(f"""
                    <div style="background: #fff7ed; border: 1.5px solid #f97316; border-radius: 12px; padding: 1.25rem;">
                        <span class="status-pill status-pill-orange">UNKNOWN / UNCERTAIN</span>
                        <h4 style="color: #9a3412; margin: 8px 0 4px 0; font-weight: 700;">Ambiguous Biometric Match</h4>
                        <p style="margin: 0; font-size: 0.82rem; color: #7c2d12; line-height: 1.5;">
                            Score meets threshold (<code>{fe['score']:.4f}</code>), but margin to second-best candidate (<code>{fe['score_margin']:.4f}</code>) is below required margin <code>{active_margin}</code>.
                        </p>
                        <div style="margin-top: 6px; font-size: 0.78rem; font-weight: 600; color: #9a3412;">
                            ⛔ Attendance rejected to prevent false identification.
                        </div>
                    </div>
                    """, unsafe_allow_html=True)
                else:
                    info_card_placeholder.markdown(f"""
                    <div style="background: #fef2f2; border: 1.5px solid #ef4444; border-radius: 12px; padding: 1.25rem;">
                        <span class="status-pill status-pill-red">UNKNOWN / REJECTED</span>
                        <h4 style="color: #991b1b; margin: 8px 0 4px 0; font-weight: 700;">Face Not Recognized</h4>
                        <p style="margin: 0; font-size: 0.82rem; color: #7f1d1d; line-height: 1.5;">
                            Highest match score is <code>{fe['score']:.4f}</code> (Below threshold <code>{active_threshold}</code>).
                        </p>
                        <div style="margin-top: 6px; font-size: 0.78rem; font-weight: 600; color: #991b1b;">
                            ⛔ No attendance logged.
                        </div>
                    </div>
                    """, unsafe_allow_html=True)

            if newly_recorded:
                for rec in newly_recorded:
                    log_feedback_placeholder.success(f"🎉 **Attendance Recorded!** {rec['name']} ({rec['student_id']}) logged at {rec['time']} [{classify_punctuality(rec['time'])}].")
                today_df = load_today_attendance_df()
                display_roster(today_df)

            time.sleep(0.03)

    except Exception as e:
        status_alert_placeholder.error(f"❌ Camera stream exception: {e}")
    finally:
        cap.release()
        status_alert_placeholder.info("🔒 Camera session released.")


def render_snapshot_verification():
    """Manual single-frame camera snapshot verification mode."""
    v_col1, v_col2 = st.columns([1, 1])

    with v_col1:
        mode = st.radio("Verification Type:", ["1:N Identification (Auto-Match Face)", "1:1 Claimed Verification (ID Check)"], horizontal=True, key="snap_mode")
        claimed_id = None
        if mode == "1:1 Claimed Verification (ID Check)":
            student_choices = students_df["student_id"].tolist() if not students_df.empty else ["DS001"]
            claimed_id = st.selectbox("Select Claimed Student ID:", student_choices, key="snap_claimed_id")

        camera_photo = st.camera_input("Position face in center and capture snapshot:")
        query_image = None
        if camera_photo is not None:
            img_pil = Image.open(camera_photo)
            query_image = cv2.cvtColor(np.array(img_pil), cv2.COLOR_RGB2BGR)

    with v_col2:
        st.markdown("<h4 style='color: #0f172a; font-weight: 600;'>🎯 Snapshot Verification Result</h4>", unsafe_allow_html=True)
        if query_image is not None:
            st.image(cv2.cvtColor(query_image, cv2.COLOR_BGR2RGB), caption="Captured Snapshot", width=380)
            run_single_image_evaluation(query_image, mode, claimed_id, active_threshold, active_margin)
        else:
            st.info("👈 Capture a snapshot with the camera above to begin.")


def render_file_upload_verification():
    """Manual image file upload verification mode."""
    v_col1, v_col2 = st.columns([1, 1])

    with v_col1:
        mode = st.radio("Verification Type:", ["1:N Identification (Auto-Match Face)", "1:1 Claimed Verification (ID Check)"], horizontal=True, key="upload_mode")
        claimed_id = None
        if mode == "1:1 Claimed Verification (ID Check)":
            student_choices = students_df["student_id"].tolist() if not students_df.empty else ["DS001"]
            claimed_id = st.selectbox("Select Claimed Student ID:", student_choices, key="upload_claimed_id")

        uploaded_file = st.file_uploader("Choose an image (JPEG/PNG):", type=["jpg", "jpeg", "png"], key="upload_file")
        query_image = None
        if uploaded_file is not None:
            img_pil = Image.open(uploaded_file)
            query_image = cv2.cvtColor(np.array(img_pil), cv2.COLOR_RGB2BGR)

    with v_col2:
        st.markdown("<h4 style='color: #0f172a; font-weight: 600;'>🎯 Image Verification Result</h4>", unsafe_allow_html=True)
        if query_image is not None:
            st.image(cv2.cvtColor(query_image, cv2.COLOR_BGR2RGB), caption="Uploaded Query Image", width=380)
            run_single_image_evaluation(query_image, mode, claimed_id, active_threshold, active_margin)
        else:
            st.info("👈 Upload an image file to begin.")


def run_single_image_evaluation(query_image, mode, claimed_id, threshold, min_margin):
    """Processes a single captured or uploaded image using hardened verification & validation."""
    if not has_permission(user_role, "live_attendance"):
        st.error("⛔ Access Denied: Your role is not permitted to perform attendance verification.")
        return

    with st.spinner("Analyzing face biometrics..."):
        if mode == "1:1 Claimed Verification (ID Check)" and claimed_id:
            res = verify_student(
                student_id=claimed_id,
                image_or_path=query_image,
                record_on_verify=False,
                threshold=threshold,
                quality_check=True,
            )
            sim = float(res.get("similarity_score", 0.0))
            st.progress(float(min(1.0, max(0.0, sim))))
            st.write(f"**Similarity Score:** `{sim:.4f}` (Threshold: `{threshold}`)")

            if res.get("verified"):
                st.success(f"✅ **VERIFIED! Identity Confirmed:** {res['name']} ({res['student_id']})")
                curr_time = datetime.now().strftime("%H:%M:%S")
                punc = classify_punctuality(curr_time)
                st.info(f"⏰ Arrival Time: **{curr_time}** | Punctuality: **{punc}**")

                if st.button("📝 Confirm & Record Attendance", key="rec_snap_1_1"):
                    att_res = record_attendance(
                        student_id=res["student_id"],
                        name=res["name"],
                        department=res["department"],
                        similarity_score=sim,
                        verification_status="VERIFIED"
                    )
                    if att_res["status"] == "DUPLICATE":
                        st.warning(f"⚠️ {res['name']} is ALREADY marked present today.")
                    elif att_res.get("success"):
                        st.balloons()
                        st.success(f"🎉 Attendance successfully logged for {res['name']}!")
                    else:
                        st.error(f"❌ {att_res.get('message', 'Failed to record attendance.')}")
            else:
                st.error(f"⛔ **REJECTED!** {res.get('message', 'Identity mismatch or quality check failed.')}")
            return

        # Hardened 1:N Identification
        enrolled_students = load_enrolled_students()
        if not enrolled_students:
            st.warning("⚠️ No active enrolled student templates with consent found.")
            return

        try:
            faces = face_engine.detect_faces(query_image)
        except Exception as exc:
            st.error(f"❌ Image analysis failed: {exc}")
            return

        if len(faces) == 0:
            st.error("❌ No face detected in the image. Please ensure good lighting and clear face alignment.")
            return
        if len(faces) > 1:
            st.error(f"❌ Multiple faces ({len(faces)}) detected in single-image verification. Please provide an image with exactly one face (or use Live Multi-Face Stream).")
            return

        face = faces[0]
        q_ok, q_msg = face_engine.check_quality(query_image, face)
        if not q_ok:
            st.error(f"❌ Face quality check failed: {q_msg}")
            return

        valid_q, valid_q_emb, emb_msg = face_engine.validate_embedding(getattr(face, "embedding", None))
        if not valid_q or valid_q_emb is None:
            st.error(f"❌ Invalid face embedding: {emb_msg}")
            return

        match_info = face_engine.identify_1_to_n(
            query_embedding=valid_q_emb,
            enrolled_students=enrolled_students,
            threshold=threshold,
            min_margin=min_margin
        )

        if match_info["verified"] and match_info["best_student"]:
            student = match_info["best_student"]
            score = match_info["best_score"]
            margin = match_info["score_margin"]

            st.progress(float(min(1.0, max(0.0, score))))
            st.success(f"✅ **MATCH FOUND: {student['name']}**")

            c1, c2 = st.columns(2)
            with c1:
                st.write(f"**Student ID:** `{student['student_id']}`")
                st.write(f"**Department:** {student['department']}")
            with c2:
                st.write(f"**Match Confidence:** `{score:.4f}`")
                st.write(f"**Margin:** `+{margin:.4f}`")
                curr_time = datetime.now().strftime("%H:%M:%S")
                punc = classify_punctuality(curr_time)
                st.write(f"**Punctuality:** `{punc}`")

            if st.button("📝 Log Attendance Now", key="rec_snap_1_n"):
                res = record_attendance(
                    student_id=student["student_id"],
                    name=student["name"],
                    department=student["department"],
                    similarity_score=score,
                    verification_status="VERIFIED"
                )
                if res["status"] == "DUPLICATE":
                    st.warning(f"⚠️ {student['name']} is ALREADY marked present today.")
                elif res.get("success"):
                    st.balloons()
                    st.success(f"🎉 Attendance successfully logged for {student['name']}!")
                else:
                    st.error(f"❌ {res.get('message', 'Failed to record attendance.')}")
        elif match_info["is_ambiguous"]:
            st.warning(f"⚠️ **UNCERTAIN IDENTITY: Ambiguous Match!** Top score {match_info['best_score']:.4f} but margin ({match_info['score_margin']:.4f}) < {min_margin}. Attendance not recorded.")
        else:
            st.error(f"⛔ **UNKNOWN FACE! Highest score: {match_info['best_score']:.4f} < Threshold {threshold}**")


# ==================================================
# VIEW 3: 👥 STUDENT MANAGEMENT & RBAC USER ADMIN
# ==================================================
def render_student_management_view():
    if not has_permission(user_role, "view_students"):
        st.error("⛔ Access Denied: You do not have permission to view student management.")
        return

    render_platform_banner(
        "Academic, Student & Classroom Administration",
        "Manage student academic/biometric profiles, departments, faculty, classrooms, authorized cameras, timetable, and RBAC accounts.",
    )

    is_admin = has_permission(user_role, "manage_users")
    if is_admin:
        tab_labels = [
            "📋 Registered Students Directory",
            "✍️ Enroll New Student",
            "✏️ Edit / Deactivate Students",
            "🔍 Biometric Templates",
            "🔐 User & RBAC Management",
            "🏛️ Academic & Faculty Setup",
            "🏫 Classrooms & Cameras",
            "🗓️ Timetable",
        ]
    else:
        tab_labels = [
            "📋 Registered Students Directory",
            "🔍 Biometric Templates",
        ]

    sm_tabs = st.tabs(tab_labels)

    # TAB 0: Directory
    with sm_tabs[0]:
        st.markdown("<h4 style='color: #0f172a; font-weight: 600; font-size: 1.1rem;'>Enrolled Student Registry</h4>", unsafe_allow_html=True)
        full_dir = get_student_directory()
        if not full_dir:
            st.info("No students registered in database.")
        else:
            dir_df = pd.DataFrame(full_dir)
            s_filter_col1, s_filter_col2, s_filter_col3, s_filter_col4 = st.columns([2, 1, 1, 1])
            with s_filter_col1:
                search_student = st.text_input("🔍 Search Student by Name, Roll No, or ID:", "", placeholder="Type name, roll number, or ID...")
            with s_filter_col2:
                dept_filter = st.selectbox("Department:", ["All"] + sorted(dir_df["department"].unique().tolist()), key="sm_dept_filter")
            with s_filter_col3:
                sec_opts = ["All"] + sorted([x for x in dir_df["section"].unique().tolist() if x])
                sec_filter = st.selectbox("Section:", sec_opts, key="sm_sec_filter")
            with s_filter_col4:
                status_filter = st.selectbox("Status:", ["All", "Active (yes)", "Inactive"], key="sm_status_filter")

            view_df = dir_df.copy()
            if search_student:
                view_df = view_df[
                    view_df["name"].str.contains(search_student, case=False, na=False) |
                    view_df["student_id"].str.contains(search_student, case=False, na=False) |
                    view_df["roll_number"].str.contains(search_student, case=False, na=False)
                ]
            if dept_filter != "All":
                view_df = view_df[view_df["department"] == dept_filter]
            if sec_filter != "All":
                view_df = view_df[view_df["section"] == sec_filter]
            if status_filter == "Active (yes)":
                view_df = view_df[view_df["consent_status"].str.lower() == "yes"]
            elif status_filter == "Inactive":
                view_df = view_df[view_df["consent_status"].str.lower() != "yes"]

            view_df["Enrollment Status"] = view_df["consent_status"].apply(
                lambda c: "✅ Active & Enrolled" if str(c).lower() == "yes" else "⏸️ Inactive / Deactivated"
            )
            display_df = view_df.rename(columns={
                "student_id": "Student ID",
                "roll_number": "Roll Number",
                "name": "Full Name",
                "department": "Department",
                "branch": "Branch",
                "academic_year": "Academic Year",
                "current_year": "Year",
                "semester": "Semester",
                "section": "Section",
                "email": "Email",
                "created_at": "Enrolled Date",
            })
            st.dataframe(
                display_df[["Student ID", "Roll Number", "Full Name", "Branch", "Year", "Semester", "Section", "Academic Year", "Enrollment Status", "Enrolled Date"]],
                width="stretch",
                hide_index=True
            )

    if is_admin:
        # TAB 1: Enroll New Student
        with sm_tabs[1]:
            st.markdown("<h4 style='color: #0f172a; font-weight: 600; font-size: 1.1rem;'>Biometric & Academic Student Enrollment</h4>", unsafe_allow_html=True)
            e_col1, e_col2 = st.columns([1.15, 1])

            with e_col1:
                with st.form("enrollment_form"):
                    r_a, r_b = st.columns(2)
                    new_id = r_a.text_input("Student ID (e.g. ST23CSE001):").strip()
                    new_roll = r_b.text_input("Roll Number (unique, e.g. 23CSE001):").strip()
                    new_name = st.text_input("Full Name:").strip()

                    r_c, r_d = st.columns(2)
                    new_dept = r_c.selectbox("Department:", ["CSE", "CSE-DS", "CSE-AIML", "IT", "ECE", "EEE", "MECH", "CIVIL"])
                    new_branch = r_d.text_input("Branch:", value="CSE (Data Science)")

                    r_e, r_f, r_g = st.columns(3)
                    new_acad_yr = r_e.text_input("Academic Year:", value="2023-2027")
                    new_year = r_f.selectbox("Current Year:", ["1", "2", "3", "4"])
                    new_sem = r_g.selectbox("Semester:", ["1", "2", "3", "4", "5", "6", "7", "8"], index=6)

                    r_h, r_i, r_j = st.columns(3)
                    new_sec = r_h.text_input("Section:", value="A")
                    new_email = r_i.text_input("College Email:", placeholder="student@college.edu")
                    new_phone = r_j.text_input("Phone (optional):", placeholder="9876543210")

                    st.caption("Notice & Consent: Facial biometric embeddings are used solely for authorized classroom attendance; manual faculty verification remains available as a non-biometric alternative.")
                    consent_check = st.checkbox("Student acknowledges institutional notice and provides informed consent for facial biometric enrollment.")

                    enroll_image_source = st.radio("Photo Capture Mode:", ["Webcam Capture", "Upload Image File"], horizontal=True)
                    enroll_submit = st.form_submit_button("🚀 Commit Student Enrollment", width="stretch")

            with e_col2:
                st.markdown("<h5 style='color: #0f172a; font-weight: 600;'>📷 Student Portrait Preview (Primary + Multi-Angle)</h5>", unsafe_allow_html=True)
                enroll_image = None
                extra_imgs = []
                angle_imgs = {}
                if enroll_image_source == "Webcam Capture":
                    enroll_cam = st.camera_input("Capture Front-Facing Primary Portrait:")
                    if enroll_cam is not None:
                        img_pil = Image.open(enroll_cam)
                        enroll_image = cv2.cvtColor(np.array(img_pil), cv2.COLOR_RGB2BGR)
                    with st.expander("📐 Optional Multi-Angle Webcam Captures (Left / Right / Up / Down)", expanded=False):
                        for ang_key, ang_lbl in (
                            ("left", "Slight Left Turn"),
                            ("right", "Slight Right Turn"),
                            ("up", "Slight Upward Angle"),
                            ("down", "Slight Downward Angle"),
                        ):
                            ang_cam = st.camera_input(f"Capture {ang_lbl}:", key=f"enroll_cam_{ang_key}")
                            if ang_cam is not None:
                                apil = Image.open(ang_cam)
                                angle_imgs[ang_key] = cv2.cvtColor(np.array(apil), cv2.COLOR_RGB2BGR)
                else:
                    enroll_file = st.file_uploader("Upload front-facing primary portrait:", type=["jpg", "jpeg", "png"], key="enroll_upload")
                    if enroll_file is not None:
                        img_pil = Image.open(enroll_file)
                        enroll_image = cv2.cvtColor(np.array(img_pil), cv2.COLOR_RGB2BGR)
                    with st.expander("📐 Optional Multi-Angle Uploads (Left / Right / Up / Down)", expanded=False):
                        for ang_key, ang_lbl in (
                            ("left", "Slight Left Turn"),
                            ("right", "Slight Right Turn"),
                            ("up", "Slight Upward Angle"),
                            ("down", "Slight Downward Angle"),
                        ):
                            af = st.file_uploader(f"Upload {ang_lbl}:", type=["jpg", "jpeg", "png"], key=f"enroll_up_{ang_key}")
                            if af is not None:
                                apil = Image.open(af)
                                angle_imgs[ang_key] = cv2.cvtColor(np.array(apil), cv2.COLOR_RGB2BGR)
                    extra_files = st.file_uploader("Or upload additional angles (batch):", type=["jpg", "jpeg", "png"], accept_multiple_files=True, key="enroll_extra_uploads")
                    if extra_files:
                        for ef in extra_files[:4]:
                            epil = Image.open(ef)
                            extra_imgs.append(cv2.cvtColor(np.array(epil), cv2.COLOR_RGB2BGR))

                if enroll_image is not None:
                    st.image(cv2.cvtColor(enroll_image, cv2.COLOR_BGR2RGB), caption="Primary Portrait Preview", width=260)

            if enroll_submit:
                if not new_id or not new_name:
                    st.error("Please provide both Student ID and Full Name.")
                elif not consent_check:
                    st.error("Student informed consent is required to register biometrics.")
                elif enroll_image is None:
                    st.error("Please capture or upload a student portrait.")
                else:
                    with st.spinner("Analyzing face biometrics and generating normalized 512-D template..."):
                        res = enroll_student(
                            student_id=new_id,
                            name=new_name,
                            department=new_dept,
                            year=new_year,
                            image_or_path=enroll_image,
                            consent="yes",
                            roll_number=new_roll or new_id,
                            branch=new_branch,
                            academic_year=new_acad_yr,
                            current_year=new_year,
                            semester=new_sem,
                            section=new_sec,
                            email=new_email or None,
                            phone=new_phone or None,
                            extra_images=extra_imgs or None,
                            angle_images=angle_imgs or None,
                            actor_username=st.session_state.get("username", "admin"),
                        )

                        if res["success"]:
                            st.balloons()
                            st.success(f"🎉 **{res['message']}**")
                            st.json({
                                "Student ID": res["student_id"],
                                "Roll Number": res.get("roll_number"),
                                "Name": res["name"],
                                "Branch / Section": f"{res.get('branch')} | Sem {res.get('semester')} | Sec {res.get('section')}",
                                "Embedding Dimensions": "512-D ArcFace Vector",
                                "Accepted Angles": res.get("accepted_angles", ["front"]),
                                "Images Combined": res.get("image_count", 1),
                            })
                            if res.get("sample_summary"):
                                st.markdown("**📊 Multi-Angle Enrollment Sample Summary**")
                                st.dataframe(pd.DataFrame(res["sample_summary"]), width="stretch", hide_index=True)
                        elif res.get("duplicate_face"):
                            st.warning(f"⚠️ **Manual Review Required:** {res['message']}")
                        else:
                            st.error(f"❌ {res['message']}")

        # TAB 2: Edit / Deactivate / Safe Delete
        with sm_tabs[2]:
            st.markdown("<h4 style='color: #0f172a; font-weight: 600; font-size: 1.1rem;'>Edit Profile & Lifecycle Control</h4>", unsafe_allow_html=True)
            if students_df.empty:
                st.info("No students available.")
            else:
                sel_sid = st.selectbox("Select Student ID:", students_df["student_id"].tolist(), key="edit_sid_select")
                cur_row = students_df[students_df["student_id"] == sel_sid].iloc[0]
                is_currently_active = str(cur_row["consent_status"]).lower() == "yes"

                ed_col1, ed_col2 = st.columns([1.2, 1])
                with ed_col1:
                    with st.form("edit_student_form"):
                        ed_name = st.text_input("Full Name:", value=str(cur_row["name"]))
                        dept_choices = ["CSE-DS", "CSE-AIML", "CSE", "IT", "ECE", "EEE", "MECH", "CIVIL"]
                        cur_dept = str(cur_row["department"])
                        if cur_dept not in dept_choices:
                            dept_choices.insert(0, cur_dept)
                        ed_dept = st.selectbox("Department:", dept_choices, index=dept_choices.index(cur_dept))
                        year_choices = ["1", "2", "3", "4"]
                        cur_year = str(cur_row["year"])
                        if cur_year not in year_choices:
                            year_choices.insert(0, cur_year)
                        ed_year = st.selectbox("Academic Year:", year_choices, index=year_choices.index(cur_year))
                        save_ed = st.form_submit_button("💾 Save Student Profile", width="stretch")

                    if save_ed:
                        upd_res = update_student_details(sel_sid, ed_name, ed_dept, ed_year)
                        if upd_res["success"]:
                            st.success(upd_res["message"])
                            st.rerun()
                        else:
                            st.error(upd_res["message"])

                with ed_col2:
                    st.markdown(f"**Current Biometric Status:** `{'ACTIVE' if is_currently_active else 'INACTIVE'}`")
                    st.caption("Deactivating disables biometric recognition while preserving all historical attendance logs.")
                    if is_currently_active:
                        if st.button("⏸️ Deactivate Student", key="btn_deact_stu", width="stretch"):
                            st_res = set_student_active_status(sel_sid, False)
                            if st_res["success"]:
                                st.warning(st_res["message"])
                                st.rerun()
                            else:
                                st.error(st_res["message"])
                    else:
                        if st.button("▶️ Reactivate Student", key="btn_react_stu", width="stretch"):
                            st_res = set_student_active_status(sel_sid, True)
                            if st_res["success"]:
                                st.success(st_res["message"])
                                st.rerun()
                            else:
                                st.error(st_res["message"])

                    st.divider()
                    confirm_del = st.checkbox(f"Confirm permanent deletion of {sel_sid} (only allowed if 0 attendance records exist)", key="confirm_del_stu")
                    if st.button("🗑️ Delete Student Record", disabled=not confirm_del, key="btn_del_stu", width="stretch"):
                        del_res = delete_student(sel_sid)
                        if del_res["success"]:
                            st.success(del_res["message"])
                            st.rerun()
                        else:
                            st.error(del_res["message"])

                    confirm_bio = st.checkbox(f"Confirm biometric removal only for {sel_sid} (keeps attendance history)", key="confirm_bio_del")
                    if st.button("🧹 Delete Student Biometrics (Retention)", disabled=not confirm_bio, key="btn_del_bio", width="stretch"):
                        bio_res = delete_student_biometrics(sel_sid, actor_username=st.session_state.get("username", "admin"))
                        if bio_res["success"]:
                            st.warning(bio_res["message"])
                            st.rerun()
                        else:
                            st.error(bio_res["message"])

        # TAB 3: Biometric Templates (Admin)
        templates_tab = sm_tabs[3]
    else:
        templates_tab = sm_tabs[1]

    with templates_tab:
        st.markdown("<h4 style='color: #0f172a; font-weight: 600; font-size: 1.1rem;'>Biometric Template Verification</h4>", unsafe_allow_html=True)
        enrolled_list = load_enrolled_students()
        st.write(f"Total Active Facial Templates: **{len(enrolled_list)}**")

        if not enrolled_list:
            st.info("No active facial templates loaded.")
        for s in enrolled_list:
            safe_s_name = html.escape(str(s["name"]))
            safe_s_id = html.escape(str(s["student_id"]))
            safe_s_dept = html.escape(str(s["department"]))
            safe_s_year = html.escape(str(s["year"]))
            st.markdown(f"""
            <div style="background: white; border: 1px solid #e2e8f0; border-radius: 10px; padding: 1rem 1.25rem; margin-bottom: 0.75rem;">
                <div style="display: flex; justify-content: space-between; align-items: center;">
                    <div>
                        <b style="font-size: 1.05rem; color: #0f172a;">{safe_s_name}</b> &nbsp;
                        <span class="status-pill status-pill-blue">{safe_s_id}</span>
                        <div style="font-size: 0.85rem; color: #64748b; margin-top: 2px;">
                            Department: {safe_s_dept} &nbsp;|&nbsp; Academic Year: {safe_s_year}
                        </div>
                    </div>
                    <div>
                        <span class="status-pill status-pill-green">512-D TENSOR LOADED</span>
                    </div>
                </div>
            </div>
            """, unsafe_allow_html=True)

    # TAB 4: Admin-Only User & RBAC Management
    if is_admin:
        with sm_tabs[4]:
            st.markdown("<h4 style='color: #0f172a; font-weight: 600; font-size: 1.1rem;'>RBAC User & Access Management</h4>", unsafe_allow_html=True)
            users_list = list_users(actor_role=user_role)
            if users_list:
                users_df = pd.DataFrame(users_list).rename(columns={
                    "username": "Username",
                    "role": "Role",
                    "full_name": "Full Name",
                    "is_active": "Active",
                    "linked_student_id": "Linked Student ID",
                    "created_at": "Created At",
                })
                st.dataframe(users_df, width="stretch", hide_index=True)

            u_col1, u_col2 = st.columns(2)
            with u_col1:
                st.markdown("**➕ Create User Account**")
                with st.form("create_rbac_user_form"):
                    cu_username = st.text_input("Username:", placeholder="e.g. prof_sharma or stu_ds001")
                    cu_fullname = st.text_input("Full Name:", placeholder="e.g. Dr. Sharma")
                    cu_role = st.selectbox("Role:", list(VALID_ROLES))
                    student_id_opts = [""] + (students_df["student_id"].tolist() if not students_df.empty else [])
                    cu_linked = st.selectbox("Linked Student ID (required for student role):", student_id_opts)
                    cu_password = st.text_input("Password (min 8 chars, letter + digit/symbol):", type="password")
                    cu_submit = st.form_submit_button("Create Account", width="stretch")

                if cu_submit:
                    res_cu = create_user_account(
                        username=cu_username,
                        password=cu_password,
                        role=cu_role,
                        full_name=cu_fullname,
                        linked_student_id=cu_linked or None,
                        enforce_password_policy=True,
                        actor_role=user_role,
                    )
                    if res_cu["success"]:
                        st.success(res_cu["message"])
                        st.rerun()
                    else:
                        st.error(res_cu["message"])

            with u_col2:
                st.markdown("**🛠️ Manage Existing Account**")
                if users_list:
                    sel_u = st.selectbox("Select Username:", [u["username"] for u in users_list], key="manage_user_sel")
                    u_info = next(u for u in users_list if u["username"] == sel_u)
                    with st.form("edit_rbac_user_form"):
                        eu_name = st.text_input("Full Name:", value=u_info["full_name"])
                        eu_role = st.selectbox("Role:", list(VALID_ROLES), index=list(VALID_ROLES).index(u_info["role"]) if u_info["role"] in VALID_ROLES else 0)
                        eu_linked = st.text_input("Linked Student ID (optional):", value=u_info["linked_student_id"] or "")
                        eu_save = st.form_submit_button("Update User Details", width="stretch")
                    if eu_save:
                        r_eu = update_user_details(sel_u, eu_name, eu_role, eu_linked or None, actor_role=user_role)
                        if r_eu["success"]:
                            st.success(r_eu["message"])
                            st.rerun()
                        else:
                            st.error(r_eu["message"])

                    with st.form("reset_pw_form"):
                        new_pw_val = st.text_input("New Password:", type="password")
                        pw_save = st.form_submit_button("🔑 Reset Password", width="stretch")
                    if pw_save:
                        r_pw = update_user_password(sel_u, new_pw_val, actor_role=user_role)
                        if r_pw["success"]:
                            st.success(r_pw["message"])
                        else:
                            st.error(r_pw["message"])

                    b1, b2 = st.columns(2)
                    with b1:
                        target_active = not u_info["is_active"]
                        if st.button("Activate" if target_active else "Deactivate", key="toggle_u_active", width="stretch"):
                            r_act = set_user_active(sel_u, target_active, actor_role=user_role)
                            if r_act["success"]:
                                st.success(r_act["message"])
                                st.rerun()
                            else:
                                st.error(r_act["message"])
                    with b2:
                        if st.button("Delete User", key="del_u_btn", width="stretch"):
                            r_del = delete_user(sel_u, actor_role=user_role)
                            if r_del["success"]:
                                st.success(r_del["message"])
                                st.rerun()
                            else:
                                st.error(r_del["message"])

            st.divider()
            st.markdown("**📜 Recent Security & Auth Audit Logs**")
            audit_logs = get_auth_audit_logs(limit=30, actor_role=user_role)
            if audit_logs:
                st.dataframe(pd.DataFrame(audit_logs), width="stretch", hide_index=True)
            else:
                st.info("No security audit events recorded yet.")

        # TAB 5: Academic & Faculty Setup
        with sm_tabs[5]:
            render_admin_academic_setup_tab()

        # TAB 6: Classrooms & Authorized Cameras
        with sm_tabs[6]:
            render_classroom_and_camera_tab()

        # TAB 7: Timetable Scheduler
        with sm_tabs[7]:
            render_timetable_tab()


# ==================================================
# VIEW 4: 📋 ATTENDANCE HISTORY
# ==================================================
def render_attendance_history_view():
    if not has_permission(user_role, "view_attendance_history"):
        st.error("⛔ Access Denied: You are not authorized to view institutional attendance history.")
        return

    render_platform_banner(
        "Attendance History & Audited Records",
        "Search, filter, inspect and export complete institutional attendance logs without exposing biometrics.",
    )

    if attendance_df.empty:
        st.info("No attendance records found in database.")
        return

    # Multi-Filter Toolbar
    col_s1, col_s2, col_s3, col_s4 = st.columns([2, 1.2, 1.2, 1.2])

    with col_s1:
        search_kw = st.text_input("🔍 Search Student:", placeholder="Search by student ID or name...")

    with col_s2:
        dates = ["All Dates"] + sorted(attendance_df["attendance_date"].unique().tolist(), reverse=True)
        sel_date = st.selectbox("Date:", dates)

    with col_s3:
        depts = ["All Departments"] + sorted(attendance_df["department"].unique().tolist())
        sel_dept = st.selectbox("Department:", depts, key="hist_dept")

    with col_s4:
        puncs = ["All Punctuality", "ON TIME", "LATE", "VERY LATE"]
        sel_punc = st.selectbox("Punctuality:", puncs)

    # Date Range Filter
    min_d = datetime.strptime(attendance_df["attendance_date"].min(), "%Y-%m-%d").date()
    max_d = datetime.strptime(attendance_df["attendance_date"].max(), "%Y-%m-%d").date()
    dr_col1, dr_col2, dr_col3 = st.columns([1.2, 1.2, 1.6])
    with dr_col1:
        start_d = st.date_input("From Date:", value=min_d, min_value=min_d, max_value=max_d, key="hist_start")
    with dr_col2:
        end_d = st.date_input("To Date:", value=max_d, min_value=min_d, max_value=max_d, key="hist_end")
    with dr_col3:
        statuses = ["All Statuses"] + sorted(attendance_df["verification_status"].unique().tolist())
        sel_status = st.selectbox("Verification Status:", statuses, key="hist_status")

    # Filter logic
    hist_df = attendance_df.copy()
    if search_kw:
        hist_df = hist_df[
            hist_df["name"].str.contains(search_kw, case=False, na=False) |
            hist_df["student_id"].str.contains(search_kw, case=False, na=False)
        ]
    if sel_date != "All Dates":
        hist_df = hist_df[hist_df["attendance_date"] == sel_date]
    else:
        hist_df = hist_df[
            (hist_df["attendance_date"] >= start_d.strftime("%Y-%m-%d")) &
            (hist_df["attendance_date"] <= end_d.strftime("%Y-%m-%d"))
        ]
    if sel_dept != "All Departments":
        hist_df = hist_df[hist_df["department"] == sel_dept]
    if sel_punc != "All Punctuality":
        hist_df = hist_df[hist_df["punctuality"] == sel_punc]
    if sel_status != "All Statuses":
        hist_df = hist_df[hist_df["verification_status"] == sel_status]

    st.write(f"Showing **{len(hist_df)}** matching attendance event(s):")

    st.dataframe(
        hist_df[[
            "id", "student_id", "name", "department",
            "attendance_date", "entry_time", "similarity_score",
            "verification_status", "punctuality"
        ]].rename(columns={
            "id": "Log ID",
            "student_id": "Student ID",
            "name": "Full Name",
            "department": "Department",
            "attendance_date": "Date",
            "entry_time": "Entry Time",
            "similarity_score": "Confidence",
            "verification_status": "Status",
            "punctuality": "Punctuality"
        }),
        width="stretch",
        hide_index=True
    )

    if has_permission(user_role, "export_reports"):
        st.divider()
        st.markdown("<h4 style='color: #0f172a; font-weight: 600;'>📥 Export Filtered Attendance Report</h4>", unsafe_allow_html=True)
        os.makedirs(EXPORTS_DIR, exist_ok=True)
        csv_data = sanitize_csv_dataframe(hist_df).to_csv(index=False).encode('utf-8')
        timestamp_str = datetime.now().strftime("%Y%m%d_%H%M%S")
        export_filename = f"kprit_attendance_{timestamp_str}.csv"

        st.download_button(
            label="⬇️ Download Attendance CSV",
            data=csv_data,
            file_name=export_filename,
            mime="text/csv",
            type="primary"
        )


# ==================================================
# VIEW 5: ⏰ PUNCTUALITY ANALYTICS & REPORTS
# ==================================================
def render_punctuality_view():
    if not has_permission(user_role, "view_punctuality"):
        st.error("⛔ Access Denied: You are not authorized to view punctuality analytics.")
        return

    render_platform_banner(
        "Punctuality Analytics & Reports",
        "Configurable timetable policy tracking, daily/monthly reports, absentee lists, and student attendance %.",
    )

    punc_cfg = get_punctuality_config()

    # Dynamic Schedule Rules Card
    st.markdown(f"""
    <div style="background: white; border: 1px solid #e2e8f0; border-radius: 12px; padding: 1.25rem; margin-bottom: 1.5rem; box-shadow: 0 1px 3px rgba(0,0,0,0.05);">
        <div style="font-weight: 700; color: #0f172a; margin-bottom: 0.5rem; font-size: 1rem;">🏛️ Active Institutional Punctuality Timetable Policy</div>
        <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 1rem; margin-top: 0.75rem;">
            <div style="background: #ecfdf5; border: 1px solid #a7f3d0; border-radius: 8px; padding: 0.75rem 1rem;">
                <span class="status-pill status-pill-green">ON TIME</span>
                <div style="font-weight: 700; color: #065f46; font-size: 1.1rem; margin-top: 4px;">{punc_cfg['on_time_start']} – {punc_cfg['on_time_end']}</div>
                <div style="font-size: 0.78rem; color: #047857; margin-top: 2px;">Includes arrivals up to {punc_cfg['on_time_end']}</div>
            </div>
            <div style="background: #fffbeb; border: 1px solid #fde68a; border-radius: 8px; padding: 0.75rem 1rem;">
                <span class="status-pill status-pill-amber">LATE</span>
                <div style="font-weight: 700; color: #92400e; font-size: 1.1rem; margin-top: 4px;">&gt; {punc_cfg['on_time_end']} – &lt; {punc_cfg['late_end']}</div>
                <div style="font-size: 0.78rem; color: #b45309; margin-top: 2px;">Grace period buffer window</div>
            </div>
            <div style="background: #fef2f2; border: 1px solid #fecaca; border-radius: 8px; padding: 0.75rem 1rem;">
                <span class="status-pill status-pill-red">VERY LATE</span>
                <div style="font-weight: 700; color: #991b1b; font-size: 1.1rem; margin-top: 4px;">&ge; {punc_cfg['late_end']}</div>
                <div style="font-size: 0.78rem; color: #b91c1c; margin-top: 2px;">Subject to administrative review</div>
            </div>
        </div>
    </div>
    """, unsafe_allow_html=True)

    p_tabs = st.tabs([
        "📊 Overview & Student Attendance %",
        "📅 Daily Summary & Absentees",
        "🗓️ Monthly & Department Reports",
        "🏫 Subject, Faculty & Classroom Reports",
    ])

    with p_tabs[0]:
        punc_summary = get_punctuality_summary()
        total_events = sum(punc_summary.values())
        on_time_pct = (punc_summary["ON TIME"] / total_events * 100) if total_events > 0 else 0.0

        st.markdown(f"""
        <div class="kpi-container">
            <div class="kpi-card">
                <div class="kpi-title" style="color: #059669;">✅ Total On-Time</div>
                <div class="kpi-value" style="color: #059669;">{_kpi_counter_html(punc_summary['ON TIME'])}</div>
                <div class="kpi-sub">{on_time_pct:.1f}% punctuality compliance</div>
            </div>
            <div class="kpi-card">
                <div class="kpi-title" style="color: #d97706;">⚠️ Total Late</div>
                <div class="kpi-value" style="color: #d97706;">{_kpi_counter_html(punc_summary['LATE'])}</div>
                <div class="kpi-sub">Inside grace buffer</div>
            </div>
            <div class="kpi-card">
                <div class="kpi-title" style="color: #dc2626;">🚨 Total Very Late</div>
                <div class="kpi-value" style="color: #dc2626;">{_kpi_counter_html(punc_summary['VERY LATE'])}</div>
                <div class="kpi-sub">Critical delayed arrivals</div>
            </div>
        </div>
        """, unsafe_allow_html=True)

        st.markdown("<h4 style='color: #0f172a; font-weight: 600; margin-top: 1.5rem;'>🧑‍🎓 Student Attendance % & Punctuality Breakdown</h4>", unsafe_allow_html=True)
        student_summary = get_student_attendance_summary()
        if not student_summary:
            st.info("No active registered students available yet.")
        else:
            stats_df = pd.DataFrame(student_summary).rename(columns={
                "student_id": "Student ID",
                "name": "Full Name",
                "department": "Department",
                "year": "Year",
                "days_present": "Days Present",
                "total_session_days": "Session Days",
                "days_absent": "Days Absent",
                "attendance_percentage": "Attendance %",
                "on_time": "On Time",
                "late": "Late",
                "very_late": "Very Late",
                "punctuality_percentage": "Punctuality %"
            })
            st.dataframe(stats_df, width="stretch", hide_index=True)

    with p_tabs[1]:
        d_col1, d_col2 = st.columns(2)
        with d_col1:
            sel_day = st.date_input("Select Date for Daily Report:", value=datetime.now().date(), key="punc_daily_date")
        with d_col2:
            d_depts = ["All Departments"] + (sorted(students_df["department"].unique().tolist()) if not students_df.empty else [])
            sel_d_dept = st.selectbox("Department Scope:", d_depts, key="punc_daily_dept")

        day_str = sel_day.strftime("%Y-%m-%d")
        d_sum = get_daily_attendance_summary(target_date=day_str, department=sel_d_dept)
        if d_sum["is_weekend"]:
            st.info(f"📅 **{day_str} ({d_sum['weekday']})** is a weekend.")
        if not d_sum["has_records"]:
            st.info(f"No verified attendance records logged on {day_str}.")

        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Active Students", d_sum["total_students"])
        m2.metric("Present", d_sum["present_count"])
        m3.metric("Absent", d_sum["absent_count"])
        m4.metric("Attendance %", f"{d_sum['attendance_percentage']:.1f}%")

        st.markdown("**🚫 Absentee List**")
        absentees = get_absent_students(target_date=day_str, department=sel_d_dept)
        if absentees:
            st.dataframe(pd.DataFrame(absentees), width="stretch", hide_index=True)
        else:
            st.success("All active students in scope were present on this date.")

    with p_tabs[2]:
        m_col1, m_col2, m_col3 = st.columns(3)
        now_dt = datetime.now()
        with m_col1:
            sel_year = st.number_input("Year:", min_value=2024, max_value=2035, value=now_dt.year, step=1, key="rep_year")
        with m_col2:
            sel_month = st.selectbox("Month:", list(range(1, 13)), index=now_dt.month - 1, key="rep_month")
        with m_col3:
            m_depts = ["All Departments"] + (sorted(students_df["department"].unique().tolist()) if not students_df.empty else [])
            sel_m_dept = st.selectbox("Department:", m_depts, key="rep_m_dept")

        monthly_rep = get_monthly_attendance_report(year=int(sel_year), month=int(sel_month), department=sel_m_dept)
        k1, k2, k3, k4 = st.columns(4)
        k1.metric("Session Days", monthly_rep["session_days"])
        k2.metric("Working Days", monthly_rep["working_days_in_month"])
        k3.metric("Verified Entries", monthly_rep["total_verified_records"])
        k4.metric("Avg Attendance %", f"{monthly_rep['average_attendance_percentage']:.1f}%")

        if monthly_rep["daily_breakdown"]:
            st.markdown("**Daily Breakdown**")
            st.dataframe(pd.DataFrame(monthly_rep["daily_breakdown"]), width="stretch", hide_index=True)
        else:
            st.info(f"No verified attendance sessions recorded in {monthly_rep['month_label']}.")

        st.markdown("**Department-wise Summary (Today)**")
        dept_sums = get_department_attendance_summary()
        if dept_sums:
            st.dataframe(pd.DataFrame(dept_sums), width="stretch", hide_index=True)

    with p_tabs[3]:
        render_session_reports_analytics_tab()


# ==================================================
# VIEW 6: 🎓 STUDENT PERSONAL PORTAL (STRICTLY SCOPED)
# ==================================================
def render_student_portal_view():
    render_platform_banner(
        "My Attendance & Punctuality Portal",
        "Personal attendance history, percentage tracking, subject-wise summary, and monthly punctuality analytics.",
        badge_text="KPRIT • STUDENT PORTAL",
    )

    now_dt = datetime.now()
    sp_col1, sp_col2 = st.columns(2)
    with sp_col1:
        sp_year = st.number_input("Report Year:", min_value=2024, max_value=2035, value=now_dt.year, step=1, key="sp_year")
    with sp_col2:
        sp_month = st.selectbox("Report Month:", list(range(1, 13)), index=now_dt.month - 1, key="sp_month")

    try:
        portal_data = get_scoped_student_portal_data(
            actor_role=user_role,
            linked_student_id=linked_student_id,
            year=int(sp_year),
            month=int(sp_month),
        )
    except PermissionError as exc:
        st.error(f"⛔ {exc}")
        return

    if not portal_data.get("found"):
        st.warning(f"No student profile found for ID '{portal_data.get('student_id')}'.")
        return

    prof = portal_data["profile"]
    ov = portal_data["overall_summary"]
    mo = portal_data["monthly_summary"]

    st.markdown(f"""
    <div style="background: white; border: 1px solid #e2e8f0; border-radius: 12px; padding: 1.25rem; margin-bottom: 1.25rem;">
        <div style="font-size: 1.15rem; font-weight: 700; color: #0f172a;">{html.escape(prof['name'])} <span class="status-pill status-pill-blue">{html.escape(prof['student_id'])}</span></div>
        <div style="color: #475569; font-size: 0.88rem; margin-top: 4px;">
            Roll Number: <b>{html.escape(prof.get('roll_number') or prof['student_id'])}</b> &nbsp;|&nbsp;
            Branch: <b>{html.escape(prof.get('branch') or prof['department'])}</b> &nbsp;|&nbsp;
            Year: <b>{html.escape(prof['year'])}</b> &nbsp;|&nbsp;
            Semester: <b>{html.escape(prof.get('semester') or 'N/A')}</b> &nbsp;|&nbsp;
            Section: <b>{html.escape(prof.get('section') or 'N/A')}</b> &nbsp;|&nbsp;
            Status: <b>{html.escape(prof['consent_status'])}</b>
        </div>
    </div>
    """, unsafe_allow_html=True)

    st.markdown(f"""
    <div class="kpi-container">
        <div class="kpi-card">
            <div class="kpi-title" style="color: #2563EB;">📊 Overall Attendance</div>
            <div class="kpi-value" style="color: #2563EB;">{ov['attendance_percentage']:.1f}%</div>
            <div class="kpi-sub">Target threshold: &ge; 75.0%</div>
        </div>
        <div class="kpi-card">
            <div class="kpi-title" style="color: #059669;">✅ Present / Sessions</div>
            <div class="kpi-value" style="color: #059669;">{_kpi_counter_html(ov['days_present'])} <span style="font-size:1.1rem; color:#64748b;">/ {_kpi_counter_html(ov['total_session_days'])}</span></div>
            <div class="kpi-sub">Verified days / conducted sessions</div>
        </div>
        <div class="kpi-card">
            <div class="kpi-title" style="color: #0d9488;">⏰ Punctuality Rate</div>
            <div class="kpi-value" style="color: #0d9488;">{ov['punctuality_percentage']:.1f}%</div>
            <div class="kpi-sub">On-time arrival ratio</div>
        </div>
        <div class="kpi-card">
            <div class="kpi-title" style="color: #7c3aed;">🗓️ {html.escape(portal_data['month_label'])}</div>
            <div class="kpi-value" style="color: #7c3aed;">{_kpi_counter_html(mo['days_present'])} <span style="font-size:1.1rem; color:#64748b;">/ {_kpi_counter_html(mo['total_session_days'])}</span></div>
            <div class="kpi-sub">{mo['attendance_percentage']:.1f}% monthly attendance</div>
        </div>
    </div>
    """, unsafe_allow_html=True)

    subj_rows = portal_data.get("subject_summary", [])
    if subj_rows:
        st.markdown("**📘 Subject-Wise Classroom Attendance**")
        df_sub = pd.DataFrame(subj_rows).rename(columns={
            "subject_code": "Code", "subject_name": "Subject",
            "classes_conducted": "Conducted", "classes_attended": "Attended",
            "classes_absent": "Missed", "attendance_percentage": "Attendance %",
        })
        st.dataframe(df_sub, width="stretch", hide_index=True)

    st.markdown("**📋 Personal Attendance History**")
    if portal_data["history"]:
        st.dataframe(pd.DataFrame(portal_data["history"]), width="stretch", hide_index=True)
    else:
        st.info("No personal attendance records logged yet.")


# ==================================================
# VIEW 7: ℹ️ SYSTEM INFORMATION & EVALUATION
# ==================================================
def render_system_info_view():
    if not has_permission(user_role, "view_system_info"):
        st.error("⛔ Access Denied.")
        return

    render_platform_banner(
        "System Architecture & Biometric Evaluation",
        "InsightFace model specifications, ArcFace 512-D embedding pipeline, and ROC / FAR-FRR performance metrics.",
        badge_text="KPRIT • BIOMETRIC ARCHITECTURE",
    )

    # Architecture Specifications Card
    st.markdown(r"""
    <div style="background: white; border: 1px solid #e2e8f0; border-radius: 12px; padding: 1.5rem; margin-bottom: 1.5rem; box-shadow: 0 1px 3px rgba(0,0,0,0.05);">
        <h4 style="color: #0f172a; margin-top: 0; font-weight: 700;">🔬 Deep Biometric Architecture Overview</h4>
        <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 1.25rem; margin-top: 1rem;">
            <div>
                <b>• Face Detection Backbone:</b><br>
                <span style="color: #475569; font-size: 0.9em;">RetinaFace (det_10g.onnx, ResNet-50 Feature Pyramid Network)</span>
            </div>
            <div>
                <b>• Feature Representation:</b><br>
                <span style="color: #475569; font-size: 0.9em;">ArcFace 512-Dimensional normalized angular embedding vector (w600k_r50.onnx)</span>
            </div>
            <div>
                <b>• Distance Metric:</b><br>
                <span style="color: #475569; font-size: 0.9em;">Normalized Cosine Similarity: <code>cos(&theta;) = (A &middot; B) / (&#8214;A&#8214; &#8214;B&#8214;)</code></span>
            </div>
            <div>
                <b>• Calibrated Operating Threshold:</b><br>
                <span style="color: #475569; font-size: 0.9em;"><code>t = 0.58</code> with ambiguity margin <code>m = 0.05</code></span>
            </div>
        </div>
    </div>
    """, unsafe_allow_html=True)

    # Charts
    c1, c2 = st.columns(2)
    plot1 = os.path.join(REPORTS_DIR, "far_frr_tradeoff.png")
    plot2 = os.path.join(REPORTS_DIR, "similarity_distribution.png")
    plot3 = os.path.join(REPORTS_DIR, "confusion_matrix.png")

    with c1:
        st.markdown("<h5 style='color: #0f172a; font-weight: 600;'>📈 FAR vs. FRR Trade-off Curve</h5>", unsafe_allow_html=True)
        if os.path.exists(plot1):
            st.image(plot1, width="stretch")
        else:
            st.info("Evaluation chart pending.")

    with c2:
        st.markdown("<h5 style='color: #0f172a; font-weight: 600;'>📊 Cosine Score Distribution</h5>", unsafe_allow_html=True)
        if os.path.exists(plot2):
            st.image(plot2, width="stretch")
        else:
            st.info("Distribution chart pending.")

    st.divider()

    cm_col, text_col = st.columns([1, 1.2])
    with cm_col:
        st.markdown("<h5 style='color: #0f172a; font-weight: 600;'>🎯 Confusion Matrix (t = 0.58)</h5>", unsafe_allow_html=True)
        if os.path.exists(plot3):
            st.image(plot3, width="stretch")

    with text_col:
        st.markdown("""
        <div style="background: white; border: 1px solid #e2e8f0; border-radius: 12px; padding: 1.25rem;">
            <h5 style="color: #0f172a; margin-top:0; font-weight: 700;">Biometric Security & Limitations Assessment</h5>
            <div style="font-size: 0.88rem; color: #334155; line-height: 1.6;">
                • <b>Local Benchmark Dataset:</b> 4 genuine + 1 impostor sample (<code>0.00%</code> FAR/FRR on this limited local test set; not a large-scale real-world guarantee)<br>
                • <b>Decision Margin Separation:</b> <code>0.4350</code> separation between impostor sample (0.1459) and lowest genuine sample (0.5809)<br>
                • <b>Ambiguity Protection:</b> Candidates within margin <code>&lt; 0.05</code> return <code>UNCERTAIN</code> with zero attendance logged<br>
                • <b>Security Architecture:</b> 100,000 PBKDF2-HMAC-SHA256 iterations, login throttling, RBAC isolation<br>
                • <b>Known Limitation (PAD):</b> Dedicated anti-spoofing / liveness detection is <b>not</b> implemented; presentation attacks (printed photos/screens) require supervised kiosk operation
            </div>
        </div>
        """, unsafe_allow_html=True)


# --------------------------------------------------
# Main Navigation Router (RBAC-Enforced)
# --------------------------------------------------
if selected_nav not in nav_options:
    st.error("⛔ Unauthorized navigation target for current role.")
elif selected_nav == "📊 Dashboard":
    render_main_dashboard()
elif selected_nav == "📸 Live Attendance & Verification":
    render_live_attendance_view()
elif selected_nav == "👥 Student Management":
    render_student_management_view()
elif selected_nav == "📋 Attendance History":
    render_attendance_history_view()
elif selected_nav == "⏰ Punctuality Analytics":
    render_punctuality_view()
elif selected_nav == "🎓 My Attendance Portal":
    render_student_portal_view()
elif selected_nav == "ℹ️ System Information":
    render_system_info_view()

st.divider()
st.markdown("""
<div style="text-align: center; color: #64748b; font-size: 0.8rem; padding: 0.5rem 0;">
    🏛️ <b>SMART CLASSROOM ATTENDANCE</b> • Multi-Classroom AI Attendance Automation • Kommuri Pratap Reddy Institute of Technology (KPRIT)<br>
    InsightFace ArcFace 512-D • Role-Based Access Control • Session-Audited Persistence
</div>
""", unsafe_allow_html=True)
