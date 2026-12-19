import os
import re
import sqlite3
import time
from datetime import datetime
from urllib.parse import quote, urlsplit, urlunsplit
import cv2

import app.attendance as attendance
from app.demo_mode import demo_write_guard

CAMERA_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{2,32}$")
VALID_USB_TYPES = ("BUILTIN_WEBCAM", "USB_WEBCAM", "USB")
VALID_STREAM_TYPES = ("IP_CAMERA", "IP", "RTSP", "NETWORK_STREAM")
VALID_SOURCE_TYPES = VALID_USB_TYPES + VALID_STREAM_TYPES
ALLOWED_STREAM_SCHEMES = ("rtsp://", "rtsps://", "http://", "https://", "rtp://", "udp://", "rtmp://")
EMBEDDED_CREDS_PATTERN = re.compile(r"://[^/@\s]+:[^/@\s]*@")
SECRET_KEY_PATTERN = re.compile(r"^[A-Z0-9_]{3,64}$")

SOURCE_TYPE_LABELS = {
    "BUILTIN_WEBCAM": "Built-in Laptop Webcam",
    "USB_WEBCAM": "External USB Webcam",
    "USB": "USB / Built-in Webcam",
    "IP_CAMERA": "Network IP Camera",
    "IP": "Network IP Camera",
    "RTSP": "RTSP CCTV Camera",
    "NETWORK_STREAM": "Authorized Network Stream (FFmpeg)",
}


def is_usb_source_type(source_type: str) -> bool:
    return str(source_type or "USB").strip().upper() in VALID_USB_TYPES


def redact_camera_secrets(text: str) -> str:
    """Strip any user:password@ sequences from URLs or error strings before logging/display."""
    if not text:
        return ""
    return re.sub(r"(rtsp|http|https)://[^/@\s]+@", r"\1://***:***@", str(text), flags=re.IGNORECASE)


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _clean(val) -> str:
    return " ".join(str(val or "").strip().split())


def validate_camera_payload(
    camera_id: str,
    camera_name: str,
    source_type: str,
    device_index: int = None,
    stream_url: str = None,
    env_secret_key: str = None,
    classroom_id: str = None,
) -> tuple[bool, str]:
    cid = _clean(camera_id).upper()
    cname = _clean(camera_name)
    stype = _clean(source_type).upper()
    cls_id = _clean(classroom_id).upper()

    if not CAMERA_ID_PATTERN.match(cid):
        return False, "Invalid Camera ID format (2-32 alphanumeric, hyphen, or underscore characters)."
    if not cname or len(cname) < 2:
        return False, "Camera name must be at least 2 characters."
    if cls_id and not CAMERA_ID_PATTERN.match(cls_id):
        return False, "Invalid Classroom ID format."
    if stype not in VALID_SOURCE_TYPES:
        return False, f"Unsupported source_type '{stype}'. Use {', '.join(VALID_SOURCE_TYPES)}."

    if is_usb_source_type(stype):
        try:
            idx = int(device_index if device_index is not None else 0)
            if idx < 0 or idx > 32:
                return False, "USB device index must be between 0 and 32."
        except (TypeError, ValueError):
            return False, "USB/Webcam camera requires a valid integer device index."
    else:
        url = str(stream_url or "").strip()
        if not url or not url.lower().startswith(ALLOWED_STREAM_SCHEMES):
            return False, (
                "Network/IP/RTSP camera requires a valid authorized stream URL "
                "(rtsp://, rtsps://, http://, https://, rtp://, udp://, or rtmp://)."
            )
        if EMBEDDED_CREDS_PATTERN.search(url):
            return (
                False,
                "Security violation: Never store plaintext credentials inside stream_url. "
                "Provide username_ref and env_secret_key instead.",
            )

    sec_key = _clean(env_secret_key).upper()
    if sec_key and not SECRET_KEY_PATTERN.match(sec_key):
        return False, "env_secret_key must be an uppercase environment variable name (e.g., CAM_101_PASSWORD)."

    return True, "OK"


