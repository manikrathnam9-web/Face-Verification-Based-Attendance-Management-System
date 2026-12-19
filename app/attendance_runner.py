import os
import sys
import time
from datetime import datetime
import sqlite3
import cv2
import numpy as np

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from app.face_engine import face_engine, DEFAULT_VERIFICATION_THRESHOLD, DEFAULT_MIN_MARGIN
from app.attendance import record_attendance, has_attended_today, has_attended_session
from app.enrollment import load_student_angle_embeddings
from app.runtime_config import get_data_dir, get_database_path
from database.punctuality import classify_punctuality

DATABASE_PATH = get_database_path()
EMBEDDINGS_DIR = get_data_dir("embeddings")


def load_enrolled_students(
    branch: str = None,
    current_year: str = None,
    semester: str = None,
    section: str = None,
    department: str = None,
) -> list:
    """
    Fetch active consented students and their validated 512-D embeddings.
    When academic cohort filters are supplied, scopes strictly to matching branch/year/semester/section.
    Safely skips missing or corrupted embedding files.
    """
    if not os.path.exists(DATABASE_PATH):
        return []

    has_cohort_filter = any(
        v is not None and str(v).strip() and str(v).strip() != "All"
        for v in (branch, current_year, semester, section, department)
    )

    conn = None
    try:
        conn = sqlite3.connect(DATABASE_PATH, timeout=10.0)
        conn.execute("PRAGMA foreign_keys = ON")
        cur = conn.cursor()

        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='student_academic_profiles'")
        has_profiles_table = cur.fetchone() is not None

        if has_profiles_table:
            clauses = ["s.consent_status = 'yes'", "COALESCE(p.account_status, 'active') = 'active'"]
            params = []
            if department and department != "All":
                clauses.append("LOWER(s.department) = LOWER(?)")
                params.append(str(department).strip())
            if branch and branch != "All":
                clauses.append("LOWER(COALESCE(p.branch, s.department)) = LOWER(?)")
                params.append(str(branch).strip())
            if current_year and current_year != "All":
                clauses.append("LOWER(COALESCE(p.current_year, s.year)) = LOWER(?)")
                params.append(str(current_year).strip())
            if semester and semester != "All":
                clauses.append("(COALESCE(p.semester, '') = '' OR LOWER(p.semester) = LOWER(?))")
                params.append(str(semester).strip())
            if section and section != "All":
                clauses.append("(COALESCE(p.section, '') = '' OR LOWER(p.section) = LOWER(?))")
                params.append(str(section).strip())

            cur.execute(
                f"""
                SELECT s.student_id, s.name, s.department, s.year, s.consent_status,
                       COALESCE(p.roll_number, s.student_id), COALESCE(p.branch, s.department),
                       COALESCE(p.academic_year, ''), COALESCE(p.current_year, s.year),
                       COALESCE(p.semester, ''), COALESCE(p.section, ''),
                       COALESCE(p.photo_path, '')
                FROM students s
                LEFT JOIN student_academic_profiles p ON s.student_id = p.student_id
                WHERE {' AND '.join(clauses)}
                """,
                params,
            )
        else:
            clauses = ["consent_status = 'yes'"]
            params = []
            if department and department != "All":
                clauses.append("LOWER(department) = LOWER(?)")
                params.append(str(department).strip())
            if branch and branch != "All" and not department:
                clauses.append("LOWER(department) = LOWER(?)")
                params.append(str(branch).strip())
            if current_year and current_year != "All":
                clauses.append("LOWER(year) = LOWER(?)")
                params.append(str(current_year).strip())
            cur.execute(
                f"""
                SELECT student_id, name, department, year, consent_status,
                       student_id, department, '', year, '', '', ''
                FROM students
                WHERE {' AND '.join(clauses)}
                """,
                params,
            )
        rows = cur.fetchall()
    except sqlite3.Error as err:
        print(f"[Warning] Failed querying enrolled students: {err}")
        return []
    finally:
        if conn is not None:
            conn.close()

    enrolled = []
    for row in rows:
        s_id, name, dept, year, _, roll_no, br, acad_yr, cur_yr, sem, sec, photo_p = row
        emb_path = os.path.join(EMBEDDINGS_DIR, f"{s_id}.npy")
        if os.path.exists(emb_path):
            try:
                emb = np.load(emb_path, allow_pickle=False)
                valid_emb_ok, valid_emb, reason = face_engine.validate_embedding(emb)
                if not valid_emb_ok or valid_emb is None:
                    print(f"[Warning] Invalid embedding skipped for {s_id}: {reason}")
                    continue
                angle_embs = load_student_angle_embeddings(s_id, emb_dir=EMBEDDINGS_DIR)
                if not angle_embs:
                    angle_embs = [valid_emb]
                enrolled.append({
                    "student_id": s_id,
                    "roll_number": roll_no,
                    "name": name,
                    "department": dept,
                    "branch": br,
                    "academic_year": acad_yr,
                    "current_year": cur_yr,
                    "year": year,
                    "semester": sem,
                    "section": sec,
                    "photo_path": photo_p,
                    "embedding": valid_emb,
                    "embeddings": angle_embs,
                })
            except Exception as err:
                print(f"[Warning] Failed loading embedding for {s_id}: {err}")
        else:
            print(f"[Warning] Embedding file missing for enrolled student: {s_id}")

    return enrolled


