"""Everything a performance report needs, loaded once for ALL scored teachers.

Metrics read only from a Context, so each report costs a fixed handful of
grouped queries regardless of how many teachers there are.

Key ideas (see docs/SALARY_SLIP_PERFORMANCE_PLAN.md, section 3):
- A teacher's working days come from their active assigned schools'
  `assigned_days` (same source as the salary slip's Working Days).
- A *class session* is (school, date, class): every class with active onsite
  students meets on every school working day. This is the same rule the
  Lesson Plan wizard uses (it pre-selects all `assigned_days` dates of the
  month for the chosen class).
- Only days up to today count ("last_day").
"""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta

from django.db import connection
from django.db.models import Count, Min, Q
from django.utils import timezone

from students.models import (
    Attendance, CustomUser, LessonPlan, Student, StudentImage, TeacherAttendance, WeeklyCheckIn,
)

ONLINE_SUBTYPE = 'ONLINE'


def daterange(start, end):
    day = start
    while day <= end:
        yield day
        day += timedelta(days=1)


def local_date(dt):
    """Calendar date of an aware datetime in the project time zone."""
    if dt is None:
        return None
    if timezone.is_aware(dt):
        return timezone.localtime(dt).date()
    return dt.date()


@dataclass
class Context:
    start: date
    end: date
    today: date
    now: object
    config: dict
    teachers: list = field(default_factory=list)          # CustomUser rows, scored set
    joining: dict = field(default_factory=dict)           # tid -> date | None
    schools: dict = field(default_factory=dict)           # sid -> School
    teacher_schools: dict = field(default_factory=dict)   # tid -> [sid]
    school_classes: dict = field(default_factory=dict)    # sid -> {class: set(student_id)}
    student_info: dict = field(default_factory=dict)      # student_id -> (sid, class, registered_on)
    attendance: dict = field(default_factory=dict)        # (sid, date, class) -> {tid: {'first': dt, 'topic': bool}}
    plans: dict = field(default_factory=dict)             # (sid, date, class) -> {tid: {'created': dt, 'topic': bool}}
    image_sessions: object = None                         # set((sid, date, class)) or None if unavailable
    teacher_attendance: dict = field(default_factory=dict)  # (tid, date) -> (status, login_time)
    checkins: set = field(default_factory=set)            # (tid, week_start_date)
    notes: list = field(default_factory=list)

    @property
    def last_day(self):
        """Last day that counts: the period end, but never after today."""
        return min(self.end, self.today)

    def first_day_for(self, tid):
        joined = self.joining.get(tid)
        return max(self.start, joined) if joined else self.start

    def school_working_dates(self, sid, first_day, last_day):
        days = set(self.schools[sid].assigned_days or [])
        return [d for d in daterange(first_day, last_day) if d.weekday() in days]

    def class_sessions(self, sid, first_day, last_day):
        """[(date, class)]: every class of school `sid` on every working day between the two days."""
        classes = sorted(self.school_classes.get(sid, {}))
        return [(d, cls) for d in self.school_working_dates(sid, first_day, last_day) for cls in classes]


def build_context(start, end, config, today=None):
    now = timezone.localtime()
    today = today or now.date()
    ctx = Context(start=start, end=end, today=today, now=now, config=config)

    teachers = list(
        CustomUser.objects
        .filter(role='Teacher', is_active=True)
        .select_related('teacher_profile')
        .prefetch_related('assigned_schools')
        .order_by('first_name', 'last_name', 'username')
    )
    ctx.teachers = teachers

    for t in teachers:
        profile = getattr(t, 'teacher_profile', None)
        ctx.joining[t.id] = getattr(profile, 'date_of_joining', None)
        active = [s for s in t.assigned_schools.all() if s.is_active and s.assigned_days]
        ctx.teacher_schools[t.id] = sorted(s.id for s in active)
        for s in active:
            ctx.schools[s.id] = s

    school_ids = list(ctx.schools)
    if not school_ids:
        return ctx

    _load_students(ctx, school_ids)

    last_day = ctx.last_day
    if start <= last_day:
        _load_attendance(ctx, school_ids, start, last_day)
        _load_plans(ctx, school_ids, start, last_day)
        ctx.image_sessions = _load_image_sessions(ctx, start, last_day)
        _load_teacher_attendance(ctx, start, last_day)
        _load_checkins(ctx, start, last_day)
    else:
        ctx.image_sessions = set()

    return ctx


