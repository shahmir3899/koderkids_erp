"""Info-button text, built from the live settings so the numbers are always true."""

from .defaults import LATE_CREDIT, MEASURE_KEYS, MEASURE_LABELS
from .scoring import normalised_weights


def _measure_text(key, config):
    grace = config['attendance_grace_minutes']
    deadline = config['report_deadline_days']
    late = f'{int(LATE_CREDIT * 100)}%'
    return {
        'own_attendance': (
            f'Check in (geo attendance) on every working day of your schools. Within {grace} minutes of the '
            f'school start time earns full credit; later, out of range or without location earns {late}.'
        ),
        'lesson_plans': (
            'One lesson plan for every class session you are responsible for, made on or before the class '
            f'date. A plan made after the class earns {late}.'
        ),
        'attendance_marked': (
            'Mark student attendance for every class session, on the day of the class. Marking it on a later '
            f'day earns {late}.'
        ),
        'topic_achieved': 'For every class you held, record the topic achieved.',
        'progress_images': 'For every class you held, upload at least one student progress image.',
        'student_reports': (
            f"Every active student's monthly report is due once the month ends. Made within {deadline} days "
            f'after the month ends earns full credit; later earns {late}. A report someone else generated '
            'is not counted against you.'
        ),
        'tasks': f'Complete tasks assigned to you by their due date. Late completion earns {late}.',
        'weekly_checkin': 'Check in once every week.',
    }[key]


GENERAL_RULES = [
    'Every measure is done ÷ due, so teachers with more or fewer classes are compared fairly.',
    'If nothing was due on a measure, it is left out and the other weights are scaled up to total 100.',
    'Only days up to today count, and nothing before your joining date.',
    "Working days come from your schools' class days (the same days the lesson plan wizard picks). "
    'Every class counts on every working day.',
    'A class session nobody recorded counts as missed for every teacher of that school; one recorded '
    'by another teacher is theirs.',
    'Anything still inside its deadline and not done yet is left out. Done items always count.',
    'Monitoring visit ratings are shown separately and do not change this score.',
]


def build_explainer(config):
    weights = normalised_weights(config['weights'])
    return {
        'measures': [
            {
                'key': key,
                'label': MEASURE_LABELS[key],
                'weight': round(weights.get(key, 0), 1),
                'text': _measure_text(key, config),
            }
            for key in MEASURE_KEYS
            if weights.get(key, 0) > 0
        ],
        'bands': config['bands'],
        'rules': GENERAL_RULES,
    }