def resolve_enrolled_student_db_record(student_id: str, session_id: str = None) -> tuple[dict | None, str]:
    """
    Resolve authoritative student academic/enrollment record from college SQLite database
    after a confident face recognition match. Validates active consent and session eligibility.
    Never invents student metadata from recognition results alone.
    """
    sid = str(student_id or "").strip()
    if not sid or not os.path.exists(DATABASE_PATH):
        return None, "Student record or database unavailable."

    conn = None
    try:
        conn = sqlite3.connect(DATABASE_PATH, timeout=10.0)
        conn.execute("PRAGMA foreign_keys = ON")
        cur = conn.cursor()

        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='student_academic_profiles'")
        has_prof = cur.fetchone() is not None
        if has_prof:
            row = cur.execute(
                """
                SELECT s.student_id, s.name, s.department, s.year, s.consent_status,
                       COALESCE(p.roll_number, s.student_id), COALESCE(p.branch, s.department),
                       COALESCE(p.academic_year, ''), COALESCE(p.current_year, s.year),
                       COALESCE(p.semester, ''), COALESCE(p.section, ''),
                       COALESCE(p.photo_path, ''), COALESCE(p.account_status, 'active')
                FROM students s
                LEFT JOIN student_academic_profiles p ON s.student_id = p.student_id
                WHERE s.student_id = ?
                """,
                (sid,),
            ).fetchone()
        else:
            r = cur.execute(
                "SELECT student_id, name, department, year, consent_status FROM students WHERE student_id = ?",
                (sid,),
            ).fetchone()
            row = (r[0], r[1], r[2], r[3], r[4], r[0], r[2], "", r[3], "", "", "", "active") if r else None

        if row is None:
            return None, f"Student '{sid}' not found in college database."

        if str(row[4]).lower() != "yes" or str(row[12]).lower() != "active":
            return None, f"Student '{sid}' account or biometric consent is inactive."

        record = {
            "student_id": row[0],
            "name": row[1],
            "department": row[2],
            "year": row[3],
            "consent_status": row[4],
            "roll_number": row[5] or row[0],
            "branch": row[6] or row[2],
            "academic_year": row[7] or "",
            "current_year": row[8] or row[3],
            "semester": row[9] or "",
            "section": row[10] or "",
            "photo_path": row[11] or "",
        }

        if session_id:
            ses_row = cur.execute(
                """
                SELECT status, branch, current_year, semester, section
                FROM attendance_sessions
                WHERE session_id = ?
                """,
                (session_id,),
            ).fetchone()
            if ses_row is None:
                return None, f"Attendance session '{session_id}' not found."
            ses_status, ses_br, ses_yr, ses_sem, ses_sec = ses_row
            if str(ses_status).upper() != "ACTIVE":
                return None, f"Attendance session '{session_id}' is {ses_status}; attendance blocked."
            if ses_br and record["branch"] and record["branch"].strip().lower() != ses_br.strip().lower():
                return None, f"Student branch '{record['branch']}' is not eligible for session branch '{ses_br}'."
            if ses_yr and record["current_year"] and record["current_year"].strip().lower() != ses_yr.strip().lower():
                return None, f"Student year '{record['current_year']}' does not match session year '{ses_yr}'."
            if ses_sem and record["semester"] and record["semester"].strip().lower() != ses_sem.strip().lower():
                return None, f"Student semester '{record['semester']}' does not match session semester '{ses_sem}'."
            if ses_sec and record["section"] and record["section"].strip().lower() != ses_sec.strip().lower():
                return None, f"Student section '{record['section']}' is not eligible for session section '{ses_sec}'."

        return record, "OK"
    except sqlite3.Error as err:
        return None, f"Database lookup failure: {err}"
    finally:
        if conn is not None:
            conn.close()


