"""One function per measure. Each returns, for every scored teacher:

    {teacher_id: MeasureResult}

and works only from the Context plus at most one grouped query of its own.

Shared rules (docs/SALARY_SLIP_PERFORMANCE_PLAN.md, section 3):
- done within the deadline = 1.0 credit, done late = 0.5 (LATE_CREDIT);
- an item still inside its deadline and not done is left out ("not yet due");
  done items always count;
- nothing before the teacher's joining date, nothing after today;
- a session recorded only by another teacher of the same school is theirs,
  not this teacher's; an unrecorded session is missed by every teacher
  assigned to that school.
"""

import calendar
from datetime import date, datetime, timedelta

from django.db.models import Q
from django.utils import timezone

from reports.models import StudentReportGenerationEvent
from tasks.models import Task

from .context import local_date
from .defaults import LATE_CREDIT, MISSED_LIMIT


class MeasureResult:
    __slots__ = ('due', 'on_time', 'late', '_missing', '_late_items', 'missed_total', 'note')

    def __init__(self):
        self.due = 0
        self.on_time = 0
        self.late = 0
        self._missing = []
        self._late_items = []
        self.missed_total = 0
        self.note = ''

    @property
    def missed(self):
        """Missing items first (most actionable), then late ones, capped."""
        return (self._missing + self._late_items)[:MISSED_LIMIT]

    @property
    def done(self):
        return self.on_time + self.late

    @property
    def credit(self):
        return self.on_time + LATE_CREDIT * self.late

    def hit(self, on_time=True, item=None):
        """Record a done item (and keep late ones in the missed list as 'late')."""
        self.due += 1
        if on_time:
            self.on_time += 1
        else:
            self.late += 1
            self._keep(item, 'late')

    def miss(self, item=None):
        self.due += 1
        self._keep(item, 'missing')

    def _keep(self, item, status):
        self.missed_total += 1
        bucket = self._missing if status == 'missing' else self._late_items
        if item is not None and len(bucket) < MISSED_LIMIT:
            bucket.append({**item, 'status': status})

    def as_dict(self):
        return {
            'due': self.due,
            'done': self.done,
            'on_time': self.on_time,
            'late': self.late,
            'credit': round(self.credit, 2),
            'missed': self.missed,
            'missed_total': self.missed_total,
            'note': self.note,
        }


def _results(ctx):
    return {t.id: MeasureResult() for t in ctx.teachers}


def _session_item(ctx, sid, d, cls):
    return {'date': d.isoformat(), 'school': ctx.schools[sid].name, 'class': cls}


def _owned_sessions(ctx, tid):
    """(sid, date, class) sessions that are this teacher's responsibility."""
    first_day = ctx.first_day_for(tid)
    last_day = ctx.last_day
    if first_day > last_day:
        return
    for sid in ctx.teacher_schools.get(tid, []):
        for d, cls in ctx.class_sessions(sid, first_day, last_day):
            key = (sid, d, cls)
            recorders = set(ctx.attendance.get(key, {})) | set(ctx.plans.get(key, {}))
            if recorders and tid not in recorders:
                continue  # another teacher of this school owns it
            yield key


def _held_sessions(ctx, tid):
    """Sessions where this teacher marked attendance (the class was actually held by them)."""
    for key in _owned_sessions(ctx, tid):
        if tid in ctx.attendance.get(key, {}):
            yield key


# ============================================
# 1. Own attendance (geo check-in)
# ============================================