def resolve_camera_source(camera: dict) -> tuple[int | str | None, str | None]:
    """
    Resolve OpenCV VideoCapture source strictly in memory.
    Supports built-in/external USB indexes and IP/RTSP/FFmpeg network streams.
    For authenticated streams, injects credentials solely from os.getenv(env_secret_key).
    Returns: (source_or_None, error_message_or_None)
    """
    stype = str(camera.get("source_type") or "USB").upper()
    if is_usb_source_type(stype):
        try:
            return int(camera.get("device_index") if camera.get("device_index") is not None else 0), None
        except (TypeError, ValueError):
            return None, "Invalid USB device index."

    base_url = str(camera.get("stream_url") or "").strip()
    if not base_url:
        return None, "Missing camera stream URL."
    if EMBEDDED_CREDS_PATTERN.search(base_url):
        return None, "Rejected unsafe plaintext credential inside stored stream URL."

    env_key = str(camera.get("env_secret_key") or "").strip()
    user_ref = str(camera.get("username_ref") or "").strip()

    if not env_key:
        return base_url, None

    secret_val = os.getenv(env_key)
    if not secret_val:
        return None, f"Missing camera secret environment variable '{env_key}'."

    parsed = urlsplit(base_url)
    host_part = parsed.netloc.split("@")[-1]
    if user_ref:
        auth_prefix = f"{quote(user_ref, safe='')}:{quote(secret_val, safe='')}@"
    else:
        auth_prefix = f"{quote(secret_val, safe='')}@"
    resolved = urlunsplit((parsed.scheme, auth_prefix + host_part, parsed.path, parsed.query, parsed.fragment))
    return resolved, None


def register_camera(
    camera_id: str,
    camera_name: str,
    source_type: str = "USB",
    device_index: int = 0,
    stream_url: str = None,
    env_secret_key: str = None,
    username_ref: str = None,
    resolution_width: int = 640,
    resolution_height: int = 480,
    sample_interval_sec: float = 0.5,
    authorization_ref: str = None,
    classroom_id: str = None,
    is_active: bool = True,
    actor_role: str = "admin",
) -> dict:
    if str(actor_role or "").strip().lower() != "admin":
        return {"success": False, "message": "Access denied: Administrator privileges required."}
    demo_blocked = demo_write_guard("camera registration")
    if demo_blocked is not None:
        return demo_blocked

    ok, msg = validate_camera_payload(
        camera_id, camera_name, source_type, device_index, stream_url, env_secret_key, classroom_id=classroom_id
    )
    if not ok:
        return {"success": False, "message": msg}

    cid = _clean(camera_id).upper()
    cname = _clean(camera_name)
    stype = _clean(source_type).upper()
    cls_id = _clean(classroom_id).upper() or None
    usb_mode = is_usb_source_type(stype)
    idx_val = int(device_index) if usb_mode else None
    url_val = str(stream_url).strip() if not usb_mode else None
    sec_key = _clean(env_secret_key).upper() or None
    u_ref = _clean(username_ref) or None
    w_val = max(320, min(1920, int(resolution_width)))
    h_val = max(240, min(1080, int(resolution_height)))
    interval_val = max(0.05, min(30.0, float(sample_interval_sec)))
    auth_ref = _clean(authorization_ref) or None

    attendance.create_database()
    conn = attendance.get_connection()
    try:
        ts = _now()
        conn.execute(
            """
            INSERT INTO cameras (
                camera_id, camera_name, source_type, classroom_id, device_index, stream_url,
                env_secret_key, username_ref, resolution_width, resolution_height,
                sample_interval_sec, authorization_ref, is_active, health_status,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'UNKNOWN', ?, ?)
            """,
            (
                cid, cname, stype, cls_id, idx_val, url_val, sec_key, u_ref,
                w_val, h_val, interval_val, auth_ref, 1 if is_active else 0, ts, ts,
            ),
        )
        conn.commit()
        return {"success": True, "camera_id": cid, "classroom_id": cls_id or "", "message": f"Camera '{cname}' ({cid}) configured."}
    except sqlite3.IntegrityError:
        return {"success": False, "message": f"Camera ID '{cid}' already exists."}
    finally:
        conn.close()


