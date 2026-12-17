import threading
import time
import cv2
import numpy as np

from app.face_engine import DEFAULT_VERIFICATION_THRESHOLD, DEFAULT_MIN_MARGIN
from app.camera_manager import (
    UniversalCameraSource,
    _update_camera_health,
    get_camera,
    is_camera_authorized_for_classroom,
    is_usb_source_type,
    list_cameras,
    redact_camera_secrets,
)
from app.attendance_runner import LiveAttendanceTracker


class CameraAuthorizationError(RuntimeError, PermissionError):
    """Raised when an unauthorized or cross-classroom camera is attached to a session."""


class ClassroomCameraWorker:
    """
    Thread-safe background camera capture & recognition worker.
    - Consumes any Built-in USB, External USB, IP, RTSP, or FFmpeg network stream via UniversalCameraSource.
    - Enforces configurable frame sampling interval and auto-reconnection with exponential backoff.
    - Updates DB health/last_frame_at and publishes live RGB frames and face evaluations cleanly.
    """

    def __init__(
        self,
        camera_config: dict,
        session_info: dict = None,
        threshold: float = DEFAULT_VERIFICATION_THRESHOLD,
        min_margin: float = DEFAULT_MIN_MARGIN,
        consecutive_required: int = 3,
        sample_interval_sec: float = None,
        auto_record: bool = True,
        quality_filter: bool = True,
    ):
        self.camera_config = dict(camera_config or {})
        self.session_info = dict(session_info or {}) if session_info else {}
        self.threshold = float(threshold)
        self.min_margin = float(min_margin)
        self.consecutive_required = max(1, int(consecutive_required))
        self.sample_interval_sec = float(
            sample_interval_sec if sample_interval_sec is not None else self.camera_config.get("sample_interval_sec", 0.4)
        )
        self.auto_record = bool(auto_record)
        self.quality_filter = bool(quality_filter)

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread = None

        self._status = "IDLE"
        self._last_error = ""
        self._latest_rgb = None
        self._latest_evals = []
        self._recent_recorded = []
        self._frames_captured = 0
        self._frames_processed = 0
        self._reconnect_count = 0
        self._started_at = None
        self._last_frame_at = ""
        self._frame_resolution = ""
        self._backend_name = ""
        self._tracker = LiveAttendanceTracker(
            consecutive_required=self.consecutive_required,
            session_id=self.session_info.get("session_id"),
            classroom_id=self.session_info.get("classroom_id"),
            subject_id=self.session_info.get("subject_id"),
            faculty_id=self.session_info.get("faculty_id"),
            camera_id=self.camera_config.get("camera_id"),
            branch=self.session_info.get("branch"),
            current_year=self.session_info.get("current_year"),
            semester=self.session_info.get("semester"),
            section=self.session_info.get("section"),
            session_start_time=self.session_info.get("start_time"),
        )

    def start(self) -> bool:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return True
            self._stop_event.clear()
            self._status = "STARTING"
            self._last_error = ""
            self._started_at = time.time()
            self._thread = threading.Thread(
                target=self._run_loop,
                name=f"CamWorker_{self.camera_config.get('camera_id', 'USB')}",
                daemon=True,
            )
            self._thread.start()
            return True

    def stop(self, timeout: float = 5.0) -> None:
        self._stop_event.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
        with self._lock:
            self._status = "STOPPED"

    @property
    def connection_state(self) -> str:
        """Standardized camera connection state: CONNECTED, DISCONNECTED, INITIALIZING, ERROR."""
        st_upper = str(self._status or "").upper()
        if st_upper == "RUNNING":
            return "CONNECTED"
        if st_upper in ("STARTING", "CONNECTING", "RECONNECTING"):
            return "INITIALIZING"
        if st_upper == "ERROR":
            return "ERROR"
        return "DISCONNECTED"

    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive() and not self._stop_event.is_set()

    def _run_loop(self) -> None:
        cam_source = UniversalCameraSource(self.camera_config)
        last_infer_ts = 0.0
        last_health_sync_ts = 0.0
        consecutive_drops = 0
        registered_cam_id = str(self.camera_config.get("camera_id") or "").strip().upper()
        is_registered_cam = bool(registered_cam_id and get_camera(registered_cam_id))

        try:
            while not self._stop_event.is_set():
                if not cam_source.is_opened():
                    with self._lock:
                        self._status = "CONNECTING"
                    ok_open, err = cam_source.open(max_retries=3, base_delay_sec=0.3)
                    if not ok_open:
                        safe_err = redact_camera_secrets(err or "Camera unavailable")
                        with self._lock:
                            self._status = "ERROR"
                            self._last_error = safe_err
                        if is_registered_cam:
                            _update_camera_health(registered_cam_id, "UNREACHABLE", safe_err)
                        backoff_wait = min(5.0, 0.75 * (2 ** min(self._reconnect_count, 3)))
                        if self._stop_event.wait(backoff_wait):
                            break
                        self._reconnect_count += 1
                        continue
                    with self._lock:
                        self._status = "RUNNING"
                        self._last_error = ""
                        self._backend_name = cam_source.backend_name or ""
                    consecutive_drops = 0

                ret, frame = cam_source.read_frame()
                if not ret or frame is None:
                    consecutive_drops += 1
                    if consecutive_drops >= 3:
                        cam_source.release()
                        with self._lock:
                            self._status = "RECONNECTING"
                            self._last_error = "Camera stream interrupted; attempting exponential backoff reconnect."
                        if is_registered_cam:
                            _update_camera_health(registered_cam_id, "DEGRADED", "Stream interrupted; reconnecting")
                        self._reconnect_count += 1
                        backoff_wait = min(5.0, 0.4 * (2 ** min(self._reconnect_count - 1, 3)))
                        if self._stop_event.wait(backoff_wait):
                            break
                    else:
                        time.sleep(0.05)
                    continue

                consecutive_drops = 0
                now_ts = time.time()
                self._frames_captured += 1

                if is_registered_cam and (now_ts - last_health_sync_ts) >= 5.0:
                    last_health_sync_ts = now_ts
                    _update_camera_health(registered_cam_id, "HEALTHY", "", last_frame_at=cam_source.last_frame_at)

                if (now_ts - last_infer_ts) < self.sample_interval_sec:
                    time.sleep(0.02)
                    continue

                last_infer_ts = now_ts
                annotated_bgr, evals, newly_rec = self._tracker.process_frame(
                    frame=frame,
                    threshold=self.threshold,
                    min_margin=self.min_margin,
                    auto_record=self.auto_record,
                    quality_filter=self.quality_filter,
                )
                rgb = cv2.cvtColor(annotated_bgr, cv2.COLOR_BGR2RGB)
                with self._lock:
                    self._frames_processed += 1
                    self._latest_rgb = rgb
                    self._latest_evals = list(evals)
                    self._last_frame_at = cam_source.last_frame_at
                    self._frame_resolution = cam_source.frame_resolution
                    self._backend_name = cam_source.backend_name or ""
                    if newly_rec:
                        self._recent_recorded = (list(newly_rec) + self._recent_recorded)[:25]
        except Exception as exc:
            safe_exc = redact_camera_secrets(str(exc))
            with self._lock:
                self._status = "ERROR"
                self._last_error = safe_exc
            if is_registered_cam:
                _update_camera_health(registered_cam_id, "ERROR", safe_exc)
        finally:
            cam_source.release()
            with self._lock:
                if self._status not in ("ERROR",):
                    self._status = "STOPPED"

    def get_snapshot(self) -> dict:
        with self._lock:
            elapsed = max(0.001, time.time() - (self._started_at or time.time()))
            fps_processed = round(self._frames_processed / elapsed, 2) if self._started_at else 0.0
            return {
                "camera_id": str(self.camera_config.get("camera_id") or ""),
                "camera_name": str(self.camera_config.get("camera_name") or ""),
                "source_type": str(self.camera_config.get("source_type") or "USB"),
                "classroom_id": str(self.camera_config.get("classroom_id") or self.session_info.get("classroom_id") or ""),
                "status": self._status,
                "connection_state": self.connection_state,
                "last_error": self._last_error,
                "last_frame_at": self._last_frame_at,
                "frame_resolution": self._frame_resolution,
                "backend": self._backend_name,
                "frame_rgb": None if self._latest_rgb is None else self._latest_rgb.copy(),
                "face_evaluations": list(self._latest_evals),
                "recent_recorded": list(self._recent_recorded),
                "frames_captured": self._frames_captured,
                "frames_processed": self._frames_processed,
                "fps_processed": fps_processed,
                "avg_inference_ms": self._tracker.avg_inference_ms,
                "reconnect_count": self._reconnect_count,
                "enrolled_count": len(self._tracker.enrolled_students),
            }


