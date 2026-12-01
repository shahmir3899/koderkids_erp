import logging

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(name='performance.tasks.freeze_due_performance')
def freeze_due_performance():
    """Daily: freeze last month's teacher performance once its report deadline has passed.

    Does nothing on most days (not final yet, or already frozen).
    """
    from performance.models import PerformanceSettings
    from performance.snapshots import freeze_due_month

    if not PerformanceSettings.load().enabled:
        return 'Performance scoring disabled'
    month_start, count = freeze_due_month()
    if count is None:
        return f'{month_start:%Y-%m}: nothing to freeze'
    logger.info('Froze teacher performance for %s: %s teachers', f'{month_start:%Y-%m}', count)
    return f'{month_start:%Y-%m}: froze {count} teachers'