class LiveAttendanceTracker:
    """
    Stateful real-time multi-face tracking and automatic attendance stabilization engine.
    - Supports both legacy daily mode (session_id=None) and cohort-scoped multi-classroom session mode.
    - Evaluates multiple faces in the same frame independently.
    - Preserves threshold=0.58 / min_margin=0.05 safeguards and routes ambiguous matches to review.
    """

    def __init__(
        self,
        consecutive_required: int = 3,
        session_id: str = None,
        classroom_id: str = None,
        subject_id: str = None,
        faculty_id: str = None,
        camera_id: str = None,
        branch: str = None,
        current_year: str = None,
        semester: str = None,
        section: str = None,
        session_start_time: str = None,
        late_after_minutes: int = 15,
    ):
        self.consecutive_required = max(1, int(consecutive_required))
        self.session_id = str(session_id).strip() if session_id else None
        self.classroom_id = classroom_id
        self.subject_id = subject_id
        self.faculty_id = faculty_id
        self.camera_id = camera_id
        self.branch = branch
        self.current_year = current_year
        self.semester = semester
        self.section = section
        self.session_start_time = session_start_time
        self.late_after_minutes = max(0, int(late_after_minutes))

        self.consecutive_counts = {}
        self.session_logged = set()
        self._logged_uncertain_pairs = set()
        self.total_frames_processed = 0
        self.total_faces_detected = 0
        self.total_inference_ms = 0.0
        self.enrolled_students = []
        self.refresh_enrolled_students()

    @property
    def avg_inference_ms(self) -> float:
        if self.total_frames_processed == 0:
            return 0.0
        return round(self.total_inference_ms / self.total_frames_processed, 2)

    def refresh_enrolled_students(self):
        """Reloads enrolled (or cohort-scoped) students and resets consecutive counts."""
        self.consecutive_counts.clear()
        self.enrolled_students = load_enrolled_students(
            branch=self.branch,
            current_year=self.current_year,
            semester=self.semester,
            section=self.section,
        )
        return self.enrolled_students

    def reset_counts(self):
        """Resets consecutive frame counts."""
        self.consecutive_counts.clear()

    def _compute_session_punctuality(self, now_dt: datetime) -> str:
        if self.session_start_time:
            try:
                st_dt = datetime.strptime(
                    f"{now_dt.strftime('%Y-%m-%d')} {self.session_start_time}",
                    "%Y-%m-%d %H:%M:%S",
                )
                elapsed_min = (now_dt - st_dt).total_seconds() / 60.0
                return "LATE" if elapsed_min > self.late_after_minutes else "ON TIME"
            except ValueError:
                pass
        return classify_punctuality(now_dt.strftime("%H:%M:%S"))

    def process_frame(
        self,
        frame: np.ndarray,
        threshold: float = DEFAULT_VERIFICATION_THRESHOLD,
        min_margin: float = DEFAULT_MIN_MARGIN,
        auto_record: bool = True,
        quality_filter: bool = False,
    ) -> tuple:
        """
        Processes a single video frame for simultaneous multi-face identification.
        Returns: (annotated_frame, face_evaluations, newly_recorded)
        """
        if (
            frame is None
            or not isinstance(frame, np.ndarray)
            or frame.size == 0
            or frame.ndim != 3
            or frame.shape[2] != 3
        ):
            self.reset_counts()
            return frame, [], []

        t0 = time.perf_counter()
        display_frame = frame.copy()
        h, w, _ = display_frame.shape

        if not self.enrolled_students:
            self.refresh_enrolled_students()

        face_evaluations = []
        newly_recorded = []
        seen_students_this_frame = set()

        try:
            faces = face_engine.detect_faces(frame)
        except Exception as e:
            print(f"[LiveAttendanceTracker] Detection error: {e}")
            faces = []

        self.total_frames_processed += 1
        self.total_faces_detected += len(faces)

        now_dt = datetime.now()
        now_str = now_dt.strftime("%H:%M:%S")
        punctuality_status = self._compute_session_punctuality(now_dt) if self.session_id else classify_punctuality(now_str)
        meta_by_id = {s["student_id"]: s for s in self.enrolled_students}

        for idx, face in enumerate(faces, start=1):
            q_emb = getattr(face, "embedding", None)
            bbox = face.bbox if hasattr(face, "bbox") else np.array([0, 0, 0, 0])

            if quality_filter:
                q_ok, q_msg = face_engine.check_quality(frame, face)
                if not q_ok:
                    face_engine.draw_hud(display_frame, bbox, "LOW QUALITY - RETRY", color=(148, 163, 184), subtitle=q_msg[:42])
                    face_evaluations.append({
                        "face_index": idx,
                        "bbox": bbox,
                        "status": "LOW_QUALITY",
                        "result_code": "ERROR",
                        "verified": False,
                        "student_id": None,
                        "roll_number": "",
                        "name": "Low Quality Frame",
                        "department": "N/A",
                        "branch": "N/A",
                        "academic_year": "",
                        "current_year": "",
                        "semester": "",
                        "section": "",
                        "photo_path": "",
                        "timestamp": now_str,
                        "attendance_status": "ERROR",
                        "score": 0.0,
                        "score_margin": 0.0,
                        "is_ambiguous": False,
                        "already_marked": False,
                        "consecutive_count": 0,
                        "consecutive_required": self.consecutive_required,
                        "punctuality": "N/A",
                        "attendance_record": None,
                        "quality_message": q_msg,
                    })
                    continue

            valid_q, valid_q_emb, _ = face_engine.validate_embedding(q_emb)
            if not valid_q or valid_q_emb is None:
                continue

            # Run 1:N Identification with threshold and margin checks
            match_info = face_engine.identify_1_to_n(
                query_embedding=valid_q_emb,
                enrolled_students=self.enrolled_students,
                threshold=threshold,
                min_margin=min_margin
            )

            is_verified = match_info["verified"]
            best_student = match_info["best_student"]
            matched_candidate = match_info.get("matched_candidate")
            best_score = match_info["best_score"]
            second_score = match_info.get("second_score", 0.0)
            score_margin = match_info["score_margin"]
            is_ambiguous = match_info["is_ambiguous"]

            already_marked = False
            rec_result = None

            if is_verified and best_student:
                sid = best_student["student_id"]
                db_stu, db_err = resolve_enrolled_student_db_record(sid, session_id=self.session_id)
                if db_stu is None:
                    face_engine.draw_hud(display_frame, bbox, f"INELIGIBLE ({sid})", color=(0, 0, 255), subtitle=db_err[:42])
                    face_evaluations.append({
                        "face_index": idx,
                        "bbox": bbox,
                        "status": "INELIGIBLE",
                        "result_code": "ERROR",
                        "verified": False,
                        "student_id": sid,
                        "roll_number": sid,
                        "name": best_student["name"],
                        "department": best_student["department"],
                        "branch": best_student["department"],
                        "academic_year": "",
                        "current_year": "",
                        "semester": "",
                        "section": "",
                        "photo_path": "",
                        "timestamp": now_str,
                        "attendance_status": "REJECTED",
                        "score": best_score,
                        "score_margin": score_margin,
                        "is_ambiguous": False,
                        "already_marked": False,
                        "consecutive_count": 0,
                        "consecutive_required": self.consecutive_required,
                        "punctuality": "N/A",
                        "attendance_record": None,
                        "quality_message": db_err,
                    })
                    continue

                s_name = db_stu["name"]
                s_dept = db_stu["department"]
                s_roll = db_stu["roll_number"]
                s_branch = db_stu["branch"]
                s_acad_yr = db_stu["academic_year"]
                s_cur_yr = db_stu["current_year"]
                s_sem = db_stu["semester"]
                s_sec = db_stu["section"]
                s_photo = db_stu["photo_path"]

                if sid in seen_students_this_frame:
                    current_count = self.consecutive_counts.get(sid, 0)
                else:
                    seen_students_this_frame.add(sid)
                    current_count = self.consecutive_counts.get(sid, 0) + 1
                    self.consecutive_counts[sid] = current_count

                if sid in self.session_logged:
                    already_marked = True
                else:
                    already_marked = has_attended_session(sid, self.session_id) if self.session_id else has_attended_today(sid)
                    if already_marked:
                        self.session_logged.add(sid)

                att_label = "LATE" if punctuality_status == "LATE" else "PRESENT"
                result_code = "RECOGNIZED"
                final_att_status = att_label if self.session_id else punctuality_status
                if already_marked:
                    tag = f"{s_name} ({s_roll})"
                    sub = f"ALREADY LOGGED | Score: {best_score:.2f}"
                    color = (0, 215, 255)
                    eval_status = "ALREADY_LOGGED"
                    result_code = "DUPLICATE"
                    final_att_status = "DUPLICATE"
                elif current_count >= self.consecutive_required:
                    if auto_record:
                        try:
                            rec_result = record_attendance(
                                student_id=sid,
                                name=s_name,
                                department=s_dept,
                                similarity_score=best_score,
                                verification_status="VERIFIED",
                                session_id=self.session_id,
                                classroom_id=self.classroom_id,
                                subject_id=self.subject_id,
                                faculty_id=self.faculty_id,
                                attendance_status=att_label if self.session_id else None,
                            )
                        except Exception as db_exc:
                            print(f"[LiveAttendanceTracker] Database error recording {sid}: {db_exc}")
                            rec_result = {"success": False, "status": "ERROR", "message": str(db_exc)}

                        if rec_result.get("success"):
                            self.session_logged.add(sid)
                            newly_recorded.append(rec_result)
                            tag = f"{s_name} [{punctuality_status}] - VERIFIED"
                            sub = f"ATTENDANCE MARKED | Score: {best_score:.2f} (Margin: {score_margin:.2f})"
                            color = (0, 255, 0)
                            eval_status = "VERIFIED"
                            result_code = "RECOGNIZED"
                        elif rec_result.get("status") == "DUPLICATE":
                            self.session_logged.add(sid)
                            already_marked = True
                            tag = f"{s_name} ({s_roll})"
                            sub = f"ALREADY LOGGED | Score: {best_score:.2f}"
                            color = (0, 215, 255)
                            eval_status = "ALREADY_LOGGED"
                            result_code = "DUPLICATE"
                            final_att_status = "DUPLICATE"
                        else:
                            tag = f"{s_name} - DB ERROR"
                            sub = f"RETRYING | Score: {best_score:.2f}"
                            color = (0, 140, 255)
                            eval_status = "DB_ERROR"
                            result_code = "ERROR"
                            final_att_status = "ERROR"
                    else:
                        tag = f"{s_name} [{punctuality_status}] - VERIFIED"
                        sub = f"ATTENDANCE MARKED | Score: {best_score:.2f} (Margin: {score_margin:.2f})"
                        color = (0, 255, 0)
                        eval_status = "VERIFIED"
                        result_code = "RECOGNIZED"
                else:
                    tag = f"VERIFYING: {s_name} ({current_count}/{self.consecutive_required})"
                    sub = f"HOLD STILL... | Score: {best_score:.2f}"
                    color = (255, 200, 0)
                    eval_status = "STABILIZING"
                    result_code = "RECOGNIZED"
                    final_att_status = "STABILIZING"

                face_evaluations.append({
                    "face_index": idx,
                    "bbox": bbox,
                    "status": eval_status,
                    "result_code": result_code,
                    "verified": is_verified,
                    "student_id": sid,
                    "roll_number": s_roll,
                    "name": s_name,
                    "department": s_dept,
                    "branch": s_branch,
                    "academic_year": s_acad_yr,
                    "current_year": s_cur_yr,
                    "semester": s_sem,
                    "section": s_sec,
                    "photo_path": s_photo,
                    "timestamp": now_str,
                    "attendance_status": final_att_status,
                    "score": best_score,
                    "score_margin": score_margin,
                    "is_ambiguous": is_ambiguous,
                    "already_marked": already_marked,
                    "consecutive_count": current_count,
                    "consecutive_required": self.consecutive_required,
                    "punctuality": punctuality_status,
                    "attendance_record": rec_result
                })

            elif is_ambiguous:
                cand_id = matched_candidate["student_id"] if matched_candidate else None
                comps = match_info.get("comparisons") or []
                sec_id = comps[1]["student_id"] if len(comps) > 1 else None
                pair_key = tuple(sorted((str(cand_id or ""), str(sec_id or ""))))
                logged_review = False
                if self.session_id and auto_record and pair_key not in self._logged_uncertain_pairs:
                    self._logged_uncertain_pairs.add(pair_key)
                    try:
                        from app.session_manager import log_recognition_event
                        log_recognition_event(
                            session_id=self.session_id,
                            classroom_id=self.classroom_id,
                            camera_id=self.camera_id,
                            candidate_student_id=cand_id,
                            second_student_id=sec_id,
                            similarity_score=best_score,
                            second_score=second_score,
                            score_margin=score_margin,
                            event_status="UNCERTAIN",
                            notes=f"Ambiguous match (margin {score_margin:.4f} < {min_margin:.4f})",
                        )
                        logged_review = True
                    except Exception:
                        pass

                tag = "UNKNOWN / UNCERTAIN"
                sub = f"AMBIGUOUS MATCH (Margin: {score_margin:.2f} < {min_margin:.2f})"
                color = (0, 140, 255)
                eval_status = "UNCERTAIN"

                face_evaluations.append({
                    "face_index": idx,
                    "bbox": bbox,
                    "status": eval_status,
                    "result_code": "PENDING_REVIEW" if (self.session_id and (logged_review or pair_key in self._logged_uncertain_pairs)) else "UNCERTAIN",
                    "verified": False,
                    "student_id": None,
                    "roll_number": "",
                    "name": "Uncertain Match",
                    "department": "N/A",
                    "branch": "N/A",
                    "academic_year": "",
                    "current_year": "",
                    "semester": "",
                    "section": "",
                    "photo_path": "",
                    "timestamp": now_str,
                    "attendance_status": "PENDING_REVIEW" if self.session_id else "UNCERTAIN",
                    "candidate_student_id": cand_id,
                    "second_student_id": sec_id,
                    "score": best_score,
                    "score_margin": score_margin,
                    "is_ambiguous": True,
                    "already_marked": False,
                    "consecutive_count": 0,
                    "consecutive_required": self.consecutive_required,
                    "punctuality": "N/A",
                    "attendance_record": None
                })
            else:
                tag = "UNKNOWN / REJECTED"
                sub = f"Score: {best_score:.2f} < {threshold:.2f}"
                color = (0, 0, 255)
                eval_status = "REJECTED"

                face_evaluations.append({
                    "face_index": idx,
                    "bbox": bbox,
                    "status": eval_status,
                    "result_code": "UNKNOWN",
                    "verified": False,
                    "student_id": None,
                    "roll_number": "",
                    "name": "Unknown",
                    "department": "N/A",
                    "branch": "N/A",
                    "academic_year": "",
                    "current_year": "",
                    "semester": "",
                    "section": "",
                    "photo_path": "",
                    "timestamp": now_str,
                    "attendance_status": "UNKNOWN",
                    "score": best_score,
                    "score_margin": score_margin,
                    "is_ambiguous": False,
                    "already_marked": False,
                    "consecutive_count": 0,
                    "consecutive_required": self.consecutive_required,
                    "punctuality": "N/A",
                    "attendance_record": None
                })

            face_engine.draw_hud(display_frame, bbox, tag, color=color, subtitle=sub)

        for sid in list(self.consecutive_counts.keys()):
            if sid not in seen_students_this_frame:
                self.consecutive_counts[sid] = 0

        self.total_inference_ms += (time.perf_counter() - t0) * 1000.0

        curr_time_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cv2.rectangle(display_frame, (0, 0), (w, 36), (15, 23, 42), -1)
        room_tag = f"ROOM {self.classroom_id} | " if self.classroom_id else ""
        banner_text = f"SMART CLASSROOM | {room_tag}Faces: {len(faces)} | {curr_time_str}"
        cv2.putText(
            display_frame,
            banner_text,
            (12, 24),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.55,
            (255, 255, 255),
            1,
            cv2.LINE_AA
        )

        return display_frame, face_evaluations, newly_recorded


