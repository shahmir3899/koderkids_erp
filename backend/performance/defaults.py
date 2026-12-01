"""Default settings and measure catalogue for teacher performance scoring.

See docs/SALARY_SLIP_PERFORMANCE_PLAN.md (section 3) for the rules.
"""

# Order here is the display order everywhere (API, UI, PDF).
MEASURES = [
    ('own_attendance', 'Own attendance'),
    ('lesson_plans', 'Lesson plans'),
    ('attendance_marked', 'Student attendance marked'),
    ('topic_achieved', 'Topic achieved recorded'),
    ('progress_images', 'Progress images'),
    ('student_reports', 'Monthly student reports'),
    ('tasks', 'Tasks'),
    ('weekly_checkin', 'Weekly check-in'),
]
MEASURE_KEYS = [key for key, _ in MEASURES]
MEASURE_LABELS = dict(MEASURES)

DEFAULT_WEIGHTS = {
    # Geo check-in is off by default: the geofence isn't working reliably
    # (every check-in since Aug 2026 is out of range / no location). Decided
    # 2026-12-01; turn back on in settings once it works.
    'own_attendance': 0,
    'lesson_plans': 20,
    'attendance_marked': 20,
    'topic_achieved': 10,
    'progress_images': 10,
    'student_reports': 10,
    'tasks': 5,
    # Weekly check-in is a student feature; teachers can't check in yet, so it
    # is off by default (decided 2026-12-01). Weights are relative and scaled
    # to 100, so the other 95 points become 100.
    'weekly_checkin': 0,
}

# Highest band whose min <= score wins. One band must start at 0.
DEFAULT_BANDS = [
    {'key': 'excellent', 'label': 'Excellent', 'min': 90},
    {'key': 'good', 'label': 'Good', 'min': 75},
    {'key': 'fair', 'label': 'Fair', 'min': 60},
    {'key': 'needs_attention', 'label': 'Needs attention', 'min': 0},
]

# Minutes after a school's start_time a check-in still counts as on time.
DEFAULT_ATTENDANCE_GRACE_MINUTES = 15
# Days after a month ends that its student reports are still "not yet due".
DEFAULT_REPORT_DEADLINE_DAYS = 10

# Credit for a done-but-late item.
LATE_CREDIT = 0.5
# Max missed items kept per measure (keeps responses small).
MISSED_LIMIT = 30