def _format_camera_row(r) -> dict:
    stype = r[2]
    dev_idx = r[4]
    redacted_url = redact_camera_secrets(r[5] or "")
    source_display = f"Index {dev_idx}" if is_usb_source_type(stype) else redacted_url
    return {
        "camera_id": r[0],
        "camera_name": r[1],
        "source_type": stype,
        "source_label": SOURCE_TYPE_LABELS.get(stype, stype),
        "source_category": "USB" if is_usb_source_type(stype) else "STREAM",
        "classroom_id": r[3] or "",
        "device_index": dev_idx,
        "stream_url": redacted_url,
        "source_display": source_display,
        "env_secret_key": r[6] or "",
        "username_ref": r[7] or "",
        "resolution_width": r[8],
        "resolution_height": r[9],
        "sample_interval_sec": float(r[10]),
        "authorization_ref": r[11] or "",
        "is_active": bool(r[12]),
        "health_status": r[13],
        "last_checked_at": r[14] or "",
        "last_frame_at": r[15] or "",
        "last_error": redact_camera_secrets(r[16] or ""),
    }


def list_cameras(active_only: bool = False, classroom_id: str = None) -> list[dict]:
    """Return configured cameras with sanitized non-secret metadata only, optionally scoped to a classroom."""
    attendance.create_database()
    conn = attendance.get_connection()
    try:
        clauses, params = [], []
        if active_only:
            clauses.append("cam.is_active = 1")
        if classroom_id:
            cls_clean = _clean(classroom_id).upper()
            clauses.append(
                "(UPPER(COALESCE(cam.classroom_id, '')) = ? "
                "OR ((cam.classroom_id IS NULL OR cam.classroom_id = '') AND cam.camera_id IN (SELECT camera_id FROM classrooms WHERE UPPER(classroom_id) = ? AND camera_id IS NOT NULL)))"
            )
            params.extend([cls_clean, cls_clean])
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = conn.execute(
            f"""
            SELECT cam.camera_id, cam.camera_name, cam.source_type,
                   COALESCE(NULLIF(cam.classroom_id, ''), (SELECT c.classroom_id FROM classrooms c WHERE c.camera_id = cam.camera_id LIMIT 1), ''),
                   cam.device_index, cam.stream_url,
                   cam.env_secret_key, cam.username_ref, cam.resolution_width, cam.resolution_height,
                   cam.sample_interval_sec, cam.authorization_ref, cam.is_active, cam.health_status,
                   cam.last_checked_at, COALESCE(cam.last_frame_at, ''), cam.last_error
            FROM cameras cam
            {where_sql}
            ORDER BY cam.camera_id
            """,
            params,
        ).fetchall()
        return [_format_camera_row(r) for r in rows]
    finally:
        conn.close()


def assign_camera_to_classroom(camera_id: str, classroom_id: str, set_active: bool = None, actor_role: str = "admin") -> dict:
    """Bind a registered camera to an authorized classroom (supports 1:many cameras per classroom)."""
    if str(actor_role or "").strip().lower() != "admin":
        return {"success": False, "message": "Access denied: Administrator privileges required."}
    demo_blocked = demo_write_guard("camera classroom assignment")
    if demo_blocked is not None:
        return demo_blocked
    cid = _clean(camera_id).upper()
    cls_id = _clean(classroom_id).upper() or None
    if not cid:
        return {"success": False, "message": "Camera ID is required."}

    attendance.create_database()
    conn = attendance.get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT camera_id, is_active FROM cameras WHERE camera_id = ?", (cid,))
        cam_row = cur.fetchone()
        if cam_row is None:
            return {"success": False, "message": f"Camera '{cid}' not found."}
        if cls_id is not None:
            cur.execute("SELECT classroom_id FROM classrooms WHERE classroom_id = ?", (cls_id,))
            if cur.fetchone() is None:
                return {"success": False, "message": f"Classroom '{cls_id}' not found."}
        active_val = (1 if set_active else 0) if set_active is not None else cam_row[1]
        cur.execute(
            "UPDATE cameras SET classroom_id = ?, is_active = ?, updated_at = ? WHERE camera_id = ?",
            (cls_id, active_val, _now(), cid),
        )
        # Clear any stale primary-camera pointer on other classrooms if reassigned away
        cur.execute(
            "UPDATE classrooms SET camera_id = NULL, updated_at = ? WHERE camera_id = ? AND (? IS NULL OR UPPER(classroom_id) != ?)",
            (_now(), cid, cls_id, cls_id or ""),
        )
        conn.commit()
        return {"success": True, "message": f"Camera '{cid}' assigned to classroom '{cls_id or 'UNASSIGNED'}'."}
    finally:
        conn.close()


