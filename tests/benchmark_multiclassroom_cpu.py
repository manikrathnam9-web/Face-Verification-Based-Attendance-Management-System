import ctypes
import ctypes.wintypes
import os
import sys
import time
import numpy as np

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from app.face_engine import face_engine, DEFAULT_VERIFICATION_THRESHOLD, DEFAULT_MIN_MARGIN


def get_process_rss_mb() -> float:
    if sys.platform != "win32":
        return 0.0
    try:
        class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.wintypes.DWORD),
                ("PageFaultCount", ctypes.wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]
        pmc = PROCESS_MEMORY_COUNTERS()
        pmc.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
        hproc = ctypes.windll.kernel32.GetCurrentProcess()
        if ctypes.windll.psapi.GetProcessMemoryInfo(hproc, ctypes.byref(pmc), pmc.cb):
            return round(pmc.WorkingSetSize / (1024.0 * 1024.0), 2)
    except Exception:
        pass
    return 0.0


def run_benchmark() -> dict:
    rss_before = get_process_rss_mb()
    t0 = time.perf_counter()
    face_engine.initialize()
    init_sec = round(time.perf_counter() - t0, 3)
    rss_after = get_process_rss_mb()

    # Detection latency (RetinaFace det_10g.onnx on 640x480 frame)
    frame_640 = np.full((480, 640, 3), 128, dtype=np.uint8)
    face_engine.detect_faces(frame_640)  # warmup
    det_times = []
    for _ in range(5):
        ts = time.perf_counter()
        face_engine.detect_faces(frame_640)
        det_times.append((time.perf_counter() - ts) * 1000.0)
    det_mean_ms = round(float(np.mean(det_times)), 2)

    # Recognition latency (ArcFace w600k_r50.onnx CPU forward pass)
    rec_model = face_engine._app.models.get("recognition")
    crop = np.full((112, 112, 3), 127, dtype=np.uint8)
    rec_model.get_feat([crop])  # warmup
    rec_times = []
    for _ in range(10):
        ts = time.perf_counter()
        rec_model.get_feat([crop])
        rec_times.append((time.perf_counter() - ts) * 1000.0)
    rec_1face_ms = round(float(np.mean(rec_times)), 2)

    # Simulated classroom 5-face total CPU cost per sampled frame
    per_frame_5faces_ms = round(det_mean_ms + 5.0 * rec_1face_ms, 2)
    max_single_cam_fps = round(1000.0 / max(1.0, per_frame_5faces_ms), 2)

    # 1:N cosine matching time across classroom sizes (30, 60, 120)
    rng = np.random.default_rng(42)
    match_ms_by_n = {}
    for gallery_n in (30, 60, 120):
        vecs = rng.normal(size=(gallery_n, 512)).astype(np.float32)
        vecs /= np.linalg.norm(vecs, axis=1, keepdims=True)
        enrolled = [
            {"student_id": f"STU{i:03d}", "name": f"Student {i}", "department": "CSE-DS", "embedding": vecs[i]}
            for i in range(gallery_n)
        ]
        q = vecs[0]
        ts = time.perf_counter()
        for _ in range(5):
            face_engine.identify_1_to_n(q, enrolled)
        match_ms_by_n[gallery_n] = round(((time.perf_counter() - ts) / 5.0) * 1000.0, 2)

    # Synthetic threshold / decision reliability simulation (N=60 genuine perturbed + 60 unknown/impostor)
    vecs = rng.normal(size=(30, 512)).astype(np.float32)
    vecs /= np.linalg.norm(vecs, axis=1, keepdims=True)
    cohort = [{"student_id": f"S{i:02d}", "name": f"Student {i}", "department": "CSE", "embedding": vecs[i]} for i in range(30)]

    tp = fn = fp = tn = 0
    for i in range(30):
        for sigma in (0.35, 0.55):  # genuine queries around cos ~ 0.80 and ~ 0.68
            noise = rng.normal(size=(512,)).astype(np.float32)
            noise -= noise.dot(vecs[i]) * vecs[i]
            noise /= np.linalg.norm(noise)
            alpha = 1.0 / np.sqrt(1.0 + sigma**2)
            q_gen = (alpha * vecs[i] + sigma * alpha * noise).astype(np.float32)
            res = face_engine.identify_1_to_n(q_gen, cohort, DEFAULT_VERIFICATION_THRESHOLD, DEFAULT_MIN_MARGIN)
            if res["verified"] and res["best_student"]["student_id"] == f"S{i:02d}":
                tp += 1
            else:
                fn += 1

    unk_vecs = rng.normal(size=(60, 512)).astype(np.float32)
    unk_vecs /= np.linalg.norm(unk_vecs, axis=1, keepdims=True)
    for u in unk_vecs:
        res = face_engine.identify_1_to_n(u, cohort, DEFAULT_VERIFICATION_THRESHOLD, DEFAULT_MIN_MARGIN)
        if res["verified"]:
            fp += 1
        else:
            tn += 1

    precision = round(tp / max(1, tp + fp), 4)
    recall = round(tp / max(1, tp + fn), 4)
    far = round(fp / max(1, fp + tn), 4)
    frr = round(fn / max(1, tp + fn), 4)
    unk_rej = round(tn / max(1, tn + fp), 4)

    return {
        "init_sec": init_sec,
        "rss_before_mb": rss_before,
        "rss_after_mb": rss_after,
        "det_640x480_mean_ms": det_mean_ms,
        "rec_1face_mean_ms": rec_1face_ms,
        "est_frame_5faces_ms": per_frame_5faces_ms,
        "est_max_fps_5faces": max_single_cam_fps,
        "match_ms_by_gallery": match_ms_by_n,
        "sim_tp": tp, "sim_fn": fn, "sim_fp": fp, "sim_tn": tn,
        "sim_precision": precision, "sim_recall": recall,
        "sim_far": far, "sim_frr": frr, "sim_unknown_rejection": unk_rej,
    }


if __name__ == "__main__":
    stats = run_benchmark()
    for k, v in stats.items():
        print(f"{k}: {v}")
