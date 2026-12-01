import os
from celery import Celery
from celery.schedules import crontab

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'school_management.settings')

app = Celery('school_management')
app.config_from_object('django.conf:settings', namespace='CELERY')
app.autodiscover_tasks()

# Beat schedule — periodic tasks
app.conf.beat_schedule = {
    'send-monthly-report-reminder': {
        'task': 'employees.tasks.send_monthly_report_reminder',
        'schedule': crontab(day_of_month=28, hour=9, minute=0),
    },
    'generate-monthly-narratives': {
        'task': 'reports.tasks.generate_monthly_narratives',
        'schedule': crontab(day_of_month=28, hour=9, minute=30),
    },
    'send-aging-lead-alerts': {
        'task': 'employees.email_tasks.send_aging_alerts_task',
        'schedule': crontab(hour=9, minute=0),  # Daily at 9 AM
    },
    'aigala-auto-transition-statuses': {
        'task': 'aigala.tasks.auto_transition_galleries_task',
        'schedule': crontab(minute=0),  # Hourly
    },
    'freeze-teacher-performance': {
        'task': 'performance.tasks.freeze_due_performance',
        # Daily; freezes last month once its report deadline has passed (normally the 11th)
        'schedule': crontab(hour=3, minute=15),
    },
    'purge-old-report-generation-events': {
        'task': 'reports.tasks.purge_old_student_report_generation_events',
        'schedule': crontab(hour=2, minute=30),  # Daily at 2:30 AM
    },
}