def set_camera_active(camera_id: str, is_active: bool, actor_role: str = "admin") -> dict:
    if str(actor_role or "").strip().lower() != "admin":
        return {"success": False, "message": "Access denied: Administrator privileges required."}
    demo_blocked = demo_write_guard("camera status change")
    if demo_blocked is not None:
        return demo_blocked
    cid = _clean(camera_id).upper()
    attendance.create_database()
    conn = attendance.get_connection()
    try:
        cur = conn.execute(
            "UPDATE cameras SET is_active = ?, updated_at = ? WHERE camera_id = ?",
            (1 if is_active else 0, _now(), cid),
        )
        conn.commit()
        if cur.rowcount == 0:
            return {"success": False, "message": f"Camera '{cid}' not found."}
        return {"success": True, "message": f"Camera '{cid}' {'activated' if is_active else 'deactivated'}."}
    finally:
        conn.close()


def is_camera_authorized_for_classroom(camera_id: str, classroom_id: str) -> tuple[bool, str]:
    """
    Validate that camera exists, is active, and belongs strictly to the requested classroom.
    Prevents arbitrary or cross-classroom cameras from marking attendance in unrelated rooms.
    """
    cid = _clean(camera_id).upper()
    cls_id = _clean(classroom_id).upper()
    if not cid or not cls_id:
        return False, "Both Camera ID and Classroom ID are required."
    cam = get_camera(cid)
    if cam is None:
        return False, f"Camera '{cid}' is not registered."
    if not cam.get("is_active"):
        return False, f"Camera '{cid}' is currently inactive."
    assigned_room = str(cam.get("classroom_id") or "").strip().upper()
    if not assigned_room:
        # Fall back to legacy classrooms.camera_id binding check
        classroom_cams = list_cameras(active_only=True, classroom_id=cls_id)
        if any(c["camera_id"] == cid for c in classroom_cams):
            return True, "OK"
        return False, f"Camera '{cid}' is not assigned to classroom '{cls_id}'."
    if assigned_room != cls_id:
        return False, (
            f"Unauthorized camera mapping: Camera '{cid}' belongs to classroom '{assigned_room}', "
            f"not '{cls_id}'."
        )
    return True, "OK"


def get_camera(camera_id: str) -> dict | None:
    cid = _clean(camera_id).upper()
    if not cid:
        return None
    for cam in list_cameras(active_only=False):
        if cam["camera_id"] == cid:
            return cam
    return None


def _update_camera_health(
    camera_id: str,
    health_status: str,
    last_error: str = None,
    last_frame_at: str = None,
) -> None:
    if not camera_id:
        return
    conn = attendance.get_connection()
    try:
        ts = _now()
        if last_frame_at:
            conn.execute(
                "UPDATE cameras SET health_status=?, last_checked_at=?, last_frame_at=?, last_error=?, updated_at=? WHERE camera_id=?",
                (health_status, ts, last_frame_at, redact_camera_secrets(last_error or ""), ts, camera_id),
            )
        else:
            conn.execute(
                "UPDATE cameras SET health_status=?, last_checked_at=?, last_error=?, updated_at=? WHERE camera_id=?",
                (health_status, ts, redact_camera_secrets(last_error or ""), ts, camera_id),
            )
        conn.commit()
    except sqlite3.Error:
        pass
    finally:
        conn.close()


def _usb_backend_candidates() -> list[tuple[str, int | None]]:
    """Return ordered OpenCV VideoCapture backend candidates (prefer DirectShow on Windows)."""
    if os.name == "nt":
        candidates = []
        if hasattr(cv2, "CAP_DSHOW"):
            candidates.append(("CAP_DSHOW", cv2.CAP_DSHOW))
        if hasattr(cv2, "CAP_MSMF"):
            candidates.append(("CAP_MSMF", cv2.CAP_MSMF))
        candidates.append(("CAP_ANY", None))
        return candidates
    return [("CAP_ANY", None)]


