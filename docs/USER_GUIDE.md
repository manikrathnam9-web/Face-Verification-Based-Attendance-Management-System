# User Guide & Operations Manual
## Face Verification-Based Smart Attendance System

---

## 1. First-Time Setup & Starting the System

After a clean reset, the database contains **zero** students, **zero** attendance records, and only the environment-bootstrapped accounts (`admin` and `kiosk`).

1. Ensure `.env` defines unique, non-empty `ADMIN_PASSWORD` and `KIOSK_PASSWORD` values (see `.env.example`; no default passwords exist in source code).
2. Activate the virtual environment inside `Face_Verification_Attendance` and start the HTTPS portal:
```powershell
.\.venv\Scripts\Activate.ps1
python main.py --dashboard --https
```
3. Log in with your configured `admin` credentials from `.env`. From **👥 Student Management**, enroll new students (with informed consent) and create additional `faculty`, `student`, or `kiosk` accounts under **🔐 User & RBAC Management**.

Alternatively, launch the interactive CLI menu:
```powershell
python main.py
```

---

## 2. Role-Based Portal Guide

### 2.1 Administrator (`admin`)
Full institutional setup, monitoring, and security control:
1. **📊 Dashboard**: Infrastructure metrics (Faculty Registered, Active Classrooms, Subjects, Healthy Cameras, Active Sessions) plus daily attendance, punctuality, and trend visualizations.
2. **📸 Live Attendance & Verification**:
   - *🏫 Classroom Session & Multi-Face Camera*: Select Classroom/Subject or Today's Timetable slot, start/close sessions, inspect background camera worker preview & live student cards, resolve uncertain matches, or log audited manual corrections.
   - *🎥 Live Camera Stream / 📸 Snapshot / 📁 File Upload*: Legacy USB kiosk, 1:1, and 1:N modes.
3. **👥 Student Management** (8 Admin Tabs):
   - *📋 Registered Students Directory*: Filter by Name, Roll Number, Student ID, Department, Section, or Active/Inactive status.
   - *✍️ Enroll New Student*: Enter Roll Number, Branch, Academic Year, Current Year, Semester, Section, College Email, Phone, Informed Consent, and Primary + optional Extra Portrait Angles.
   - *✏️ Edit / Deactivate Students*: Edit profile, deactivate/reactivate, safely delete (if 0 logs), or run **Biometric Retention Deletion** (`.npy`/`.jpg` removal while keeping logs).
   - *🏛️ Academic & Faculty Setup*: Configure Departments, Branches, Academic Years, Semesters, Sections, Subjects, Faculty profiles, and Faculty-Subject-Classroom assignments.
   - *🏫 Classrooms & Cameras*: Configure Classrooms and Authorized USB/IP/RTSP Cameras (using `.env` secret references) and test hardware connectivity.
   - *🗓️ Timetable*: Schedule weekly classes with automatic classroom and faculty overlap detection.
   - *🔐 User & RBAC Management*: Manage user accounts and inspect Security Audit Logs.
4. **📋 Attendance History**: Search/filter complete logs and export CSV reports.
5. **⏰ Punctuality Analytics**: Student leaderboard, Daily Absentees, Monthly/Department summaries, and **🏫 Subject, Faculty & Classroom Reports** (with audited corrections history).

### 2.2 Faculty (`faculty`)
Authorized teaching, live session automation, and reporting:
- **📊 Dashboard**: Displays the **Faculty Academic Command Center** (Today's Timetable, Assigned Classrooms & Subjects, Recent Teaching Sessions) plus overview analytics.
- **📸 Live Attendance & Verification**: Start attendance sessions for assigned classrooms/subjects, run background multi-face camera tracking, approve/dismiss `UNCERTAIN` matches with a mandatory reason, apply manual corrections, and close sessions to finalize absentees.
- Read-only Student Directory/Templates, Attendance History, and Punctuality/Session Reports.

### 2.3 Student (`student`)
Personal self-service portal (`🎓 My Attendance Portal`):
- Displays personal Roll Number, Branch, Year, Semester, Section, Overall Attendance %, Punctuality Rate, **Subject-Wise Classroom Attendance** (Conducted/Attended/Missed/%), Monthly Summary, and scoped Attendance History.

### 2.4 Campus Kiosk Operator (`kiosk`)
Dedicated attendance station (`📸 Live Attendance & Verification` only):
- Start/stop webcam feed for automated `1:N` attendance or run snapshot/upload verification.
- Bounding box HUD colors:
  - **Green**: Verified & attendance marked (`ON TIME` / `LATE` / `VERY LATE`)
  - **Amber**: Already logged today (duplicate blocked)
  - **Cyan**: Verifying across consecutive frames (`1/3`, `2/3`)
  - **Orange**: `UNCERTAIN` (ambiguous match, no attendance recorded)
  - **Red**: `REJECTED` (unknown face, no attendance recorded)

---

## 3. CLI Quick Reference

| Command | Purpose |
| :--- | :--- |
| `python main.py --dashboard --https` | Launch HTTPS Streamlit portal |
| `python main.py --live` | Launch standalone OpenCV live kiosk (`Q`/`ESC` to quit) |
| `python main.py --enroll` | Interactive student enrollment wizard |
| `python main.py --verify <ID> <IMAGE>` | 1:1 verification check |
| `python main.py --image <IMAGE>` | 1:N batch image identification |
| `python main.py --summary` | Print CLI metrics summary |
| `python main.py --export` | Export attendance CSV to `data/exports/` |
| `python main.py --evaluate` | Regenerate FAR/FRR plots & report |