def own_attendance(ctx):
    out = _results(ctx)
    grace = timedelta(minutes=int(ctx.config.get('attendance_grace_minutes', 15)))
    for t in ctx.teachers:
        r = out[t.id]
        first_day, last_day = ctx.first_day_for(t.id), ctx.last_day
        if first_day > last_day:
            continue
        # date -> schools working that day
        working = {}
        for sid in ctx.teacher_schools.get(t.id, []):
            for d in ctx.school_working_dates(sid, first_day, last_day):
                working.setdefault(d, []).append(ctx.schools[sid])
        for d in sorted(working):
            record = ctx.teacher_attendance.get((t.id, d))
            item = {'date': d.isoformat(), 'school': ', '.join(s.name for s in working[d])}
            if record is None:
                if d == ctx.today:
                    continue  # still today: not yet due
                r.miss(item)
                continue
            status, login = record
            if status != 'present':
                r.hit(on_time=False, item={**item, 'detail': status.replace('_', ' ')})
                continue
            starts = [s.start_time for s in working[d] if s.start_time]
            if starts and login:
                cutoff = timezone.make_aware(datetime.combine(d, min(starts))) + grace
                if timezone.localtime(login) > cutoff:
                    r.hit(on_time=False, item={**item, 'detail': f'checked in {timezone.localtime(login):%H:%M}'})
                    continue
            r.hit(on_time=True)
    return out


# ============================================
# 2. Lesson plans
# ============================================

def lesson_plans(ctx):
    out = _results(ctx)
    for t in ctx.teachers:
        r = out[t.id]
        for key in _owned_sessions(ctx, t.id):
            sid, d, cls = key
            plan = ctx.plans.get(key, {}).get(t.id)
            item = _session_item(ctx, sid, d, cls)
            if plan is None:
                if d == ctx.today:
                    continue
                r.miss(item)
            else:
                created = local_date(plan['created'])
                r.hit(on_time=created is None or created <= d, item=item)
    return out


# ============================================
# 3. Student attendance marked
# ============================================

def attendance_marked(ctx):
    out = _results(ctx)
    for t in ctx.teachers:
        r = out[t.id]
        for key in _owned_sessions(ctx, t.id):
            sid, d, cls = key
            mark = ctx.attendance.get(key, {}).get(t.id)
            item = _session_item(ctx, sid, d, cls)
            if mark is None:
                if d == ctx.today:
                    continue
                r.miss(item)
            else:
                first = local_date(mark['first'])
                r.hit(on_time=first is None or first <= d, item=item)
    return out


# ============================================
# 4. Topic achieved recorded
# ============================================

def topic_achieved(ctx):
    out = _results(ctx)
    for t in ctx.teachers:
        r = out[t.id]
        for key in _held_sessions(ctx, t.id):
            sid, d, cls = key
            mark = ctx.attendance[key][t.id]
            plan = ctx.plans.get(key, {}).get(t.id)
            if mark['topic'] or (plan and plan['topic']):
                r.hit(on_time=True)
            elif d == ctx.today:
                continue  # may still be filled in today
            else:
                r.miss(_session_item(ctx, sid, d, cls))
    return out


# ============================================
# 5. Progress images
# ============================================

def progress_images(ctx):
    out = _results(ctx)
    if ctx.image_sessions is None:
        for r in out.values():
            r.note = 'Images could not be read'
        return out
    for t in ctx.teachers:
        r = out[t.id]
        for key in _held_sessions(ctx, t.id):
            sid, d, cls = key
            if key in ctx.image_sessions:
                r.hit(on_time=True)
            elif d == ctx.today:
                continue
            else:
                r.miss(_session_item(ctx, sid, d, cls))
    return out


# ============================================
# 6. Monthly student reports
# ============================================

def _months_ending_in(start, end):
    """(month_start, month_end) for every calendar month whose last day is in [start, end]."""
    months = []
    cursor = date(start.year, start.month, 1)
    while cursor <= end:
        last = date(cursor.year, cursor.month, calendar.monthrange(cursor.year, cursor.month)[1])
        if start <= last <= end:
            months.append((cursor, last))
        cursor = last + timedelta(days=1)
    return months