def _stream_backend_candidates() -> list[tuple[str, int | None]]:
    """Return ordered OpenCV backends for IP/RTSP/FFmpeg network video streams."""
    candidates = []
    if hasattr(cv2, "CAP_FFMPEG"):
        candidates.append(("CAP_FFMPEG", cv2.CAP_FFMPEG))
    candidates.append(("CAP_ANY", None))
    return candidates


def _configure_capture(cap, width: int = None, height: int = None) -> None:
    """Apply requested resolution and low-latency stream buffering cleanly when supported."""
    try:
        if hasattr(cv2, "CAP_PROP_BUFFERSIZE"):
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    except Exception:
        pass
    if width and height:
        try:
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, int(width))
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, int(height))
        except Exception:
            pass


def _open_capture(source, width: int = None, height: int = None):
    """Open VideoCapture safely across USB or IP/RTSP/FFmpeg backends, validating opened state before returning."""
    if isinstance(source, int):
        last_exc = None
        for bname, bcode in _usb_backend_candidates():
            cap = None
            try:
                cap = cv2.VideoCapture(source, bcode) if bcode is not None else cv2.VideoCapture(source)
                if cap is not None and cap.isOpened():
                    _configure_capture(cap, width, height)
                    return cap, bname, None
                if cap is not None:
                    cap.release()
            except Exception as exc:
                last_exc = str(exc)
                if cap is not None:
                    try:
                        cap.release()
                    except Exception:
                        pass
        return None, None, last_exc or f"Could not open USB camera at index {source} (permission denied, device busy, or unavailable)."

    last_exc = None
    for bname, bcode in _stream_backend_candidates():
        cap = None
        try:
            cap = cv2.VideoCapture(source, bcode) if bcode is not None else cv2.VideoCapture(source)
            if cap is not None and cap.isOpened():
                _configure_capture(cap, width, height)
                return cap, bname, None
            if cap is not None:
                cap.release()
        except Exception as exc:
            last_exc = str(exc)
            if cap is not None:
                try:
                    cap.release()
                except Exception:
                    pass
    return None, None, redact_camera_secrets(last_exc or "Could not open IP/RTSP/network camera stream.")


def detect_available_cameras(max_index: int = 3, require_all: bool = False) -> list[dict]:
    """
    Safely probe USB webcam indexes starting at index 0.
    Checks index 0 first; probes alternatives (1..max_index) only when index 0 is unavailable
    unless require_all=True is explicitly requested.
    """
    detected = []
    limit = max(0, int(max_index))
    for idx in range(limit + 1):
        t0 = time.perf_counter()
        cap, bname, err = _open_capture(idx, width=640, height=480)
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        if cap is None:
            if idx == 0 or require_all:
                continue
            continue
        frame_ok = False
        resolution = None
        try:
            # Grab up to 2 frames so auto-exposure hardware settles without delay
            for _ in range(2):
                ret, frame = cap.read()
                if ret and frame is not None and frame.size > 0:
                    frame_ok = True
                    h, w = frame.shape[:2]
                    resolution = f"{w}x{h}"
        finally:
            cap.release()
        if frame_ok:
            detected.append({
                "device_index": idx,
                "backend": bname or "CAP_ANY",
                "resolution": resolution or "640x480",
                "latency_ms": elapsed_ms,
                "label": f"Webcam Index {idx} ({resolution or '640x480'}, {bname or 'CAP_ANY'})",
            })
            if idx == 0 and not require_all:
                break
    return detected


def validate_frame(frame) -> tuple[bool, tuple[int, int] | None]:
    """Validate captured video frame has valid non-empty BGR dimensions."""
    if frame is None or not hasattr(frame, "shape") or getattr(frame, "size", 0) == 0:
        return False, None
    if len(frame.shape) != 3 or frame.shape[2] not in (3, 4):
        return False, None
    h, w = int(frame.shape[0]), int(frame.shape[1])
    if h <= 0 or w <= 0:
        return False, None
    return True, (w, h)


