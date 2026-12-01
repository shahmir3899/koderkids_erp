"""compute() — the ranked teacher performance report for a period."""

import calendar
from datetime import date

from .context import build_context
from .defaults import MEASURE_KEYS, MEASURE_LABELS
from .metrics import MEASURE_FUNCTIONS
from .models import PerformanceSettings
from .scoring import band_for, combine, competition_rank, measure_score, quickest_wins


def month_range(month):
    """'YYYY-MM' -> (first day, last day)."""
    year, month_num = (int(x) for x in month.split('-'))
    return date(year, month_num, 1), date(year, month_num, calendar.monthrange(year, month_num)[1])


def compute(start, end, teacher_ids=None, include_missed=True, today=None, config=None):
    """Score every active teacher for [start, end] and rank them.

    Rank is always across all teachers, even when `teacher_ids` limits which
    rows are returned, so a single teacher's position is still true.
    """
    config = config or PerformanceSettings.load().as_dict()
    ctx = build_context(start, end, config, today=today)

    raw = {key: MEASURE_FUNCTIONS[key](ctx) for key in MEASURE_KEYS}
    weights = config['weights']

    rows = []
    overall_by_teacher = {}
    for t in ctx.teachers:
        scores = {key: measure_score(raw[key][t.id].due, raw[key][t.id].credit) for key in MEASURE_KEYS}
        overall, effective = combine(scores, weights)
        overall_by_teacher[t.id] = overall
        band = band_for(overall, config['bands'])

        measures = []
        for key in MEASURE_KEYS:
            result = raw[key][t.id].as_dict()
            if not include_missed:
                result.pop('missed', None)
            score = scores[key]
            measures.append({
                'key': key,
                'label': MEASURE_LABELS[key],
                'weight': weights.get(key, 0),
                'effective_weight': round(effective[key], 2) if effective[key] is not None else None,
                'applicable': effective[key] is not None,
                'score': round(score, 1) if score is not None else None,
                'points': round(score * effective[key] / 100.0, 2) if effective[key] is not None else None,
                **result,
            })

        wins = quickest_wins(scores, effective)
        rows.append({
            'teacher_id': t.id,
            'name': t.get_full_name() or t.username,
            'schools': [ctx.schools[sid].name for sid in ctx.teacher_schools.get(t.id, [])],
            'date_of_joining': ctx.joining.get(t.id).isoformat() if ctx.joining.get(t.id) else None,
            'overall_score': round(overall, 1) if overall is not None else None,
            'band': band['key'] if band else None,
            'band_label': band['label'] if band else None,
            'measures': measures,
            'quickest_wins': [{**w, 'label': MEASURE_LABELS[w['key']]} for w in wins],
        })

    ranks = competition_rank(overall_by_teacher)
    ranked_count = sum(1 for r in ranks.values() if r is not None)
    for row in rows:
        row['rank'] = ranks[row['teacher_id']]
        row['out_of'] = ranked_count

    rows.sort(key=lambda r: (r['rank'] is None, r['rank'] or 0, r['name'].lower()))
    if teacher_ids is not None:
        wanted = {int(t) for t in teacher_ids}
        rows = [r for r in rows if r['teacher_id'] in wanted]

    return {
        'period': {
            'start': start.isoformat(),
            'end': end.isoformat(),
            'last_counted_day': ctx.last_day.isoformat() if start <= ctx.last_day else None,
            'is_complete': end < ctx.today,
        },
        'config': config,
        'out_of': ranked_count,
        'notes': ctx.notes,
        'teachers': rows,
    }
