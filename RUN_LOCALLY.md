# Run Locally on Windows 10 / 11
## KPRIT Face Verification-Based Attendance Management System

Follow these steps to run the complete application locally with your **laptop built-in webcam**, **external USB webcams**, or **authorized IP/RTSP classroom cameras**.

---

### 1. Prerequisites
- **OS:** Windows 10 or Windows 11 (64-bit)
- **Python:** Python `3.11` or `3.13` added to `PATH`
- **Hardware:** Standard CPU (no GPU required) + built-in or USB webcam (or authorized IP/RTSP stream)

---

### 2. One-Time Setup (`setup_project.bat`)

Double-click **`setup_project.bat`** (or run in PowerShell):

```powershell
git clone https://github.com/manikrathnam9-web/Face-Verification-Based-Attendance-Management-System.git
cd Face-Verification-Based-Attendance-Management-System
.\setup_project.bat
```

What `setup_project.bat` does safely:
1. Creates `.venv` (or reuses an existing `.venv`).
2. Installs dependencies from `requirements.txt`.
3. Copies `.env.example` to `.env` **only if `.env` does not already exist**.
4. Initializes the 19-table SQLite schema without overwriting any existing database records.
5. Probes host webcam availability (`Index 0`).

---

### 3. Configure `.env` Passwords (Required Before First Launch)

Open `.env` in Notepad or VS Code and replace placeholder passwords with strong unique values:

```env
ADMIN_PASSWORD=YourStrongAdminPassword#2026
KIOSK_PASSWORD=YourStrongKioskPassword#2026
```

- **Never commit `.env`** to Git.
- After signing in for the first time, use **Student Management -> User & RBAC Management** to create separate `faculty` and `student` accounts and rotate passwords as needed.

---

### 4. Launch Over HTTPS (`start_project.bat`)

Double-click **`start_project.bat`** or run:

```powershell
.\.venv\Scripts\python.exe main.py --dashboard --https
```

1. Wait until the terminal prints `https://localhost:8501`.
2. Open **`https://localhost:8501`** in Chrome or Edge.
3. **Local HTTPS Certificate Warning:** Because local development uses a self-signed certificate in `certs/`, your browser will show *"Your connection is not private"*. Click **Advanced -> Proceed to localhost (unsafe)** (or run `scripts/trust_local_cert.ps1` if you prefer trusting it locally).

> **Why native Windows HTTPS instead of Docker for laptop webcams?**  
> Windows Docker Desktop runs Linux containers that cannot directly mount Windows DirectShow USB webcams (`cv2.CAP_DSHOW`). Use `start_project.bat` for laptop/USB webcam demos, and Docker Compose (`docker compose up -d --build`) for network IP/RTSP deployments.

---

### 5. First-Time Classroom & Camera Walkthrough
1. Sign in as **Administrator** (`admin` + `ADMIN_PASSWORD`).
2. Open **Student Management -> Academic & Faculty Setup** and create a Department, Branch, Subject, and Faculty profile.
3. Open **Student Management -> Classrooms & Cameras**:
   - Click **Scan Host Built-in & USB Webcams** to confirm `Webcam Index 0`.
   - Register the camera (`BUILTIN_WEBCAM` / `USB_WEBCAM` / `IP_CAMERA` / `RTSP` / `NETWORK_STREAM`) and bind it to your Classroom ID.
   - For **IP/RTSP CCTV cameras**, enter the base URL without credentials (`rtsp://192.168.x.x:554/stream1`), put the username in `Camera Username`, and put the env var name (e.g., `CAM_101_PASSWORD`) in `Env Secret Var Name`, storing the actual password in `.env`.
   - Click **Test Connection** or **Live Stream Preview** to confirm frames arrive cleanly.
4. Enroll students with front + optional `left`/`right`/`up`/`down` angles under **Enroll New Student**.
5. Open **Live Attendance & Verification**, start a classroom session, select the authorized camera, click **Start Camera**, and close the session when finished to finalize absentees.

---

### 6. Clean Shutdown & Troubleshooting

- **Clean Shutdown:** Stop any active camera stream in the UI (or click **Close Session & Finalize Absentees**), then press **`Ctrl+C`** in the `start_project.bat` terminal window. All OpenCV camera handles and SQLite connections close cleanly.
- **Webcam Not Detected / Busy:**
  1. Close Zoom, Microsoft Teams, OBS, or the Windows Camera app.
  2. Check **Windows Settings -> Privacy & security -> Camera** and enable *"Let desktop apps access your camera"*.
  3. Re-run **Scan Host Built-in & USB Webcams** or test USB index `1` / `2` if using an external webcam.
- **InsightFace Model Download:** On first run, `buffalo_l` downloads into `%USERPROFILE%\.insightface\models\buffalo_l` automatically (~300 MB). Ensure internet access on first inference.