def _load_students(ctx, school_ids):
    rows = (
        Student.objects
        .filter(school_id__in=school_ids, status='Active')
        .exclude(student_subtype=ONLINE_SUBTYPE)
        .values_list('id', 'school_id', 'student_class', 'date_of_registration')
    )
    classes = defaultdict(lambda: defaultdict(set))
    for sid_student, sid, cls, registered in rows:
        classes[sid][cls].add(sid_student)
        ctx.student_info[sid_student] = (sid, cls, registered)
    ctx.school_classes = {sid: dict(v) for sid, v in classes.items()}


def _load_attendance(ctx, school_ids, start, last_day):
    rows = (
        Attendance.objects
        .filter(student__school_id__in=school_ids, session_date__range=(start, last_day))
        .values('student__school_id', 'session_date', 'student__student_class', 'teacher_id')
        .annotate(
            first=Min('created_at'),
            topics=Count('id', filter=Q(achieved_topic__isnull=False) & ~Q(achieved_topic='')),
        )
    )
    for r in rows:
        key = (r['student__school_id'], r['session_date'], r['student__student_class'])
        ctx.attendance.setdefault(key, {})[r['teacher_id']] = {
            'first': r['first'],
            'topic': r['topics'] > 0,
        }


def _load_plans(ctx, school_ids, start, last_day):
    rows = (
        LessonPlan.objects
        .filter(school_id__in=school_ids, session_date__range=(start, last_day))
        .values_list('school_id', 'session_date', 'student_class', 'teacher_id', 'created_at', 'achieved_topic')
    )
    for sid, d, cls, tid, created, topic in rows:
        key = (sid, d, cls)
        existing = ctx.plans.setdefault(key, {}).get(tid)
        has_topic = bool(topic and topic.strip())
        if existing is None or (created and existing['created'] and created < existing['created']):
            ctx.plans[key][tid] = {'created': created, 'topic': has_topic or (existing or {}).get('topic', False)}
        elif has_topic:
            existing['topic'] = True


def _load_image_sessions(ctx, start, last_day):
    """(school, date, class) keys that have at least one progress image.

    Progress images live in Supabase storage as
    `student-images/<student_id>/<YYYY-MM-DD>_<uuid>.<ext>`; on PostgreSQL
    (Supabase) we read `storage.objects` directly in one query. Elsewhere
    (tests, SQLite) fall back to the StudentImage table.
    Returns None if images can't be read (the measure is then dropped).
    """
    pairs = set()
    if connection.vendor == 'postgresql':
        try:
            with connection.cursor() as cur:
                cur.execute(
                    """
                    SELECT split_part(name, '/', 1) AS student_id,
                           substring(split_part(name, '/', 2) from 1 for 10) AS session_date
                    FROM storage.objects
                    WHERE bucket_id = 'student-images'
                      AND substring(split_part(name, '/', 2) from 1 for 10) BETWEEN %s AND %s
                    GROUP BY 1, 2
                    """,
                    [start.isoformat(), last_day.isoformat()],
                )
                for raw_student, raw_date in cur.fetchall():
                    try:
                        pairs.add((int(raw_student), date.fromisoformat(raw_date)))
                    except (TypeError, ValueError):
                        continue
        except Exception:  # storage schema not reachable
            ctx.notes.append('Progress images could not be read from storage; that measure was left out.')
            return None
    else:
        pairs = set(
            StudentImage.objects
            .filter(session_date__range=(start, last_day))
            .values_list('student_id', 'session_date')
            .distinct()
        )

    sessions = set()
    for student_id, d in pairs:
        info = ctx.student_info.get(student_id)
        if info:
            sessions.add((info[0], d, info[1]))
    return sessions


def _load_teacher_attendance(ctx, start, last_day):
    rows = (
        TeacherAttendance.objects
        .filter(teacher_id__in=ctx.joining.keys(), date__range=(start, last_day))
        .values_list('teacher_id', 'date', 'status', 'login_time')
    )
    for tid, d, status, login in rows:
        ctx.teacher_attendance[(tid, d)] = (status, login)


def _load_checkins(ctx, start, last_day):
    first_monday = start - timedelta(days=start.weekday())
    rows = (
        WeeklyCheckIn.objects
        .filter(user_id__in=ctx.joining.keys(), week_start_date__range=(first_monday, last_day))
        .values_list('user_id', 'week_start_date')
    )
    ctx.checkins = set(rows)