def open_camera_with_backoff(camera: dict, max_retries: int = 3, base_delay_sec: float = 0.25):
    """
    Open Built-in/External USB/IP/RTSP/FFmpeg camera with exponential backoff and backend selection.
    Returns: (cv2.VideoCapture | None, error_message | None)
    """
    source, err = resolve_camera_source(camera)
    if err is not None:
        return None, err

    last_err = "Could not open camera stream."
    retries = max(1, int(max_retries))
    req_w = int(camera.get("resolution_width", 640))
    req_h = int(camera.get("resolution_height", 480))
    for attempt in range(retries):
        cap, _, open_err = _open_capture(source, width=req_w, height=req_h)
        if cap is not None:
            return cap, None
        if open_err:
            last_err = redact_camera_secrets(open_err)
        if attempt + 1 < retries:
            time.sleep(base_delay_sec * (2 ** attempt))

    return None, redact_camera_secrets(last_err)


class UniversalCameraSource:
    """
    Unified camera source abstraction so recognition and attendance modules
    consume frames identically from Built-in Webcams, USB Webcams, IP Cameras,
    RTSP CCTV streams, or OpenCV/FFmpeg authorized video streams.
    """

    def __init__(self, camera_config: dict):
        self.config = dict(camera_config or {})
        self.camera_id = str(self.config.get("camera_id") or "").strip().upper()
        self.camera_name = str(self.config.get("camera_name") or self.camera_id or "Camera")
        self.source_type = str(self.config.get("source_type") or "USB").strip().upper()
        self.classroom_id = str(self.config.get("classroom_id") or "").strip().upper()
        self._cap = None
        self.backend_name = None
        self.last_error = ""
        self.last_frame_at = ""
        self.frame_resolution = ""

    def open(self, max_retries: int = 3, base_delay_sec: float = 0.25) -> tuple[bool, str | None]:
        self.release()
        source, err = resolve_camera_source(self.config)
        if err is not None:
            self.last_error = redact_camera_secrets(err)
            return False, self.last_error

        req_w = int(self.config.get("resolution_width", 640))
        req_h = int(self.config.get("resolution_height", 480))
        retries = max(1, int(max_retries))
        last_err = "Could not open camera stream."
        for attempt in range(retries):
            cap, bname, open_err = _open_capture(source, width=req_w, height=req_h)
            if cap is not None:
                self._cap = cap
                self.backend_name = bname
                self.last_error = ""
                return True, None
            if open_err:
                last_err = redact_camera_secrets(open_err)
            if attempt + 1 < retries:
                time.sleep(base_delay_sec * (2 ** attempt))

        self.last_error = redact_camera_secrets(last_err)
        return False, self.last_error

    def is_opened(self) -> bool:
        return self._cap is not None and bool(self._cap.isOpened())

    def read_frame(self) -> tuple[bool, object]:
        if not self.is_opened():
            return False, None
        ret, frame = self._cap.read()
        ok, dims = validate_frame(frame) if ret else (False, None)
        if not ok or dims is None:
            return False, None
        self.last_frame_at = _now()
        self.frame_resolution = f"{dims[0]}x{dims[1]}"
        return True, frame

    def release(self) -> None:
        if self._cap is not None:
            try:
                self._cap.release()
            except Exception:
                pass
            self._cap = None

    def get_metadata(self) -> dict:
        src_display = (
            f"USB Index {self.config.get('device_index', 0)}"
            if is_usb_source_type(self.source_type)
            else redact_camera_secrets(str(self.config.get("stream_url") or ""))
        )
        return {
            "camera_id": self.camera_id,
            "camera_name": self.camera_name,
            "source_type": self.source_type,
            "classroom_id": self.classroom_id,
            "backend": self.backend_name or "",
            "frame_resolution": self.frame_resolution,
            "last_frame_at": self.last_frame_at,
            "source_display": src_display,
        }


