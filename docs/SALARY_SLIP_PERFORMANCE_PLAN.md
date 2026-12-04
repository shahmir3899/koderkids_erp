# Salary Slip Improvements + Teacher Performance Score — Plan

Status: ALL 4 PHASES DONE 2026-12-01, not yet committed.
- Phase 3 = admin `/performance` page (ranking + settings), teacher `/my-performance` page,
  Performance section on the salary slip (teachers only, on screen only).
- Phase 4 = monthly freeze (`performance/snapshots.py`, `freeze_performance` command, daily Celery
  beat task `freeze-teacher-performance` at 03:15 that freezes last month once its report deadline
  has passed, normally the 11th); `SalarySlip.performance_snapshot` saved server-side and shown in the
  slip View window; old `TeacherEvaluationScore` endpoints, page, service, menu item and scoring
  logic removed. `/monitoring/evaluations` redirects to the new pages.
- The old `employees_teacherevaluationscore` table is KEPT on purpose (5 rows, Feb + Apr 2026; user
  chose not to drop it). The model class stays only so no migration drops it.
- Live database (approved by the user 2026-12-01): migrations `performance.0001` (2 new tables) and
  `employees.0010` (new `performance_snapshot` column) are ALREADY applied, so deploy has no pending
  migrations from this work.
- Not done: teachers get no in-app message when a month is frozen; the BDM proforma model/endpoints
  (old "attitude" source, no screen uses them) were left as they are.

Phase 2 changes vs the plan, found from live data (Oct 2026):
- Class sessions follow the Lesson Plan wizard's rule (decided 2026-12-01): every class with active
  onsite students is due on every date of the school's `assigned_days`. (A learned per-class
  timetable was tried and dropped.)
- Progress images are not in the `StudentImage` table (empty); they live in Supabase storage
  `student-images/<student_id>/<date>_<uuid>`. Read with one SQL query on `storage.objects`.
- Monthly reports for month M are due `report_deadline_days` (10) after M ends; before that they are
  "not yet due" unless done. Students registered after M are not due.
- No school has `start_time` set, so check-in lateness by time is inactive until it is.
- Weekly check-in is student-only, so its default weight is 0 (decided 2026-12-01). Weights are now
  relative (any non-negative numbers, at least one > 0) and scaled to 100.
- Own attendance (geo check-in) is skipped: default weight 0 because the geofence isn't working
  (every check-in since Aug 2026 is out_of_range / location_unavailable, 10-13 km away). It is still
  computed, so it can be switched back on in settings once fixed (decided 2026-12-01).
  With both check-ins off, the remaining default weights (75 points) scale to 100.
Weights approved 2026-12-01.