def process_attendance_from_image(
    image_or_path,
    record: bool = True,
    threshold: float = DEFAULT_VERIFICATION_THRESHOLD,
    min_margin: float = DEFAULT_MIN_MARGIN
) -> list:
    """
    Processes all faces detected in an image for 1:N identification and attendance.
    Includes verification threshold and ambiguity margin checks.
    Returns list of results per detected face.
    """
    enrolled_students = load_enrolled_students()
    if not enrolled_students:
        print("[AttendanceRunner] No enrolled students available in database.")
        return []

    if isinstance(image_or_path, str):
        if not os.path.isabs(image_or_path):
            image_or_path = os.path.join(PROJECT_ROOT, image_or_path)
        if not os.path.exists(image_or_path):
            print(f"[AttendanceRunner] Image file not found: {image_or_path}")
            return []
        image = cv2.imread(image_or_path)
        if image is None:
            print(f"[AttendanceRunner] Failed to decode image: {image_or_path}")
            return []
    elif isinstance(image_or_path, np.ndarray):
        image = image_or_path
    else:
        print("[AttendanceRunner] Invalid image format.")
        return []

    try:
        faces = face_engine.detect_faces(image)
    except Exception as exc:
        print(f"[AttendanceRunner] Face detection failed: {exc}")
        return []

    if len(faces) == 0:
        print("[AttendanceRunner] No faces detected in image.")
        return []

    results = []
    print(f"\n[AttendanceRunner] Detected {len(faces)} face(s). Processing identification...")

    for idx, face in enumerate(faces, start=1):
        query_embedding = getattr(face, "embedding", None)
        valid_q, valid_q_emb, _ = face_engine.validate_embedding(query_embedding)
        if not valid_q or valid_q_emb is None:
            continue

        match_info = face_engine.identify_1_to_n(
            query_embedding=valid_q_emb,
            enrolled_students=enrolled_students,
            threshold=threshold,
            min_margin=min_margin
        )

        is_verified = match_info["verified"]
        status_str = match_info["status"]
        best_student = match_info["best_student"]
        best_score = match_info["best_score"]
        score_margin = match_info["score_margin"]
        is_ambiguous = match_info["is_ambiguous"]

        now_time = datetime.now().strftime("%H:%M:%S")
        punctuality_status = classify_punctuality(now_time)

        face_result = {
            "face_index": idx,
            "bbox": face.bbox.tolist() if hasattr(face, "bbox") else [],
            "verified": is_verified,
            "status": status_str,
            "best_score": best_score,
            "score_margin": score_margin,
            "is_ambiguous": is_ambiguous,
            "threshold": threshold,
            "min_margin": min_margin,
            "punctuality": punctuality_status if is_verified else "N/A",
            "student": best_student,
            "attendance_record": None
        }

        if is_verified and best_student:
            s_id = best_student["student_id"]
            s_name = best_student["name"]
            s_dept = best_student["department"]

            print(f"Face {idx}: MATCH -> {s_id} ({s_name}) | Score: {best_score:.4f} (Margin: {score_margin:.4f}) | Punctuality: {punctuality_status}")
            if record:
                rec = record_attendance(
                    student_id=s_id,
                    name=s_name,
                    department=s_dept,
                    similarity_score=best_score,
                    verification_status="VERIFIED"
                )
                face_result["attendance_record"] = rec
        elif is_ambiguous:
            print(f"Face {idx}: UNCERTAIN -> Ambiguous match between top candidates (Margin: {score_margin:.4f} < {min_margin})")
        else:
            print(f"Face {idx}: REJECTED -> Highest score: {best_score:.4f} < {threshold}")

        results.append(face_result)

    return results