def preview_camera_snapshot(camera_id: str = None, camera_config: dict = None, max_retries: int = 2) -> dict:
    """
    Safely open any USB/IP/RTSP/FFmpeg camera source, grab a validated preview frame (RGB),
    record latency/resolution/health, and release immediately.
    """
    cam = get_camera(camera_id) if camera_id else (dict(camera_config) if camera_config else None)
    if cam is None:
        return {"success": False, "health_status": "NOT_FOUND", "message": f"Camera '{camera_id}' not found."}

    src = UniversalCameraSource(cam)
    t0 = time.perf_counter()
    ok_open, err = src.open(max_retries=max_retries, base_delay_sec=0.1)
    if not ok_open:
        status = "AUTH_CONFIG_ERROR" if err and "secret" in err.lower() else "UNREACHABLE"
        if cam.get("camera_id") and get_camera(cam["camera_id"]):
            _update_camera_health(cam["camera_id"], status, err)
        return {"success": False, "camera_id": cam.get("camera_id", ""), "health_status": status, "message": err}

    try:
        frame = None
        for _ in range(2):
            ret, candidate = src.read_frame()
            if ret and candidate is not None:
                frame = candidate
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        if frame is None:
            msg = "Camera opened but failed to grab a valid video frame."
            if cam.get("camera_id") and get_camera(cam["camera_id"]):
                _update_camera_health(cam["camera_id"], "DEGRADED", msg)
            return {"success": False, "camera_id": cam.get("camera_id", ""), "health_status": "DEGRADED", "latency_ms": elapsed_ms, "message": msg}

        frame_rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        if cam.get("camera_id") and get_camera(cam["camera_id"]):
            _update_camera_health(cam["camera_id"], "HEALTHY", "", last_frame_at=src.last_frame_at)
        return {
            "success": True,
            "camera_id": cam.get("camera_id", ""),
            "camera_name": cam.get("camera_name", ""),
            "source_type": cam.get("source_type", "USB"),
            "backend": src.backend_name or "",
            "health_status": "HEALTHY",
            "latency_ms": elapsed_ms,
            "frame_resolution": src.frame_resolution,
            "last_frame_at": src.last_frame_at,
            "frame_rgb": frame_rgb,
            "message": f"Camera '{cam.get('camera_name', cam.get('camera_id'))}' healthy ({src.frame_resolution}, {elapsed_ms} ms).",
        }
    finally:
        src.release()


def test_camera_connection(camera_id: str, max_retries: int = 2) -> dict:
    """Test authorized camera connectivity, grab a validated frame, record latency, health, and last_frame_at."""
    cam = get_camera(camera_id)
    if cam is None:
        return {"success": False, "health_status": "NOT_FOUND", "message": f"Camera '{camera_id}' not found."}

    t0 = time.perf_counter()
    cap, err = open_camera_with_backoff(cam, max_retries=max_retries, base_delay_sec=0.1)
    if cap is None:
        status = "AUTH_CONFIG_ERROR" if err and "secret" in err.lower() else "UNREACHABLE"
        _update_camera_health(cam["camera_id"], status, err)
        return {"success": False, "camera_id": cam["camera_id"], "health_status": status, "message": err}

    try:
        ret, frame = cap.read()
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        valid_ok, dims = validate_frame(frame) if ret else (False, None)
        if not valid_ok or dims is None:
            msg = "Camera opened but failed to grab a valid video frame."
            _update_camera_health(cam["camera_id"], "DEGRADED", msg)
            return {"success": False, "camera_id": cam["camera_id"], "health_status": "DEGRADED", "latency_ms": elapsed_ms, "message": msg}

        w, h = dims
        frame_ts = _now()
        _update_camera_health(cam["camera_id"], "HEALTHY", "", last_frame_at=frame_ts)
        return {
            "success": True,
            "camera_id": cam["camera_id"],
            "source_type": cam["source_type"],
            "classroom_id": cam.get("classroom_id", ""),
            "health_status": "HEALTHY",
            "latency_ms": elapsed_ms,
            "frame_resolution": f"{w}x{h}",
            "last_frame_at": frame_ts,
            "message": f"Camera '{cam['camera_name']}' healthy ({w}x{h}, {elapsed_ms} ms).",
        }
    finally:
        cap.release()
