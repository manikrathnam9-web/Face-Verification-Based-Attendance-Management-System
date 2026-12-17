# Authorized Camera Setup Guide

## 1. College Authorization & Security Policy
- Every IP/RTSP classroom camera MUST carry an administrative authorization reference (`authorization_ref`, e.g., `IT-AUTH-2026-101`).
- Plaintext credentials (`rtsp://user:pass@host`) are strictly rejected by `app/camera_manager.py:validate_camera_payload()`.
- Store camera passwords exclusively inside `.env` (or container secret environment variables), referenced by variable name via `env_secret_key`.

## 2. Supported Camera Types
| Source Type | Config Fields | Runtime Source |
| :--- | :--- | :--- |
| `USB` | `device_index` (`0..32`) | Local OpenCV `cv2.VideoCapture(index)` |
| `RTSP` | Base URL (`rtsp://host:554/stream1`), `username_ref`, `env_secret_key` | Resolved in memory at capture time; redacted in UI/logs |
| `IP` | Base URL (`http(s)://host/...`), optional `username_ref`, `env_secret_key` | Resolved in memory at capture time; redacted in UI/logs |

## 3. Recommended Sampling & CPU Sizing
Measured on this host CPU (`CPUExecutionProvider`):
- RetinaFace detection (`640x480`): `~92.61 ms`
- ArcFace embedding (`112x112` crop): `~33.56 ms` per face (~`260.41 ms` total for 5 faces -> `~3.84` sampled FPS ceiling per worker)
- **Recommended `sample_interval_sec`**: `0.4`–`1.0` seconds per active classroom camera at `640x480` resolution so Streamlit remains responsive and CPU usage stays bounded.

## 4. Verifying Camera Health
1. Configure `.env` with your camera secret variable (e.g., `CAM_101_PASS=...`).
2. Sign in as **Administrator** -> **Student Management** -> **Classrooms & Cameras**.
3. Register the camera and click **Test Camera Connection** to check connectivity, frame grab, resolution, and latency.