def student_reports(ctx):
    out = _results(ctx)
    months = _months_ending_in(ctx.start, ctx.end)
    if not months or not ctx.student_info:
        return out
    deadline_days = int(ctx.config.get('report_deadline_days', 10))

    for month_start, month_end in months:
        deadline = month_end + timedelta(days=deadline_days)
        # Once the month has ended every student's report for it is due (a
        # salary slip for that month counts them all). The deadline only
        # decides full vs half credit. While the month is still running,
        # missing reports aren't counted yet.
        pending = ctx.today <= month_end
        month_key = month_start.strftime('%Y-%m')

        events = (
            StudentReportGenerationEvent.objects
            .filter(student_id__in=ctx.student_info.keys())
            .filter(
                Q(period_month=month_key)
                | Q(period_start__lte=month_end, period_end__gte=month_start)
            )
            .values_list('student_id', 'generated_by_id', 'generated_at')
        )
        by_student = {}   # student -> {generator: earliest generated_at}
        for student_id, gen_id, gen_at in events:
            gens = by_student.setdefault(student_id, {})
            if gen_id not in gens or (gen_at and gens[gen_id] and gen_at < gens[gen_id]):
                gens[gen_id] = gen_at

        for t in ctx.teachers:
            joined = ctx.joining.get(t.id)
            if joined and joined > month_end:
                continue
            r = out[t.id]
            for sid in ctx.teacher_schools.get(t.id, []):
                for cls, students in ctx.school_classes.get(sid, {}).items():
                    for student_id in students:
                        registered = ctx.student_info[student_id][2]
                        if registered and registered > month_end:
                            continue
                        gens = by_student.get(student_id, {})
                        item = {'month': month_key, 'school': ctx.schools[sid].name, 'class': cls,
                                'student_id': student_id}
                        if t.id in gens:
                            generated = local_date(gens[t.id])
                            r.hit(on_time=generated is None or generated <= deadline, item=item)
                        elif gens:
                            continue  # another teacher generated it
                        elif pending:
                            continue  # month still running
                        else:
                            r.miss(item)
    return out


# ============================================
# 7. Tasks
# ============================================

def tasks(ctx):
    out = _results(ctx)
    if ctx.start > ctx.end:
        return out
    rows = (
        Task.objects
        .filter(assigned_to_id__in=out.keys(), due_date__isnull=False)
        .filter(due_date__date__range=(ctx.start, ctx.end))
        .values_list('assigned_to_id', 'id', 'title', 'status', 'due_date', 'completed_date')
    )
    for tid, task_id, title, status, due_at, completed_at in rows:
        r = out[tid]
        item = {'date': local_date(due_at).isoformat(), 'task_id': task_id, 'title': title}
        if status == 'completed' or completed_at:
            r.hit(on_time=completed_at is None or completed_at <= due_at, item=item)
        elif due_at > ctx.now:
            continue  # not yet due
        else:
            r.miss(item)
    return out


# ============================================
# 8. Weekly check-in
# ============================================

def weekly_checkin(ctx):
    out = _results(ctx)
    last_day = ctx.last_day
    for t in ctx.teachers:
        r = out[t.id]
        if not ctx.teacher_schools.get(t.id):
            continue
        first_day = ctx.first_day_for(t.id)
        monday = first_day + timedelta(days=(7 - first_day.weekday()) % 7)
        while monday <= last_day:
            done = (t.id, monday) in ctx.checkins
            if done:
                r.hit(on_time=True)
            elif monday + timedelta(days=6) >= ctx.today:
                pass  # current week: still possible
            else:
                r.miss({'week_start': monday.isoformat()})
            monday += timedelta(days=7)
    return out


MEASURE_FUNCTIONS = {
    'own_attendance': own_attendance,
    'lesson_plans': lesson_plans,
    'attendance_marked': attendance_marked,
    'topic_achieved': topic_achieved,
    'progress_images': progress_images,
    'student_reports': student_reports,
    'tasks': tasks,
    'weekly_checkin': weekly_checkin,
}
