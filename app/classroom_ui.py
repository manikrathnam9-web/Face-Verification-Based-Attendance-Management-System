import html
import os
import time
from datetime import datetime
import pandas as pd
import streamlit as st

import app.academic_manager as academic
import app.camera_manager as camera_mgr
import app.session_manager as session_mgr
from app.camera_worker import worker_registry
from app.auth import list_users
import database.attendance_queries as queries


def render_platform_banner(title: str, subtitle: str, badge_text: str = "KPRIT • SMART CLASSROOM ATTENDANCE"):
    """Render an enterprise KPRIT deep-navy & cyan header banner consistent with the platform identity."""
    st.markdown(f"""
    <div style="background: linear-gradient(135deg, #0B1220 0%, #14213D 65%, #0c4a6e 100%);
                border: 1px solid rgba(6, 182, 212, 0.35); border-radius: 14px;
                padding: 1.25rem 1.5rem; margin-bottom: 1.2rem; color: #FFFFFF;
                box-shadow: 0 10px 26px rgba(11, 18, 32, 0.18);
                animation: fadeSlideUp 0.4s ease-out both;">
        <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px;">
            <div>
                <div style="font-size: 0.72rem; font-weight: 700; letter-spacing: 0.09em; color: #06B6D4; text-transform: uppercase;">
                    {html.escape(badge_text)}
                </div>
                <h2 style="margin: 2px 0 4px 0; font-weight: 800; color: #FFFFFF; font-size: 1.45rem;">{html.escape(title)}</h2>
                <p style="margin: 0; color: #cbd5e1; font-size: 0.86rem;">{html.escape(subtitle)}</p>
            </div>
            <div style="display: flex; gap: 8px; flex-wrap: wrap;">
                <span style="background: rgba(6, 182, 212, 0.18); border: 1px solid rgba(6, 182, 212, 0.5);
                             color: #67e8f9; font-size: 0.74rem; font-weight: 700; padding: 5px 11px; border-radius: 999px;">
                    AI Multi-Face ArcFace 512-D
                </span>
            </div>
        </div>
    </div>
    """, unsafe_allow_html=True)


def _kpi_count_span(val: int) -> str:
    """Return an animated integer counter span with accessible fallback text."""
    n = max(0, int(val or 0))
    return (
        f'<span style="position:relative;display:inline-block;">'
        f'<span class="kpi-num-anim" style="--target: {n};" aria-hidden="true"></span>'
        f'<span class="kpi-sr-fallback">{n}</span>'
        f'</span>'
    )


def render_admin_infrastructure_kpis():
    """Display real DB-backed infrastructure KPIs (Faculty, Classrooms, Cameras, Active Sessions)."""
    fac_list = academic.list_faculty()
    cls_list = academic.list_classrooms(active_only=True)
    cam_list = camera_mgr.list_cameras(active_only=True)
    healthy_cams = sum(1 for c in cam_list if c["health_status"] == "HEALTHY")
    active_sessions = session_mgr.list_sessions(status="ACTIVE")
    sub_list = academic.list_subjects(active_only=True)

    st.markdown(f"""
    <div class="kpi-container">
        <div class="kpi-card">
            <div class="kpi-title">👨‍🏫 Faculty Registered</div>
            <div class="kpi-value">{_kpi_count_span(len(fac_list))}</div>
            <div class="kpi-sub">Active academic profiles</div>
        </div>
        <div class="kpi-card">
            <div class="kpi-title" style="color: #2563EB;">🏫 Active Classrooms</div>
            <div class="kpi-value" style="color: #2563EB;">{_kpi_count_span(len(cls_list))}</div>
            <div class="kpi-sub">Authorized rooms configured</div>
        </div>
        <div class="kpi-card">
            <div class="kpi-title" style="color: #0d9488;">📘 Configured Subjects</div>
            <div class="kpi-value" style="color: #0d9488;">{_kpi_count_span(len(sub_list))}</div>
            <div class="kpi-sub">Curriculum subjects</div>
        </div>
        <div class="kpi-card">
            <div class="kpi-title" style="color: #059669;">📷 Healthy Cameras</div>
            <div class="kpi-value" style="color: #059669;">{_kpi_count_span(healthy_cams)} <span style="font-size:1.1rem; color:#64748b;">/ {_kpi_count_span(len(cam_list))}</span></div>
            <div class="kpi-sub">Verified streams online</div>
        </div>
        <div class="kpi-card">
            <div class="kpi-title" style="color: #7c3aed;">📡 Active Sessions</div>
            <div class="kpi-value" style="color: #7c3aed;">{_kpi_count_span(len(active_sessions))}</div>
            <div class="kpi-sub">Live classroom runs</div>
        </div>
    </div>
    """, unsafe_allow_html=True)


def render_faculty_dashboard_panel(username: str):
    """Display Faculty Command Center: Today's Timetable, Assigned Classes & Active/Recent Sessions."""
    fac = academic.get_faculty_by_username(username)
    st.markdown("<h4 style='color:#0f172a; font-weight:700; margin-top:0.5rem;'>👨‍🏫 Faculty Academic Command Center</h4>", unsafe_allow_html=True)

    if fac is None:
        st.info(
            "Your user account is authenticated with the Faculty role but has not yet been linked to a Faculty Registry profile. "
            "Ask an Administrator to register your Faculty ID and link your username under Student Management -> Academic & Faculty Setup."
        )
        return

    today_slots = session_mgr.get_today_timetable(faculty_id=fac["faculty_id"])
    assignments = academic.list_faculty_assignments(faculty_id=fac["faculty_id"])
    auth_rooms = academic.get_authorized_classrooms_for_user("faculty", username)
    my_sessions = session_mgr.list_sessions(faculty_id=fac["faculty_id"])
    active_cnt = sum(1 for s in my_sessions if s["status"] == "ACTIVE")

    st.markdown(f"""
    <div class="kpi-container">
        <div class="kpi-card">
            <div class="kpi-title" style="color: #2563EB;">🏫 Assigned Classrooms</div>
            <div class="kpi-value" style="color: #2563EB;">{_kpi_count_span(len(auth_rooms))}</div>
            <div class="kpi-sub">Authorized teaching rooms</div>
        </div>
        <div class="kpi-card">
            <div class="kpi-title" style="color: #0d9488;">📘 Subject Assignments</div>
            <div class="kpi-value" style="color: #0d9488;">{_kpi_count_span(len(assignments))}</div>
            <div class="kpi-sub">Allocated course sections</div>
        </div>
        <div class="kpi-card">
            <div class="kpi-title" style="color: #059669;">📅 Today's Classes</div>
            <div class="kpi-value" style="color: #059669;">{_kpi_count_span(len(today_slots))}</div>
            <div class="kpi-sub">Scheduled timetable slots</div>
        </div>
        <div class="kpi-card">
            <div class="kpi-title" style="color: #7c3aed;">📡 Active / Total</div>
            <div class="kpi-value" style="color: #7c3aed;">{_kpi_count_span(active_cnt)} <span style="font-size:1.1rem; color:#64748b;">/ {_kpi_count_span(len(my_sessions))}</span></div>
            <div class="kpi-sub">Your attendance sessions</div>
        </div>
    </div>
    """, unsafe_allow_html=True)

    t_col1, t_col2 = st.columns(2)
    with t_col1:
        st.markdown(f"**📅 Today's Timetable ({datetime.now().strftime('%A')})**")
        if today_slots:
            df_t = pd.DataFrame(today_slots)[
                ["start_time", "end_time", "classroom_name", "subject_code", "subject_name", "branch", "section"]
            ].rename(columns={
                "start_time": "Start", "end_time": "End", "classroom_name": "Classroom",
                "subject_code": "Code", "subject_name": "Subject", "branch": "Branch", "section": "Section",
            })
            st.dataframe(df_t, width="stretch", hide_index=True)
        else:
            st.info("No scheduled classes on today's timetable for your faculty profile.")

    with t_col2:
        st.markdown("**🏫 Assigned Classrooms & Subjects**")
        if assignments:
            df_a = pd.DataFrame(assignments)[
                ["classroom_name", "subject_code", "subject_name", "branch", "semester", "section"]
            ].rename(columns={
                "classroom_name": "Classroom", "subject_code": "Subject Code", "subject_name": "Subject Name",
                "branch": "Branch", "semester": "Semester", "section": "Section",
            })
            st.dataframe(df_a, width="stretch", hide_index=True)
        else:
            st.info("No subject-classroom assignments configured yet.")

    if my_sessions:
        st.markdown("**🕒 Your Recent Classroom Attendance Sessions**")
        df_s = pd.DataFrame(my_sessions[:8])[
            ["session_id", "session_date", "start_time", "classroom_name", "subject_code", "branch", "section", "status"]
        ]
        st.dataframe(df_s, width="stretch", hide_index=True)


