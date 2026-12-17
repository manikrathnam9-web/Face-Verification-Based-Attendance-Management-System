# Classroom Attendance Workflow

## End-to-End Automated Lifecycle
1. **Academic Setup (Admin)**: Create Departments, Branches, Academic Years, Semesters, Sections, Subjects, Faculty profiles (linked to `faculty` usernames), Classrooms, Authorized Cameras, and conflict-checked Timetable slots.
2. **Student Enrollment (Admin)**: Register student details (unique `student_id`, unique `roll_number`, academic cohort, college email), acknowledge notice/consent, capture primary + optional extra portrait angles, verify duplicate-face safety, and persist `512`-D `.npy` embedding.
3. **Start Attendance Session (Faculty / Admin)**: Faculty opens **Live Attendance & Verification -> Classroom Session & Multi-Face Camera**, selects assigned Classroom/Subject or Today's Timetable slot, and clicks **Start Attendance Session** (conflicts prevented via `uq_active_classroom_session`).
4. **Multi-Face Classroom Processing**:
   - Background `ClassroomCameraWorker` samples authorized camera frames.
   - `LiveAttendanceTracker` detects all visible faces simultaneously and evaluates each independently against **only the eligible enrolled cohort** (`branch`, `current_year`, `semester`, `section`).
   - After `N` consecutive consistent matches (`t >= 0.58`, `margin >= 0.05`), attendance (`PRESENT` or `LATE`) is committed once per `(student_id, session_id)`.
   - Ambiguous detections (`margin < 0.05`) are never marked automatically; they are persisted to `recognition_events` (`UNCERTAIN`, `PENDING`) for faculty inspection.
5. **Faculty Review & Audited Manual Correction**:
   - Faculty approves (`MANUALLY_VERIFIED`) or dismisses uncertain detections and may manually adjust any student's attendance with a **mandatory audit reason** recorded in `attendance_corrections`.
6. **Close Session & Finalize Absentees**:
   - While `ACTIVE`, unrecognized students remain unmarked (`absent_count = 0`).
   - Clicking **Close Session & Finalize Absentees** marks remaining unmarked cohort students as `ABSENT` atomically and unlocks the classroom for subsequent periods on the same day.
7. **Portals & Reports**:
   - Students inspect their scoped subject-wise attendance % and history; Faculty/Admin inspect session summaries and export sanitized CSV reports.
