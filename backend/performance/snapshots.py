"""Frozen monthly results.

Assignments (which schools a teacher has, which students are active) keep no
history, so a past month computed live would drift after reassignments.
Once a month is final it is frozen into PerformanceSnapshot rows and read back
from there.

A month is final when its student-report deadline has passed
(month end + report_deadline_days); before that, reports are still
"not yet due" and freezing would lock that in.
"""

import calendar
from datetime import date, timedelta

from django.db import transaction
from django.utils import timezone

from .models import PerformanceSettings, PerformanceSnapshot
from .service import compute


def month_bounds(month_start):
    last = calendar.monthrange(month_start.year, month_start.month)[1]
    return date(month_start.year, month_start.month, 1), date(month_start.year, month_start.month, last)


def previous_month(today=None):
    today = today or timezone.localdate()
    first_this = date(today.year, today.month, 1)
    return month_bounds(first_this - timedelta(days=1))[0]


def is_whole_month(start, end):
    return start.day == 1 and month_bounds(start) == (start, end)


def final_after(month_start, config=None):
    """First day on which `month_start`'s month can be frozen."""
    config = config or PerformanceSettings.load().as_dict()
    return month_bounds(month_start)[1] + timedelta(days=int(config['report_deadline_days']) + 1)


def is_frozen(month_start):
    start, end = month_bounds(month_start)
    return PerformanceSnapshot.objects.filter(period_start=start, period_end=end).exists()


@transaction.atomic
def freeze_month(month_start, today=None):
    """Compute the month and store one snapshot per teacher (replaces an earlier freeze).

    Returns the number of snapshots written.
    """
    start, end = month_bounds(month_start)
    config = PerformanceSettings.load().as_dict()
    report = compute(start, end, config=config, today=today)

    PerformanceSnapshot.objects.filter(period_start=start, period_end=end).delete()
    PerformanceSnapshot.objects.bulk_create([
        PerformanceSnapshot(
            teacher_id=row['teacher_id'],
            period_start=start,
            period_end=end,
            overall_score=row['overall_score'],
            band=row['band'] or '',
            rank=row['rank'],
            out_of=row['out_of'] or 0,
            breakdown=row,
            config_used=config,
        )
        for row in report['teachers']
    ])
    return len(report['teachers'])


def freeze_due_month(today=None):
    """Freeze last month if its deadline has passed and it isn't frozen yet.

    Safe to run every day (the scheduled task does). Returns (month_start, count)
    or (month_start, None) if nothing was done.
    """
    today = today or timezone.localdate()
    month_start = previous_month(today)
    if today < final_after(month_start) or is_frozen(month_start):
        return month_start, None
    return month_start, freeze_month(month_start, today=today)


def _frozen_report(start, end):
    snapshots = list(
        PerformanceSnapshot.objects.filter(period_start=start, period_end=end).order_by('id')
    )
    if not snapshots:
        return None
    rows = [dict(s.breakdown) for s in snapshots]
    rows.sort(key=lambda r: (r.get('rank') is None, r.get('rank') or 0, (r.get('name') or '').lower()))
    frozen_at = max(s.computed_at for s in snapshots)
    return {
        'period': {
            'start': start.isoformat(),
            'end': end.isoformat(),
            'last_counted_day': end.isoformat(),
            'is_complete': True,
            'frozen_at': timezone.localtime(frozen_at).isoformat(),
        },
        'config': snapshots[0].config_used,
        'out_of': snapshots[0].out_of,
        'notes': [],
        'teachers': rows,
    }


def report_for(start, end, teacher_ids=None, include_missed=True):
    """The report for a period: frozen if it is a whole, frozen month, otherwise live."""
    report = _frozen_report(start, end) if is_whole_month(start, end) else None
    if report is None:
        report = compute(start, end, teacher_ids=teacher_ids, include_missed=include_missed)
        report['period']['frozen_at'] = None
        return report

    if teacher_ids is not None:
        wanted = {int(t) for t in teacher_ids}
        report['teachers'] = [r for r in report['teachers'] if r['teacher_id'] in wanted]
    if not include_missed:
        for row in report['teachers']:
            row['measures'] = [{k: v for k, v in m.items() if k != 'missed'} for m in row['measures']]
    # Settings shown to teachers (rank visibility) follow the current settings.
    report['config'] = {**report['config'],
                        'show_rank_to_teachers': PerformanceSettings.load().show_rank_to_teachers}
    return report