def render_live_classroom_session_tab(
    user_role: str,
    username: str,
    threshold: float,
    min_margin: float,
    consecutive: int,
):
    """
    Phase 10 & 14 Live Classroom Attendance Console:
    - Select authorized classroom / subject / cohort or scheduled slot.
    - Start/close attendance sessions with conflict protection.
    - Background multi-face camera worker preview + student cards + uncertain review + manual corrections.
    """
    st.markdown("<h4 style='color:#0f172a; font-weight:700;'>🏫 Multi-Face Classroom Session Automation</h4>", unsafe_allow_html=True)

    role_norm = str(user_role or "").strip().lower()
    if role_norm not in ("admin", "faculty", "kiosk"):
        st.error("⛔ Access Denied: Not authorized to operate classroom attendance sessions.")
        return

    auth_rooms = academic.list_classrooms(active_only=True) if role_norm in ("admin", "kiosk") else academic.get_authorized_classrooms_for_user("faculty", username)
    all_subjects = academic.list_subjects(active_only=True)
    all_faculty = academic.list_faculty(active_only=True)
    my_fac = academic.get_faculty_by_username(username) if role_norm == "faculty" else None

    active_sessions = session_mgr.list_sessions(
        faculty_id=my_fac["faculty_id"] if my_fac else None,
        status="ACTIVE",
    )

    # 1. Start Session or Attach to Active Session
    c_start, c_active = st.columns([1.15, 1])

    with c_start:
        with st.expander("🚀 Start New Classroom Attendance Session", expanded=len(active_sessions) == 0):
            if not auth_rooms or not all_subjects or not all_faculty:
                st.warning("Configure at least one active Classroom, Subject, and Faculty profile in Student Management before starting a classroom session.")
            elif role_norm == "kiosk":
                st.info("Kiosk operators monitor active sessions started by Faculty or Administrators.")
            else:
                # Optional Timetable Quick-Fill
                slots = session_mgr.get_today_timetable(faculty_id=my_fac["faculty_id"] if my_fac else None)
                slot_labels = ["Custom Selection"] + [
                    f"{sl['slot_id']} | {sl['start_time'][:5]} | {sl['classroom_name']} | {sl['subject_code']} ({sl['branch']}-{sl['section']})"
                    for sl in slots
                ]
                chosen_slot_lbl = st.selectbox("Quick Fill from Today's Timetable:", slot_labels, key="ses_slot_pick")
                chosen_slot = None
                if chosen_slot_lbl != "Custom Selection":
                    slot_id_sel = chosen_slot_lbl.split(" | ")[0]
                    chosen_slot = next((sl for sl in slots if sl["slot_id"] == slot_id_sel), None)

                room_opts = [f"{r['classroom_id']} - {r['classroom_name']}" for r in auth_rooms]
                subj_opts = [f"{s['subject_id']} - {s['subject_code']} ({s['subject_name']})" for s in all_subjects]
                fac_opts = [f"{my_fac['faculty_id']} - {my_fac['full_name']}"] if my_fac else [f"{f['faculty_id']} - {f['full_name']}" for f in all_faculty]

                with st.form("start_classroom_session_form"):
                    sel_room = st.selectbox("Authorized Classroom:", room_opts)
                    sel_subj = st.selectbox("Subject:", subj_opts)
                    sel_fac = st.selectbox("Faculty:", fac_opts)
                    f1, f2, f3, f4 = st.columns(4)
                    with f1:
                        s_branch = st.text_input("Branch:", value=chosen_slot["branch"] if chosen_slot else "CSE-DS")
                    with f2:
                        s_year = st.text_input("Current Year:", value=chosen_slot["current_year"] if chosen_slot else "4")
                    with f3:
                        s_sem = st.text_input("Semester:", value=chosen_slot["semester"] if chosen_slot else "7")
                    with f4:
                        s_sec = st.text_input("Section:", value=chosen_slot["section"] if chosen_slot else "A")
                    btn_start_ses = st.form_submit_button("🟢 Start Attendance Session", type="primary", width="stretch")

                if btn_start_ses:
                    r_id = sel_room.split(" - ")[0]
                    su_id = sel_subj.split(" - ")[0]
                    fa_id = sel_fac.split(" - ")[0]
                    res = session_mgr.start_attendance_session(
                        classroom_id=r_id,
                        subject_id=su_id,
                        faculty_id=fa_id,
                        branch=s_branch,
                        current_year=s_year,
                        semester=s_sem,
                        section=s_sec,
                        slot_id=chosen_slot["slot_id"] if chosen_slot else None,
                        started_by=username,
                        actor_role=role_norm,
                        require_assignment_check=(role_norm == "faculty"),
                    )
                    if res["success"]:
                        st.session_state["active_classroom_session_id"] = res["session_id"]
                        st.success(res["message"])
                        st.rerun()
                    else:
                        st.error(res["message"])

    with c_active:
        st.markdown("**📡 Active Sessions**")
        if not active_sessions:
            st.info("No ACTIVE classroom sessions right now.")
        else:
            ses_labels = [
                f"{s['session_id']} | {s['classroom_name']} | {s['subject_code']} ({s['branch']} {s['section']})"
                for s in active_sessions
            ]
            default_idx = 0
            cur_sel = st.session_state.get("active_classroom_session_id")
            if cur_sel:
                for i, lbl in enumerate(ses_labels):
                    if lbl.startswith(cur_sel):
                        default_idx = i
                        break
            picked_lbl = st.selectbox("Select Active Session:", ses_labels, index=default_idx, key="picked_active_ses")
            st.session_state["active_classroom_session_id"] = picked_lbl.split(" | ")[0]

    # Refresh active session object
    active_ses_id = st.session_state.get("active_classroom_session_id")
    ses_summary = session_mgr.get_session_summary(active_ses_id) if active_ses_id else {}
    ses_info = ses_summary.get("session") if ses_summary else None
    if not ses_info:
        return

    # 2. Live Session Status Banner + Counters
    st.divider()
    try:
        st_dt = datetime.strptime(f"{ses_info['session_date']} {ses_info['start_time']}", "%Y-%m-%d %H:%M:%S")
        elapsed_min = max(0, int((datetime.now() - st_dt).total_seconds() // 60))
        dur_str = f"{elapsed_min} min"
    except ValueError:
        dur_str = "Running"

    room_key = ses_info["classroom_id"]
    # 3. Classroom-Bound Authorized Camera Controls + Multi-Camera Worker Management
    room_workers = worker_registry.list_workers(classroom_key=room_key, active_only=False)
    active_room_workers = [w for w in room_workers if w["is_running"]]
    worker = worker_registry.get_worker(room_key)
    is_worker_running = len(active_room_workers) > 0

    classroom_cams = camera_mgr.list_cameras(active_only=True, classroom_id=room_key)
    selected_cam_id = None
    if ses_info["status"] == "ACTIVE":
        st.markdown(f"**🎥 Authorized Cameras Registered for `{room_key}`**")
        if not classroom_cams:
            st.warning(
                f"No active authorized camera is registered for classroom '{room_key}'. "
                "Register a Built-in Webcam, External USB Camera, IP Camera, RTSP CCTV, or Network Stream against this classroom in Student Management -> Classrooms & Cameras."
            )
            if role_norm == "admin":
                with st.expander("⚡ Quick Bind Host Laptop Webcam (USB 0) to This Classroom", expanded=False):
                    q_cam_id = st.text_input("Camera ID:", value=f"CAM_{room_key}_0", key=f"qbind_id_{room_key}")
                    q_idx = st.number_input("USB Device Index:", min_value=0, max_value=32, value=0, key=f"qbind_idx_{room_key}")
                    if st.button("🔗 Register & Bind Webcam to Classroom", key=f"qbind_btn_{room_key}"):
                        q_res = camera_mgr.register_camera(
                            camera_id=q_cam_id,
                            camera_name=f"{ses_info['classroom_name']} Built-in Webcam",
                            source_type="BUILTIN_WEBCAM",
                            device_index=int(q_idx),
                            classroom_id=room_key,
                            authorization_ref=f"ROOM-{room_key}",
                            actor_role="admin",
                        )
                        if q_res["success"]:
                            st.success(q_res["message"])
                            st.rerun()
                        else:
                            st.error(q_res["message"])
        else:
            cam_sel_col1, cam_sel_col2, cam_sel_col3 = st.columns([2.2, 0.9, 0.9], vertical_alignment="bottom")
            with cam_sel_col1:
                cam_choices = [
                    f"{c['camera_id']} | {c['camera_name']} ({c['source_label']}) [{c['health_status']}]"
                    for c in classroom_cams
                ]
                chosen_cam_opt = st.selectbox("Select Authorized Classroom Camera:", cam_choices, key=f"live_ses_cam_pick_{room_key}")
                selected_cam_id = chosen_cam_opt.split(" | ", 1)[0]
            with cam_sel_col2:
                if st.button("🩺 Test Cam", width="stretch", key="btn_test_ses_cam"):
                    t_res = camera_mgr.test_camera_connection(selected_cam_id)
                    st.session_state["ses_cam_preview"] = None
                    st.session_state["ses_cam_test_msg"] = t_res
            with cam_sel_col3:
                if st.button("👁️ Preview", width="stretch", key="btn_preview_ses_cam"):
                    p_res = camera_mgr.preview_camera_snapshot(camera_id=selected_cam_id)
                    st.session_state["ses_cam_preview"] = p_res
                    st.session_state["ses_cam_test_msg"] = p_res

            t_msg = st.session_state.get("ses_cam_test_msg")
            if t_msg and t_msg.get("camera_id") == selected_cam_id:
                if t_msg.get("success"):
                    st.success(f"{t_msg.get('message')} | Last Frame: {t_msg.get('last_frame_at', '')}")
                else:
                    st.error(f"Connection test failed ({t_msg.get('health_status')}): {t_msg.get('message')}")
            p_data = st.session_state.get("ses_cam_preview")
            if p_data and p_data.get("success") and p_data.get("camera_id") == selected_cam_id and p_data.get("frame_rgb") is not None:
                with st.expander(f"👁️ Stream Preview — {selected_cam_id} ({p_data.get('frame_resolution')}, {p_data.get('backend')})", expanded=True):
                    st.image(p_data["frame_rgb"], caption=f"{p_data['camera_name']} | Source tested in {p_data['latency_ms']} ms", width=420)

        ctrl1, ctrl2, ctrl3, ctrl4, ctrl5 = st.columns([1.15, 1.15, 1.1, 1.0, 1.5])
        selected_worker_active = any(w["camera_id"] == (selected_cam_id or "") and w["is_running"] for w in active_room_workers)
        with ctrl1:
            if st.button("▶️ Start Camera", type="primary", disabled=(selected_cam_id is None or selected_worker_active), width="stretch", key="btn_start_cw"):
                try:
                    worker_registry.start_worker(
                        key=room_key,
                        camera_id=selected_cam_id,
                        session_info=ses_info,
                        threshold=threshold,
                        min_margin=min_margin,
                        consecutive_required=consecutive,
                        auto_record=True,
                        allow_multiple_per_classroom=True,
                    )
                    st.rerun()
                except Exception as lock_err:
                    st.error(str(lock_err))
        with ctrl2:
            if st.button("🔀 Switch Camera", disabled=(selected_cam_id is None or not is_worker_running), width="stretch", key="btn_switch_cw", help="Stop current classroom camera stream(s) and switch safely to the selected camera without losing session attendance."):
                try:
                    worker_registry.switch_worker_camera(
                        key=room_key,
                        camera_id=selected_cam_id,
                        session_info=ses_info,
                        threshold=threshold,
                        min_margin=min_margin,
                        consecutive_required=consecutive,
                        auto_record=True,
                    )
                    st.rerun()
                except Exception as sw_err:
                    st.error(str(sw_err))
        with ctrl3:
            if st.button("⏹️ Stop Camera", disabled=not is_worker_running, width="stretch", key="btn_stop_cw"):
                worker_registry.stop_worker(room_key, camera_id=selected_cam_id if selected_worker_active else None)
                st.rerun()
        with ctrl4:
            if st.button("🔄 Refresh", width="stretch", key="btn_ref_cw"):
                st.rerun()
        with ctrl5:
            if role_norm in ("admin", "faculty") and st.button("🔒 Close Session & Finalize Absentees", width="stretch", key="btn_close_ses"):
                worker_registry.stop_worker(room_key)
                close_res = session_mgr.close_attendance_session(ses_info["session_id"], closed_by=username, actor_role=role_norm)
                if close_res["success"]:
                    st.success(close_res["message"])
                    st.rerun()
                else:
                    st.error(close_res["message"])

        with st.expander("🌐 Remote Browser Camera Attendance (Cloud / WebRTC Snapshot)", expanded=False):
            st.caption(
                "Use your browser webcam directly over HTTPS (works on both local & cloud-hosted deployments where server-side USB OpenCV cannot access a remote user's camera)."
            )
            browser_snap = st.camera_input(
                "Capture Classroom / Student Frame:",
                key=f"browser_ses_cam_{ses_info['session_id']}",
            )
            if browser_snap is not None:
                import cv2 as _cv2
                import numpy as _np
                from PIL import Image as _Image
                from app.attendance_runner import LiveAttendanceTracker as _LiveTracker

                _img_bgr = _cv2.cvtColor(_np.array(_Image.open(browser_snap)), _cv2.COLOR_RGB2BGR)
                _b_tracker = _LiveTracker(
                    consecutive_required=1,
                    session_id=ses_info["session_id"],
                    classroom_id=ses_info["classroom_id"],
                    subject_id=ses_info["subject_id"],
                    faculty_id=ses_info["faculty_id"],
                    camera_id="BROWSER_WEBCAM",
                    branch=ses_info["branch"],
                    current_year=ses_info["current_year"],
                    semester=ses_info["semester"],
                    section=ses_info["section"],
                    session_start_time=ses_info["start_time"],
                )
                _ann_bgr, _b_evals, _b_rec = _b_tracker.process_frame(
                    frame=_img_bgr,
                    threshold=threshold,
                    min_margin=min_margin,
                    auto_record=True,
                    quality_filter=True,
                )
                st.image(_cv2.cvtColor(_ann_bgr, _cv2.COLOR_BGR2RGB), caption=f"Analyzed {len(_b_evals)} face(s)", width=460)
                if _b_rec:
                    st.success(f"✅ Recorded session attendance for {len(_b_rec)} student(s): {', '.join(r['name'] for r in _b_rec)}")
                elif _b_evals:
                    for _fe in _b_evals:
                        _rc = _fe.get("result_code", _fe.get("status", ""))
                        if _rc == "DUPLICATE":
                            st.info(f"ℹ️ {_fe['name']} ({_fe.get('roll_number', '')}) is already marked in this session.")
                        elif _rc in ("PENDING_REVIEW", "UNCERTAIN"):
                            st.warning(f"⚠️ Uncertain match routed to Faculty Review Queue (score {_fe['score']:.4f}).")
                        elif _rc == "ERROR":
                            st.error(f"❌ {_fe.get('quality_message', 'Face quality or eligibility check failed.')}")
                        else:
                            st.warning(f"❓ Unrecognized face (score {_fe['score']:.4f} < {threshold}).")
                else:
                    st.warning("No face detected in the captured browser frame. Ensure adequate lighting and face alignment.")

    def _render_live_hud_and_feed():
        """Render live banner, KPI counters, single/multi-camera feeds, and student cards from active workers."""
        cur_workers = worker_registry.list_workers(classroom_key=room_key, active_only=False)
        active_snaps = [w["worker"].get_snapshot() for w in cur_workers if w["is_running"]]
        if not active_snaps and cur_workers:
            active_snaps = [cur_workers[-1]["worker"].get_snapshot()]
        cur_snap = active_snaps[0] if active_snaps else None
        cur_running = any(w["is_running"] for w in cur_workers)
        cur_sum = session_mgr.get_session_summary(ses_info["session_id"]) or ses_summary
        cur_ses = cur_sum.get("session") or ses_info

        cam_info = camera_mgr.get_camera(selected_cam_id or cur_ses.get("camera_id") or "")
        cam_health = cur_snap.get("connection_state") if cur_snap else ("DISCONNECTED" if cur_ses["status"] != "ACTIVE" else (cam_info["health_status"] if cam_info else "DISCONNECTED"))
        active_cam_names = ", ".join(s["camera_id"] for s in active_snaps if s.get("camera_id")) or "None"
        is_cam_live = str(cam_health).upper() in ("CONNECTED", "RUNNING", "HEALTHY")
        pulse_dot = '<span class="kprit-cam-pulse-live"></span>' if is_cam_live else '<span class="kprit-cam-offline"></span>'
        auto_note = " &nbsp;|&nbsp; <span style='color:#67e8f9;'>Auto-Refresh Active (1.5s)</span>" if (cur_running and cur_ses["status"] == "ACTIVE") else ""

        st.markdown(f"""
        <div style="background: linear-gradient(135deg, #0B1220 0%, #14213D 100%); color: #FFFFFF; border-radius: 12px; padding: 1rem 1.25rem; margin-bottom: 1rem; border: 1px solid rgba(37, 99, 235, 0.55); box-shadow: 0 6px 18px rgba(11,18,32,0.16);">
            <div style="display:flex; justify-content:space-between; flex-wrap:wrap; gap:10px; align-items:center;">
                <div>
                    <span style="background:#2563EB; color:#fff; padding:3px 10px; border-radius:999px; font-size:0.72rem; font-weight:700;">{html.escape(cur_ses['status'])}</span>
                    <b style="margin-left:8px; font-size:1.08rem; color:#FFFFFF;">{html.escape(cur_ses['classroom_name'])}</b> &mdash;
                    <span style="color:#67e8f9; font-weight:600;">{html.escape(cur_ses['subject_code'])}: {html.escape(cur_ses['subject_name'])}</span>
                    <div style="color:#cbd5e1; font-size:0.83rem; margin-top:5px;">
                        Faculty: <b>{html.escape(cur_ses['faculty_name'])}</b> &nbsp;|&nbsp;
                        Cohort: <b>{html.escape(cur_ses['branch'])} Yr {html.escape(cur_ses['current_year'])} Sem {html.escape(cur_ses['semester'])} Sec {html.escape(cur_ses['section'])}</b> &nbsp;|&nbsp;
                        Duration: <b>{dur_str}</b> &nbsp;|&nbsp;
                        Active Stream(s): <b>{html.escape(active_cam_names)}</b> &nbsp;|&nbsp;
                        Camera: {pulse_dot}<b>{html.escape(str(cam_health))}</b>{auto_note}
                    </div>
                </div>
            </div>
        </div>
        """, unsafe_allow_html=True)

        abs_val = max(0, cur_sum["total_eligible"] - cur_sum["attended_total"]) if cur_ses["status"] == "ACTIVE" else cur_sum["absent_count"]
        st.markdown(f"""
        <div class="kpi-container">
            <div class="kpi-card">
                <div class="kpi-title">🎓 Eligible Cohort</div>
                <div class="kpi-value">{_kpi_count_span(cur_sum['total_eligible'])}</div>
                <div class="kpi-sub">Enrolled in section</div>
            </div>
            <div class="kpi-card">
                <div class="kpi-title" style="color: #059669;">✅ Present</div>
                <div class="kpi-value" style="color: #059669;">{_kpi_count_span(cur_sum['present_count'])}</div>
                <div class="kpi-sub">Verified on-time / manual</div>
            </div>
            <div class="kpi-card">
                <div class="kpi-title" style="color: #d97706;">⏰ Late</div>
                <div class="kpi-value" style="color: #d97706;">{_kpi_count_span(cur_sum['late_count'])}</div>
                <div class="kpi-sub">After grace cutoff</div>
            </div>
            <div class="kpi-card">
                <div class="kpi-title" style="color: #dc2626;">❌ Absent / Unmarked</div>
                <div class="kpi-value" style="color: #dc2626;">{_kpi_count_span(abs_val)}</div>
                <div class="kpi-sub">{'Pending closure' if cur_ses['status'] == 'ACTIVE' else 'Finalized absent'}</div>
            </div>
            <div class="kpi-card">
                <div class="kpi-title" style="color: #7c3aed;">⚠️ Uncertain Queue</div>
                <div class="kpi-value" style="color: #7c3aed;">{_kpi_count_span(cur_sum['uncertain_pending_count'])}</div>
                <div class="kpi-sub">Awaiting faculty review</div>
            </div>
        </div>
        """, unsafe_allow_html=True)

        vid_col, cards_col = st.columns([1.5, 1])

        with vid_col:
            st.markdown(f"**📹 Classroom Camera Feed(s) ({len([s for s in active_snaps if s.get('connection_state') == 'CONNECTED'])} live)**")
            if active_snaps:
                for snap_item in active_snaps:
                    s_lbl = f"{snap_item.get('camera_id', 'CAM')} ({snap_item.get('source_type', 'USB')})"
                    if snap_item["frame_rgb"] is not None:
                        st.image(
                            snap_item["frame_rgb"],
                            caption=f"{s_lbl} | {snap_item['connection_state']} ({snap_item.get('frame_resolution', '')}) | Processed: {snap_item['frames_processed']} frames | Avg Inference: {snap_item['avg_inference_ms']} ms | Last Frame: {snap_item.get('last_frame_at', '')}",
                            width="stretch",
                        )
                    elif snap_item["last_error"]:
                        st.error(f"{s_lbl} Status ({snap_item['connection_state']}): {snap_item['last_error']}")
            else:
                st.info("Select an authorized classroom camera above and click ▶️ Start Camera to stream classroom frames.")

        with cards_col:
            st.markdown("**🪪 Live Multi-Face Recognition Cards**")
            evals = []
            for snap_item in active_snaps:
                for fe in snap_item.get("face_evaluations", []):
                    fe_copy = dict(fe)
                    fe_copy["camera_id"] = snap_item.get("camera_id", "")
                    evals.append(fe_copy)
            if not evals:
                st.caption("Awaiting multi-face detections from active camera worker(s)...")
            for fe in evals:
                is_ver = bool(fe["verified"])
                outcome_lbl = str(fe.get("result_code") or fe["status"])
                badge_bg = "#10b981" if is_ver else ("#f59e0b" if fe["is_ambiguous"] else "#ef4444")
                anim_cls = "kprit-card-verified" if is_ver else ("kprit-card-uncertain" if fe["is_ambiguous"] else "")
                sid_for_photo = fe.get("student_id")
                photo_thumb_html = ""
                if is_ver and sid_for_photo:
                    p_file = fe.get("photo_path") or os.path.join("data", "photos", f"{sid_for_photo}.jpg")
                    if p_file and os.path.isfile(p_file):
                        import base64 as _b64
                        try:
                            with open(p_file, "rb") as _pf:
                                _uri = f"data:image/jpeg;base64,{_b64.b64encode(_pf.read()).decode('utf-8')}"
                            photo_thumb_html = f'<img src="{_uri}" alt="Student" style="width:46px;height:46px;border-radius:8px;object-fit:cover;border:1px solid #cbd5e1;margin-right:10px;" />'
                        except Exception:
                            pass
                yr_sem_sec = (
                    f"Yr {fe.get('current_year') or 'N/A'} | Sem {fe.get('semester') or 'N/A'} | Sec {fe.get('section') or 'N/A'}"
                )
                acad_yr = fe.get("academic_year") or "N/A"
                att_st = fe.get("attendance_status") or fe.get("status")
                ts_val = fe.get("timestamp") or ""
                st.markdown(f"""
                <div class="{anim_cls}" style="background:#ffffff; border:1px solid #cbd5e1; border-left:4px solid {badge_bg};
                            border-radius:10px; padding:0.75rem 1rem; margin-bottom:0.6rem; display:flex; align-items:center;">
                    {photo_thumb_html}
                    <div style="flex:1;">
                        <div style="display:flex; justify-content:space-between; align-items:center; gap:6px; flex-wrap:wrap;">
                            <b style="color:#0B1220;">{html.escape(str(fe['name']))}</b>
                            <span style="background:{badge_bg}; color:#fff; font-size:0.7rem; font-weight:700; padding:2px 8px; border-radius:999px;">{html.escape(outcome_lbl)}</span>
                        </div>
                        <div style="font-size:0.79rem; color:#475569; margin-top:3px; line-height:1.45;">
                            Roll/ID: <code>{html.escape(str(fe.get('roll_number') or fe.get('student_id') or 'N/A'))}</code> &nbsp;|&nbsp;
                            Branch: {html.escape(str(fe.get('branch', 'N/A')))} &nbsp;|&nbsp;
                            AY: {html.escape(str(acad_yr))}<br>
                            {html.escape(yr_sem_sec)} &nbsp;|&nbsp;
                            Confidence: <b>{fe['score']:.4f}</b> &nbsp;|&nbsp;
                            Status: <b>{html.escape(str(att_st))}</b> {f'({html.escape(str(ts_val))})' if ts_val else ''}
                        </div>
                    </div>
                </div>
                """, unsafe_allow_html=True)

    if hasattr(st, "fragment") and is_worker_running and ses_info["status"] == "ACTIVE":
        st.fragment(run_every=1.5)(_render_live_hud_and_feed)()
    else:
        _render_live_hud_and_feed()

    # 4. Faculty Uncertain Review Queue & Mandatory-Reason Manual Corrections
    if role_norm in ("admin", "faculty"):
        rev_col, cor_col = st.columns(2)
        with rev_col:
            st.markdown("**⚠️ Uncertain Identity Review Queue**")
            pending = session_mgr.list_pending_uncertain_events(ses_info["session_id"])
            if not pending:
                st.success("No pending uncertain face detections for this session.")
            else:
                eligible_list = session_mgr.get_eligible_students_for_session(ses_info["session_id"])
                stu_opts = [f"{s['student_id']} - {s['name']}" for s in eligible_list]
                for ev in pending[:5]:
                    st.warning(f"Event #{ev['event_id']} at {ev['event_time']} — Top: {ev['candidate_student_id']} ({ev['similarity_score']:.4f}) vs {ev['second_student_id']} ({ev['second_score']:.4f})")
                    with st.form(f"rev_form_{ev['event_id']}"):
                        picked_stu = st.selectbox("Verify Identity:", stu_opts if stu_opts else [ev["candidate_student_id"]], key=f"rev_sel_{ev['event_id']}")
                        rev_reason = st.text_input("Mandatory Reason:", placeholder="Verified visually in classroom", key=f"rev_rsn_{ev['event_id']}")
                        c_a, c_d = st.columns(2)
                        approve_btn = c_a.form_submit_button("✅ Approve Present", width="stretch")
                        dismiss_btn = c_d.form_submit_button("🚫 Dismiss", width="stretch")
                        if approve_btn:
                            r = session_mgr.review_uncertain_event(ev["event_id"], "APPROVE", picked_stu.split(" - ")[0], rev_reason, username, role_norm)
                            st.success(r["message"]) if r["success"] else st.error(r["message"])
                            if r["success"]:
                                st.rerun()
                        elif dismiss_btn:
                            r = session_mgr.review_uncertain_event(ev["event_id"], "DISMISS", None, rev_reason or "Not an enrolled student", username, role_norm)
                            st.info(r["message"]) if r["success"] else st.error(r["message"])
                            if r["success"]:
                                st.rerun()

        with cor_col:
            st.markdown("**✍️ Manual Attendance Correction (Audited)**")
            eligible_list = session_mgr.get_eligible_students_for_session(ses_info["session_id"])
            if not eligible_list:
                st.info("No eligible students matched this session's cohort yet.")
            else:
                with st.form("manual_correction_form"):
                    mc_stu = st.selectbox("Student:", [f"{s['student_id']} - {s['name']} ({s['roll_number']})" for s in eligible_list])
                    mc_status = st.selectbox("New Status:", ["MANUALLY_VERIFIED", "PRESENT", "LATE", "ABSENT"])
                    mc_reason = st.text_input("Mandatory Correction Reason:", placeholder="Student present in front row / medical excuse / camera occlusion")
                    mc_btn = st.form_submit_button("💾 Record Audited Correction", width="stretch")
                if mc_btn:
                    res_mc = session_mgr.apply_manual_attendance_correction(
                        session_id=ses_info["session_id"],
                        student_id=mc_stu.split(" - ")[0],
                        new_status=mc_status,
                        reason=mc_reason,
                        actor_username=username,
                        actor_role=role_norm,
                    )
                    if res_mc["success"]:
                        st.success(res_mc["message"])
                        st.rerun()
                    else:
                        st.error(res_mc["message"])

    # Session Attendance Roster Table & Sanitized CSV Export
    st.markdown("**📋 Session Attendance Roster**")
    if ses_summary["records"]:
        df_ses_rec = pd.DataFrame(ses_summary["records"])
        st.dataframe(df_ses_rec, width="stretch", hide_index=True)
        st.download_button(
            "⬇️ Export Session Attendance CSV",
            queries.sanitize_csv_dataframe(df_ses_rec).to_csv(index=False).encode("utf-8"),
            file_name=f"session_{ses_info['session_id']}.csv",
            mime="text/csv",
            key="dl_live_ses_csv",
        )
    else:
        st.info("No attendance records committed in this session yet.")


def render_admin_academic_setup_tab():
    """Phase 4 UI: Departments, Branches, Academic Years, Semesters, Sections, Subjects, Faculty & Assignments."""
    st.markdown("<h4 style='color:#0f172a; font-weight:700;'>🏛️ Academic Structure & Faculty Assignments</h4>", unsafe_allow_html=True)

    c1, c2, c3 = st.columns(3)
    with c1:
        st.markdown("**1. Departments**")
        with st.form("add_dept_form"):
            dc = st.text_input("Dept Code:", placeholder="CSE")
            dn = st.text_input("Dept Name:", placeholder="Computer Science & Engineering")
            if st.form_submit_button("Add Department", width="stretch"):
                r = academic.create_department(dc, dn, "admin")
                st.success(r["message"]) if r["success"] else st.error(r["message"])
        depts = academic.list_departments()
        if depts:
            st.dataframe(pd.DataFrame(depts), width="stretch", hide_index=True)

    with c2:
        st.markdown("**2. Branches**")
        dept_codes = [d["dept_code"] for d in academic.list_departments()]
        with st.form("add_branch_form"):
            bc = st.text_input("Branch Code:", placeholder="CSE-DS")
            bn = st.text_input("Branch Name:", placeholder="CSE (Data Science)")
            bd = st.selectbox("Department:", dept_codes if dept_codes else ["CSE"])
            if st.form_submit_button("Add Branch", width="stretch"):
                r = academic.create_branch(bc, bn, bd, "admin")
                st.success(r["message"]) if r["success"] else st.error(r["message"])
        branches = academic.list_branches()
        if branches:
            st.dataframe(pd.DataFrame(branches), width="stretch", hide_index=True)

    with c3:
        st.markdown("**3. Academic Years, Semesters & Sections**")
        with st.form("add_ay_sem_sec_form"):
            ay = st.text_input("Academic Year:", placeholder="2023-2027")
            sem_c = st.text_input("Semester Code:", placeholder="7")
            sec_id = st.text_input("Section:", placeholder="A")
            if st.form_submit_button("Add Academic Entities", width="stretch"):
                msgs = []
                if ay.strip():
                    msgs.append(academic.create_academic_year(ay, "admin")["message"])
                if sem_c.strip():
                    msgs.append(academic.create_semester(sem_c, f"Semester {sem_c}", actor_role="admin")["message"])
                if sec_id.strip():
                    msgs.append(academic.create_section(sec_id, f"Section {sec_id}", actor_role="admin")["message"])
                st.info(" | ".join(msgs) if msgs else "Enter at least one value.")

    st.divider()
    s_col, f_col = st.columns(2)
    with s_col:
        st.markdown("**4. Subjects**")
        with st.form("add_subject_form"):
            sub_id = st.text_input("Subject ID:", placeholder="SUB_ML701")
            sub_code = st.text_input("Subject Code:", placeholder="CS701PC")
            sub_name = st.text_input("Subject Name:", placeholder="Machine Learning")
            sub_dept = st.text_input("Department:", value="CSE-DS")
            sub_sem = st.text_input("Semester:", value="7")
            if st.form_submit_button("Register Subject", width="stretch"):
                r = academic.create_subject(sub_id, sub_code, sub_name, sub_dept, sub_dept, sub_sem, actor_role="admin")
                st.success(r["message"]) if r["success"] else st.error(r["message"])
        subs = academic.list_subjects()
        if subs:
            st.dataframe(pd.DataFrame(subs)[["subject_id", "subject_code", "subject_name", "department", "semester"]], width="stretch", hide_index=True)

    with f_col:
        st.markdown("**5. Faculty Registration & Linking**")
        fac_users = [""] + [u["username"] for u in list_users(actor_role="admin") if u["role"] == "faculty"]
        with st.form("add_faculty_form"):
            fid = st.text_input("Faculty ID:", placeholder="FAC001")
            fname = st.text_input("Full Name:", placeholder="Dr. A. Sharma")
            fdept = st.text_input("Department:", value="CSE-DS")
            femail = st.text_input("Email:", placeholder="sharma@college.edu")
            flink = st.selectbox("Link Faculty Login Username:", fac_users)
            if st.form_submit_button("Register Faculty", width="stretch"):
                r = academic.register_faculty(fid, fname, fdept, femail, linked_username=flink or None, actor_role="admin")
                st.success(r["message"]) if r["success"] else st.error(r["message"])
        facs = academic.list_faculty()
        if facs:
            st.dataframe(pd.DataFrame(facs)[["faculty_id", "full_name", "department", "linked_username"]], width="stretch", hide_index=True)

    st.markdown("**6. Assign Faculty -> Subject -> Classroom Cohort**")
    fac_opts = [f["faculty_id"] for f in academic.list_faculty(active_only=True)]
    sub_opts = [s["subject_id"] for s in academic.list_subjects(active_only=True)]
    cls_opts = [""] + [c["classroom_id"] for c in academic.list_classrooms(active_only=True)]
    if fac_opts and sub_opts:
        with st.form("assign_faculty_form"):
            a1, a2, a3, a4, a5, a6 = st.columns(6)
            af = a1.selectbox("Faculty:", fac_opts)
            asub = a2.selectbox("Subject:", sub_opts)
            acls = a3.selectbox("Classroom:", cls_opts)
            abr = a4.text_input("Branch:", value="CSE-DS")
            asem = a5.text_input("Sem:", value="7")
            asec = a6.text_input("Sec:", value="A")
            a_ay = st.text_input("Academic Year:", value="2023-2027")
            if st.form_submit_button("Create Assignment", width="stretch"):
                r = academic.assign_faculty_subject(af, asub, acls, abr, asem, asec, a_ay, "admin")
                st.success(r["message"]) if r["success"] else st.error(r["message"])
    assigns = academic.list_faculty_assignments()
    if assigns:
        st.dataframe(pd.DataFrame(assigns), width="stretch", hide_index=True)


def render_classroom_and_camera_tab():
    """Universal Camera Discovery, Classroom Mapping, Health Monitoring & Preview."""
    st.markdown("<h4 style='color:#0f172a; font-weight:700;'>🏫 Classrooms & Universal Authorized Cameras</h4>", unsafe_allow_html=True)

    if st.button("🔎 Scan Host Built-in & USB Webcams", key="admin_scan_usb"):
        found_usb = camera_mgr.detect_available_cameras(max_index=4, require_all=True)
        st.session_state["admin_probed_usb"] = found_usb
    if st.session_state.get("admin_probed_usb") is not None:
        probed_u = st.session_state["admin_probed_usb"]
        if probed_u:
            st.success("Host USB camera(s) discovered: " + ", ".join(u["label"] for u in probed_u))
        else:
            st.info("No host USB camera detected inside this container/runtime. Use native Windows HTTPS for host USB cameras or configure IP/RTSP streams below.")

    all_rooms = academic.list_classrooms()
    room_choices = [""] + [r["classroom_id"] for r in all_rooms]

    cam_col, cls_col = st.columns(2)
    with cam_col:
        st.markdown("**📷 Register Authorized Camera Source**")
        with st.form("add_camera_form"):
            cam_id = st.text_input("Camera ID:", placeholder="CAM_101_FRONT")
            cam_name = st.text_input("Camera Name:", placeholder="CSE Classroom 101 Main Camera")
            src_type = st.selectbox(
                "Camera Source Type:",
                ["BUILTIN_WEBCAM", "USB_WEBCAM", "IP_CAMERA", "RTSP", "NETWORK_STREAM"],
                format_func=lambda x: camera_mgr.SOURCE_TYPE_LABELS.get(x, x),
            )
            cam_room = st.selectbox("Assigned Classroom (recommended):", room_choices, help="Maps this camera strictly to an authorized classroom.")
            dev_idx = st.number_input("USB Device Index (for Built-in / USB):", min_value=0, max_value=32, value=0)
            stream_url = st.text_input("Stream URL (for IP / RTSP / Network Stream — NO plaintext password):", placeholder="rtsp://192.168.1.50:554/stream1")
            user_ref = st.text_input("Camera Username (optional):", placeholder="cam_operator")
            sec_key = st.text_input("Env Secret Var Name (for password):", placeholder="CAM_101_PASSWORD")
            auth_ref = st.text_input("College IT Authorization Reference:", placeholder="IT-AUTH-2026-101")
            r1, r2, r3 = st.columns(3)
            res_w = r1.number_input("Width:", value=640, min_value=320, max_value=1920)
            res_h = r2.number_input("Height:", value=480, min_value=240, max_value=1080)
            samp_s = r3.number_input("Sample Interval (s):", value=0.5, min_value=0.05, max_value=30.0)
            if st.form_submit_button("Save Camera Configuration", width="stretch"):
                r = camera_mgr.register_camera(
                    camera_id=cam_id, camera_name=cam_name, source_type=src_type,
                    device_index=int(dev_idx), stream_url=stream_url or None,
                    env_secret_key=sec_key or None, username_ref=user_ref or None,
                    resolution_width=int(res_w), resolution_height=int(res_h),
                    sample_interval_sec=float(samp_s), authorization_ref=auth_ref or None,
                    classroom_id=cam_room or None, actor_role="admin",
                )
                st.success(r["message"]) if r["success"] else st.error(r["message"])

        cams = camera_mgr.list_cameras()
        if cams:
            st.markdown("**📊 Registered Camera Health & Classroom Mapping**")
            df_cams = pd.DataFrame(cams)[
                ["camera_id", "camera_name", "source_type", "classroom_id", "source_display", "is_active", "health_status", "last_frame_at"]
            ]
            st.dataframe(df_cams, width="stretch", hide_index=True)

            sel_test_cam = st.selectbox("Select Camera to Test / Preview / Reassign:", [c["camera_id"] for c in cams], key="test_cam_sel")
            tc1, tc2 = st.columns(2)
            with tc1:
                if st.button("🩺 Test Connection", width="stretch", key="admin_btn_test_cam"):
                    t_res = camera_mgr.test_camera_connection(sel_test_cam)
                    st.success(t_res["message"]) if t_res["success"] else st.error(t_res["message"])
            with tc2:
                if st.button("👁️ Live Stream Preview", width="stretch", key="admin_btn_prev_cam"):
                    p_res = camera_mgr.preview_camera_snapshot(camera_id=sel_test_cam)
                    st.session_state["admin_cam_preview"] = p_res
                    if not p_res["success"]:
                        st.error(p_res["message"])
            adm_p = st.session_state.get("admin_cam_preview")
            if adm_p and adm_p.get("success") and adm_p.get("camera_id") == sel_test_cam and adm_p.get("frame_rgb") is not None:
                st.image(adm_p["frame_rgb"], caption=f"{sel_test_cam} ({adm_p.get('frame_resolution')}, {adm_p.get('backend')}, {adm_p.get('latency_ms')} ms)", width="stretch")

            with st.expander("🔗 Reassign Classroom or Toggle Status"):
                re_room = st.selectbox("Assign to Classroom:", room_choices, key="reassign_cam_room")
                rc1, rc2, rc3 = st.columns(3)
                if rc1.button("Bind Classroom", width="stretch", key="btn_bind_room"):
                    b_res = camera_mgr.assign_camera_to_classroom(sel_test_cam, re_room, actor_role="admin")
                    st.success(b_res["message"]) if b_res["success"] else st.error(b_res["message"])
                if rc2.button("Activate", width="stretch", key="btn_act_cam"):
                    a_res = camera_mgr.set_camera_active(sel_test_cam, True, actor_role="admin")
                    st.success(a_res["message"]) if a_res["success"] else st.error(a_res["message"])
                if rc3.button("Deactivate", width="stretch", key="btn_deact_cam"):
                    d_res = camera_mgr.set_camera_active(sel_test_cam, False, actor_role="admin")
                    st.warning(d_res["message"]) if d_res["success"] else st.error(d_res["message"])

    with cls_col:
        st.markdown("**🏫 Register Classroom**")
        cam_opts = [""] + [c["camera_id"] for c in camera_mgr.list_cameras(active_only=True)]
        with st.form("add_classroom_form"):
            cl_id = st.text_input("Classroom ID:", placeholder="CR101")
            cl_name = st.text_input("Classroom Name:", placeholder="CSE Classroom 101")
            cl_bldg = st.text_input("Building:", value="Academic Block A")
            cl_flr = st.text_input("Floor:", value="1st Floor")
            cl_cap = st.number_input("Capacity:", min_value=1, max_value=300, value=60)
            cl_dept = st.text_input("Department:", value="CSE-DS")
            cl_sec = st.text_input("Default Section:", value="A")
            cl_cam = st.selectbox("Assigned Camera:", cam_opts)
            if st.form_submit_button("Create Classroom", width="stretch"):
                r = academic.create_classroom(
                    classroom_id=cl_id, classroom_name=cl_name, building=cl_bldg,
                    floor=cl_flr, department=cl_dept, branch=cl_dept, section=cl_sec,
                    capacity=int(cl_cap), camera_id=cl_cam or None, actor_role="admin",
                )
                st.success(r["message"]) if r["success"] else st.error(r["message"])

        rooms = academic.list_classrooms()
        if rooms:
            st.dataframe(pd.DataFrame(rooms), width="stretch", hide_index=True)


def render_timetable_tab():
    """Phase 9 UI: Timetable Slot Creation & Weekly View."""
    st.markdown("<h4 style='color:#0f172a; font-weight:700;'>🗓️ College Timetable Scheduler</h4>", unsafe_allow_html=True)

    rooms = academic.list_classrooms(active_only=True)
    subs = academic.list_subjects(active_only=True)
    facs = academic.list_faculty(active_only=True)

    if rooms and subs and facs:
        with st.form("add_timetable_slot_form"):
            t1, t2, t3 = st.columns(3)
            tt_day = t1.selectbox("Day:", list(session_mgr.DAYS_OF_WEEK))
            tt_start = t2.text_input("Start Time (HH:MM):", value="09:00")
            tt_end = t3.text_input("End Time (HH:MM):", value="09:50")

            t4, t5, t6 = st.columns(3)
            tt_room = t4.selectbox("Classroom:", [f"{r['classroom_id']} - {r['classroom_name']}" for r in rooms])
            tt_sub = t5.selectbox("Subject:", [f"{s['subject_id']} - {s['subject_code']}" for s in subs])
            tt_fac = t6.selectbox("Faculty:", [f"{f['faculty_id']} - {f['full_name']}" for f in facs])

            t7, t8, t9, t10, t11 = st.columns(5)
            tt_br = t7.text_input("Branch:", value="CSE-DS")
            tt_yr = t8.text_input("Year:", value="4")
            tt_sem = t9.text_input("Semester:", value="7")
            tt_sec = t10.text_input("Section:", value="A")
            tt_ay = t11.text_input("Acad Year:", value="2023-2027")
            if st.form_submit_button("Add Timetable Slot (Conflict-Checked)", width="stretch"):
                r = session_mgr.create_timetable_slot(
                    day_of_week=tt_day, start_time=tt_start, end_time=tt_end,
                    classroom_id=tt_room.split(" - ")[0],
                    subject_id=tt_sub.split(" - ")[0],
                    faculty_id=tt_fac.split(" - ")[0],
                    branch=tt_br, current_year=tt_yr, semester=tt_sem, section=tt_sec, academic_year=tt_ay,
                    actor_role="admin",
                )
                st.success(r["message"]) if r["success"] else st.error(r["message"])
    else:
        st.info("Configure Classrooms, Subjects, and Faculty before creating timetable slots.")

    slots = session_mgr.list_timetable_slots()
    if slots:
        st.dataframe(pd.DataFrame(slots), width="stretch", hide_index=True)
    else:
        st.info("No timetable slots defined yet.")


def render_session_reports_analytics_tab():
    """Phase 15 UI: Subject, Faculty, Classroom & Section Analytics + Audit Corrections Export."""
    st.markdown("<h4 style='color:#0f172a; font-weight:700;'>🏫 Multi-Classroom Session Reports & Corrections Audit</h4>", unsafe_allow_html=True)

    f1, f2, f3 = st.columns(3)
    br_filter = f1.text_input("Filter Branch (optional):", value="All", key="rep_ses_br")
    sec_filter = f2.text_input("Filter Section (optional):", value="All", key="rep_ses_sec")
    fac_opts = ["All"] + [f["faculty_id"] for f in academic.list_faculty()]
    fac_filter = f3.selectbox("Filter Faculty:", fac_opts, key="rep_ses_fac")

    sub_rows = queries.get_subject_attendance_summary(branch=br_filter, section=sec_filter, faculty_id=fac_filter)
    fac_rows = queries.get_faculty_attendance_summary(branch=br_filter, section=sec_filter, faculty_id=fac_filter)
    cls_rows = queries.get_classroom_attendance_summary(branch=br_filter, section=sec_filter, faculty_id=fac_filter)
    sec_rows = queries.get_section_attendance_summary(branch=br_filter, section=sec_filter, faculty_id=fac_filter)

    r1, r2 = st.columns(2)
    with r1:
        st.markdown("**📘 Subject-Wise Session Attendance**")
        if sub_rows:
            df_sub = pd.DataFrame(sub_rows)
            st.dataframe(df_sub, width="stretch", hide_index=True)
            st.download_button(
                "⬇️ Download Subject Report CSV",
                queries.sanitize_csv_dataframe(df_sub).to_csv(index=False).encode("utf-8"),
                file_name=f"subject_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
                mime="text/csv",
                key="dl_sub_csv",
            )
        else:
            st.info("No session-based subject attendance recorded yet.")

        st.markdown("**👨‍🏫 Faculty-Wise Session Summary**")
        if fac_rows:
            st.dataframe(pd.DataFrame(fac_rows), width="stretch", hide_index=True)
        else:
            st.info("No faculty session statistics available yet.")

    with r2:
        st.markdown("**🏫 Classroom-Wise Attendance Summary**")
        if cls_rows:
            df_cls = pd.DataFrame(cls_rows)
            st.dataframe(df_cls, width="stretch", hide_index=True)
            st.download_button(
                "⬇️ Download Classroom Report CSV",
                queries.sanitize_csv_dataframe(df_cls).to_csv(index=False).encode("utf-8"),
                file_name=f"classroom_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
                mime="text/csv",
                key="dl_cls_csv",
            )
        else:
            st.info("No classroom session statistics available yet.")

        st.markdown("**🧩 Section-Wise Attendance Summary**")
        if sec_rows:
            st.dataframe(pd.DataFrame(sec_rows), width="stretch", hide_index=True)
        else:
            st.info("No section session statistics available yet.")

    st.divider()
    st.markdown("**📝 Audited Manual Attendance Corrections Log**")
    corrs = session_mgr.list_corrections()
    if corrs:
        st.dataframe(pd.DataFrame(corrs), width="stretch", hide_index=True)
    else:
        st.info("No manual attendance corrections logged.")