Phase 1 note: the next-month default uses the latest slip's **start** month, not its end date, because
some saved slips run e.g. Feb 1 - Mar 2 (February's slip) and an end-date rule would skip March.

Decisions already taken:
- Month picker on the salary slip; default = month after the **selected employee's** latest slip.
- History gets a **View** button that opens a read-only **modal**.
- Performance is scored for **Teachers only**.
- Performance never changes pay. (Originally on-screen only; on 2026-12-01 the user asked for it on
  the salary slip PDF too — a PERFORMANCE section after Monitoring Visits, with progress bars.)
- Position ("1st of 5") is HIDDEN on slips (screen + PDF) and on My Performance since 2026-12-02: slips
  saved before a month is final each captured the live ranking at save time, so two slips both said
  "1st". Only the admin ranking list shows positions. Revisit once slips use frozen months.
- Monitoring visits stay a **separate** section; performance is a new, additional section.
- The old `TeacherEvaluationScore` (30/30/20/20 formula) is **replaced**.
- All three parts are planned together and built in the phases at the end.

Design follows `D:\personal\EducationAI\docs\TEACHER_PERFORMANCE_REFERENCE.md`.

---

## Part 1 — Month filter

**Frontend (`useSalarySlip.js`, `SalarySlip.js`)**
- Replace From/Till inputs with one `<input type="month">` (`YYYY-MM`). `fromDate` / `tillDate` are derived
  (1st → last day). Payment date stays editable.
- Default month when an employee is selected:
  `latest slip for that employee (by till_date) + 1 month`; if the employee has no slip, current month.
  Before an employee is selected the picker shows the current month.
- If the chosen month already has a slip for that employee, show a banner: "A slip for Nov 2026 already
  exists — View / Load". The existing Update / Create-copy dialog stays as is.
- Advanced: a small "Custom dates" toggle keeps the old From/Till inputs for part-month slips (joining or
  leaving mid-month). Off by default.

**Backend**
- `GET /api/employees/salary-slips/next-month/?teacher_id=` → `{ "month": "2026-12", "last_slip_month": "2026-11" }`.
  (Could be done client-side from history, but history is a list of all slips; an endpoint keeps it exact.)
- History list gains `?teacher_id=` and `?month=` filters (the hook already passes `filters`).

## Part 2 — View button

- History row actions become **View · Load · Delete**.
- View opens `SalarySlipViewModal`: fetches the slip by id, renders `SalarySlipPreview` from the slip's own
  snapshots (earnings, deductions, working days, monitoring, performance), plus **Download PDF** and Close.
  It does **not** touch the edit form (unlike Load).
- Self-service "My Salary Slips" uses the same modal (today its "Download" button secretly loads the
  slip into hidden form state).
- PDF generation is refactored so it can take a slip object, not only the form state.

## Part 3 — Teacher performance score

### 3.1 Rules (copied from the reference)
1. Each measure = `credit ÷ due` × 100, capped at 100. Never raw counts.
2. Nothing due on a measure → measure dropped, other weights rescaled to 100.
3. Only days up to today count; nothing before date of joining.
4. Working days = the teacher's active assigned schools' `assigned_days` (same source as the salary slip's
   Working Days section, so both always agree).
5. On time = 1.0, late = 0.5.
6. Count targets are capped so extra records don't inflate the score.
7. Outcomes the teacher doesn't control are shown as information, never scored.

### 3.2 Unit of work: the "class session"
Most measures are counted per **class session** = (school, class, date) on a working day of that school,
where *class* = each distinct `student_class` that has active students in that school.
If a school has two teachers assigned, the session belongs to whoever recorded it; unrecorded sessions are
due from all assigned teachers (see open question Q2).

### 3.3 Measures and weights (proposal)

| # | Measure | Due | Done / credit | Weight |
|---|---|---|---|---|
| 1 | **Own attendance** (`TeacherAttendance`) | working days | present & checked in by school start + 15 min = 1.0; later same day, out of range or location unavailable = 0.5; no check-in = 0 | **20** |
| 2 | **Lesson plans** (`LessonPlan`) | class sessions | plan exists for (date, class, school); created on/before the session date = 1.0, after = 0.5 | **20** |
| 3 | **Student attendance marked** (`Attendance`) | class sessions | attendance rows exist for that class & date; created the same day = 1.0, a later day = 0.5 | **20** |
| 4 | **Topic achieved recorded** (`achieved_topic`) | sessions where attendance was marked | achieved topic filled | **10** |
| 5 | **Progress images** (`StudentImage`) | sessions where attendance was marked | ≥1 image for a student of that class on that date | **10** |
| 6 | **Monthly student reports** (`StudentReportGenerationEvent`) | active students in assigned schools (once per month) | students with a report generated for that month by this teacher, capped at due | **10** |
| 7 | **Tasks** (`Task`) | tasks assigned to them with due date in the period | completed by due date = 1.0, completed late = 0.5 | **5** |
| 8 | **Weekly check-in** (`WeeklyCheckIn`) | weeks (Mon) in the period up to today | weeks checked in | **5** |
| | | | **Total** | **100** |

**Information only (not scored):** monitoring visit average (stays its own section), number of classes &
students, days marked absent on the salary slip.

**Bands:** 90+ Excellent · 75+ Good · 60+ Fair · below 60 Needs attention.

### 3.4 Worked example (one teacher, November)
School works Mon/Wed/Fri → 12 working days; 3 classes → 36 class sessions.

| Measure | Due | Credit | Score | Weight | Points |
|---|---|---|---|---|---|
| Own attendance | 12 | 10 on time + 1 late = 10.5 | 87.5 | 20 | 17.5 |
| Lesson plans | 36 | 30 on time + 4 late = 32 | 88.9 | 20 | 17.8 |
| Attendance marked | 36 | 33 same day + 2 later = 34 | 94.4 | 20 | 18.9 |
| Topic achieved | 35 | 28 | 80.0 | 10 | 8.0 |
| Progress images | 35 | 21 | 60.0 | 10 | 6.0 |
| Monthly reports | 80 students | 72 | 90.0 | 10 | 9.0 |
| Tasks | 0 due | — | dropped | (5) | — |
| Weekly check-in | 4 | 3 | 75.0 | 5 | 3.75 |

Tasks dropped → applicable weights total 95 → each rescaled ×100/95.
Overall = (17.5+17.8+18.9+8.0+6.0+9.0+3.75) × 100/95 = **85.2 → Good**.
Quickest wins: progress images (−4.2), topic achieved (−2.1), own attendance (−2.6).

### 3.5 Backend
New app `backend/performance/` (framework-light, ported from EducationAI):
```
periods.py    working days per teacher/school from assigned_days, joining date, "up to today"
metrics.py    one function per measure; grouped queries for ALL teachers at once (no per-teacher loops)
              -> {teacher_id: {due, done, credit, missed: [≤30 items]}}
scoring.py    measure score, rescaling, overall, band, competition rank, quickest wins
service.py    compute(start, end, teacher_ids=None) -> ranked report
snapshots.py  freeze_month(), report_for() (snapshot if month is past & frozen, else live)
explain.py    info-button text built from current config
models.py     PerformanceConfig (weights, cut-off grace, bands, show_rank), PerformanceSnapshot
```
Endpoints (`/api/performance/`):
| Method | URL | Who |
|---|---|---|
| GET | `?month=YYYY-MM` | Admin — ranked list |
| GET | `<teacher_id>/?month=` | Admin — breakdown + missed items |
| GET | `my/?month=` | Teacher — own breakdown (+ rank if allowed) |
| GET/PUT | `config/` | Admin — weights must total 100 |
| GET | `explainer/` | Any staff |

Monthly freeze: management command `freeze_performance --month YYYY-MM` (+ scheduled on the 1st if the
existing task runner in `employees/tasks.py` is usable).

Salary slip integration: new `performance_snapshot` JSON field on `SalarySlip`, filled server-side at
save (like `monitoring_visits_snapshot`). Shown on screen, in the View modal, and printed on the PDF
(changed 2026-12-01 at the user's request; originally on-screen only).

### 3.6 Frontend
- Salary slip page: new collapsible **📈 Performance** section (score, band pill, per-measure bars,
  quickest wins, info button) under Monitoring.
- New page **Teacher Performance** (Admin): month picker, ranked table, click → detail with missed items;
  Settings tab for weights/bands.
- Teacher: "My Performance" card/page.
- Replaces `EvaluationHistoryPage` + `employeeEvaluationService.js` (menu item "monitoring-evaluations"
  is re-pointed if that page only shows the old score).

### 3.7 Removing the old score
- Delete `TeacherEvaluationScore`, its 4 endpoints (`teacher-evaluation/*`, `my-evaluation/`),
  admin registration, tests; migration drops the table. Check `BDMVisitProforma` is still needed by
  anything else before touching it (it fed the old "attitude" component).

## Phases
1. **Salary slip UX** — month picker + next-month endpoint + View modal. Tests for next-month logic.
2. **Performance backend** — config/snapshot models, periods, 8 metrics, scoring, endpoints, tests per
   measure (holiday excluded, late = half, dropped measure rescales, cap, joining date, teacher can't read
   another's report). Hand-check 2 real teachers.
3. **Performance UI** — salary slip section, admin page, teacher page, info button.
4. **Freeze + cleanup** — monthly snapshot command, slip `performance_snapshot`, remove old score.

## Open questions
- ~~Q1. Weights in 3.3 OK?~~ Approved 2026-12-01.
- ~~Q2. Schools with more than one teacher: who owns a session nobody recorded?~~ Decided: counts against
  every assigned teacher; a recorded session is credited to whoever recorded it.
- ~~Q3. No holiday calendar or leave model exists.~~ Decided: every working day counts. Not present on a
  working day = absent = missed. No leave or holiday exclusion.
- ~~Q3b. Progress images have no uploader.~~ Decided: any progress image for a student of the teacher's
  assigned school (that class, that day) counts for the teacher. No schema change.
- Q4. Attendance on-time cut-off: school `start_time` + 15 min OK?
- Q5. Confirm: performance on screen only, not on the printed PDF.