class WorkerRegistry:
    """
    Manages active background camera workers across classrooms.
    - Supports multiple distinct authorized cameras per classroom (keyed by (classroom_key, camera_id)).
    - Enforces classroom-camera authorization so unrelated cameras cannot mark classroom attendance.
    - Prevents duplicate workers on the same camera_id, USB index, or network stream URL.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._workers: dict[str, dict] = {}

    @staticmethod
    def _compose_worker_key(classroom_key: str, cam_id: str) -> str:
        return f"{classroom_key}::{cam_id}"

    def start_worker(
        self,
        key: str,
        camera_id: str = None,
        device_index: int = 0,
        session_info: dict = None,
        threshold: float = DEFAULT_VERIFICATION_THRESHOLD,
        min_margin: float = DEFAULT_MIN_MARGIN,
        consecutive_required: int = 3,
        auto_record: bool = True,
        allow_multiple_per_classroom: bool = True,
    ) -> ClassroomCameraWorker:
        ses_classroom = str((session_info or {}).get("classroom_id") or "").strip().upper()
        req_cam_id = str(camera_id or "").strip().upper() or None

        cam_cfg = get_camera(req_cam_id) if req_cam_id else None
        if ses_classroom:
            if req_cam_id:
                ok_auth, auth_msg = is_camera_authorized_for_classroom(req_cam_id, ses_classroom)
                if not ok_auth:
                    raise CameraAuthorizationError(auth_msg)
            else:
                # Check if USB index is bound exclusively to another classroom
                all_active = list_cameras(active_only=True)
                for c in all_active:
                    if (
                        c["source_category"] == "USB"
                        and c["device_index"] == int(device_index)
                        and c["classroom_id"]
                        and c["classroom_id"].upper() != ses_classroom
                    ):
                        raise CameraAuthorizationError(
                            f"USB index {device_index} is registered exclusively to classroom '{c['classroom_id']}', not '{ses_classroom}'."
                        )

        if cam_cfg is None:
            if req_cam_id and ses_classroom:
                raise CameraAuthorizationError(f"Camera '{req_cam_id}' is not registered in the authorized camera registry.")
            cam_cfg = {
                "camera_id": req_cam_id or f"USB_{device_index}",
                "camera_name": f"Local Webcam {device_index}",
                "source_type": "USB",
                "classroom_id": ses_classroom or key,
                "device_index": int(device_index),
                "resolution_width": 640,
                "resolution_height": 480,
                "sample_interval_sec": 0.4,
            }

        target_cam_id = str(cam_cfg.get("camera_id") or f"USB_{device_index}").strip().upper()
        target_src = str(cam_cfg.get("source_type") or "USB").upper()
        target_usb = is_usb_source_type(target_src)
        target_dev = cam_cfg.get("device_index") if target_usb else None
        target_url = str(cam_cfg.get("stream_url") or "").strip() if not target_usb else ""
        w_key = self._compose_worker_key(key, target_cam_id)

        old_workers = []
        with self._lock:
            for existing_w_key, entry in list(self._workers.items()):
                other_w = entry["worker"]
                if not other_w.is_running():
                    continue
                other_cls_key = entry["classroom_key"]
                other_cfg = other_w.camera_config or {}
                other_cid = str(other_cfg.get("camera_id") or "").strip().upper()
                other_src = str(other_cfg.get("source_type") or "USB").upper()
                other_usb = is_usb_source_type(other_src)
                other_dev = other_cfg.get("device_index") if other_usb else None
                other_url = str(other_cfg.get("stream_url") or "").strip() if not other_usb else ""

                if existing_w_key == w_key:
                    raise RuntimeError(f"Camera '{target_cam_id}' already has an active worker in classroom '{key}'.")

                same_id = bool(target_cam_id and target_cam_id == other_cid and not target_cam_id.startswith("USB_"))
                same_usb = bool(target_usb and other_usb and target_dev is not None and target_dev == other_dev)
                same_url = bool(target_url and target_url == other_url)
                if same_id or same_usb or same_url:
                    raise RuntimeError(
                        f"Camera device '{target_cam_id}' is already in active use by classroom '{other_cls_key}'. Stop that stream first."
                    )

            if not allow_multiple_per_classroom:
                for ek in [k for k, v in self._workers.items() if v["classroom_key"] == key]:
                    old_workers.append(self._workers.pop(ek)["worker"])

        for ow in old_workers:
            ow.stop()

        worker = ClassroomCameraWorker(
            camera_config=cam_cfg,
            session_info=session_info,
            threshold=threshold,
            min_margin=min_margin,
            consecutive_required=consecutive_required,
            auto_record=auto_record,
        )
        worker.start()
        with self._lock:
            self._workers[w_key] = {
                "classroom_key": key,
                "camera_id": target_cam_id,
                "worker": worker,
            }
        return worker

    def list_workers(self, classroom_key: str = None, active_only: bool = False) -> list[dict]:
        with self._lock:
            entries = [
                (wk, dict(info))
                for wk, info in self._workers.items()
                if classroom_key is None or info["classroom_key"] == classroom_key
            ]
        results = []
        for wk, info in entries:
            w = info["worker"]
            running = w.is_running()
            if active_only and not running:
                continue
            results.append({
                "worker_key": wk,
                "classroom_key": info["classroom_key"],
                "camera_id": info["camera_id"],
                "is_running": running,
                "worker": w,
                "snapshot": w.get_snapshot(),
            })
        return results

    def get_worker(self, key: str, camera_id: str = None) -> ClassroomCameraWorker | None:
        cam_u = str(camera_id or "").strip().upper() or None
        with self._lock:
            if cam_u:
                entry = self._workers.get(self._compose_worker_key(key, cam_u))
                return entry["worker"] if entry else None
            matches = [info["worker"] for info in self._workers.values() if info["classroom_key"] == key]
            if not matches:
                return None
            for w in matches:
                if w.is_running():
                    return w
            return matches[-1]

    def switch_worker_camera(
        self,
        key: str,
        camera_id: str = None,
        device_index: int = 0,
        session_info: dict = None,
        threshold: float = DEFAULT_VERIFICATION_THRESHOLD,
        min_margin: float = DEFAULT_MIN_MARGIN,
        consecutive_required: int = 3,
        auto_record: bool = True,
    ) -> ClassroomCameraWorker:
        """Safely switch a classroom's active stream after verifying authorization on the target camera."""
        ses_classroom = str((session_info or {}).get("classroom_id") or "").strip().upper()
        req_cam_id = str(camera_id or "").strip().upper() or None
        if ses_classroom and req_cam_id:
            ok_auth, auth_msg = is_camera_authorized_for_classroom(req_cam_id, ses_classroom)
            if not ok_auth:
                raise CameraAuthorizationError(auth_msg)
        self.stop_worker(key)
        return self.start_worker(
            key=key,
            camera_id=req_cam_id,
            device_index=device_index,
            session_info=session_info,
            threshold=threshold,
            min_margin=min_margin,
            consecutive_required=consecutive_required,
            auto_record=auto_record,
        )

    def stop_worker(self, key: str, camera_id: str = None) -> None:
        cam_u = str(camera_id or "").strip().upper() or None
        to_stop = []
        with self._lock:
            if cam_u:
                entry = self._workers.pop(self._compose_worker_key(key, cam_u), None)
                if entry:
                    to_stop.append(entry["worker"])
            else:
                for wk in [k for k, v in self._workers.items() if v["classroom_key"] == key]:
                    to_stop.append(self._workers.pop(wk)["worker"])
        for w in to_stop:
            w.stop()

    def stop_all(self) -> None:
        with self._lock:
            workers = [entry["worker"] for entry in self._workers.values()]
            self._workers.clear()
        for w in workers:
            w.stop()


worker_registry = WorkerRegistry()