def run_live_webcam_attendance(
    camera_index: int = 0,
    threshold: float = DEFAULT_VERIFICATION_THRESHOLD,
    min_margin: float = DEFAULT_MIN_MARGIN,
    consecutive_frames: int = 3
):
    """
    Runs a real-time smart attendance kiosk using OpenCV and standard webcam.
    Displays live bounding boxes, student information, similarity scores,
    and automatic attendance logging with visual feedback.
    Press 'q' or 'ESC' to exit.
    """
    print("\n========================================")
    print("STARTING REAL-TIME SMART ATTENDANCE KIOSK")
    print("========================================")
    print(f"Initializing camera at index {camera_index}... (Press 'q' or 'ESC' to exit)")

    cap = cv2.VideoCapture(camera_index, cv2.CAP_DSHOW) if (os.name == "nt" and hasattr(cv2, "CAP_DSHOW")) else cv2.VideoCapture(camera_index)
    if not cap.isOpened():
        print(f"[ERROR] Could not open webcam at index {camera_index}.")
        print("[ERROR] Please check camera connection and OS camera permissions.")
        return

    tracker = LiveAttendanceTracker(consecutive_required=consecutive_frames)
    print(f"Loaded {len(tracker.enrolled_students)} enrolled student template(s).")

    try:
        while True:
            ret, frame = cap.read()
            if not ret:
                print("[Warning] Failed to grab frame from camera.")
                break

            annotated_frame, face_evals, newly_recorded = tracker.process_frame(
                frame=frame,
                threshold=threshold,
                min_margin=min_margin,
                auto_record=True
            )

            for rec in newly_recorded:
                print(f"[KIOSK] Auto-Recorded: {rec['student_id']} ({rec['name']}) at {rec['time']}")

            cv2.imshow("Face Verification Smart Attendance", annotated_frame)

            key = cv2.waitKey(1) & 0xFF
            if key in [ord('q'), ord('Q'), 27]:
                print("\nExiting Live Attendance...")
                break
    finally:
        cap.release()
        cv2.destroyAllWindows()
        print("[KIOSK] Camera released and windows closed successfully.")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--live":
        run_live_webcam_attendance()
    else:
        test_img = "data/test_images/DS001_verify_02.jpeg"
        print(f"Testing batch attendance from test image: {test_img}")
        res = process_attendance_from_image(test_img)
        print("Attendance processing finished. Faces processed:", len(res))
