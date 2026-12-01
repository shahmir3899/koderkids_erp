"""Freeze a month's teacher performance into snapshots.

    python manage.py freeze_performance                # last month, only if its deadline has passed
    python manage.py freeze_performance --month 2026-10
    python manage.py freeze_performance --month 2026-10 --force   # re-freeze / before the deadline

The scheduled task (performance.tasks.freeze_due_performance) does the first
form every day; use this command if the scheduler wasn't running.
"""

from datetime import date

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from performance.snapshots import final_after, freeze_due_month, freeze_month, is_frozen, month_bounds


class Command(BaseCommand):
    help = "Freeze a month's teacher performance scores into snapshots."

    def add_arguments(self, parser):
        parser.add_argument('--month', help='YYYY-MM (default: last month, once its deadline has passed)')
        parser.add_argument('--force', action='store_true',
                            help='Freeze even if already frozen or the report deadline has not passed')

    def handle(self, *args, **options):
        today = timezone.localdate()
        if not options['month']:
            month_start, count = freeze_due_month(today)
            label = month_start.strftime('%B %Y')
            if count is None:
                if is_frozen(month_start):
                    self.stdout.write(f'{label} is already frozen. Use --month {month_start:%Y-%m} --force to redo it.')
                else:
                    self.stdout.write(f'{label} is not final until {final_after(month_start):%d %b %Y}.')
                return
            self.stdout.write(self.style.SUCCESS(f'Froze {label}: {count} teachers.'))
            return

        try:
            year, month = (int(x) for x in options['month'].split('-'))
            month_start = date(year, month, 1)
        except (TypeError, ValueError):
            raise CommandError('Use --month YYYY-MM.')
        if month_bounds(month_start)[1] >= today:
            raise CommandError('That month has not ended yet.')
        if not options['force']:
            if is_frozen(month_start):
                raise CommandError('Already frozen. Add --force to re-freeze it.')
            if today < final_after(month_start):
                raise CommandError(
                    f'Student reports are still within their deadline until '
                    f'{final_after(month_start):%d %b %Y}. Add --force to freeze anyway.'
                )
        count = freeze_month(month_start, today=today)
        self.stdout.write(self.style.SUCCESS(f'Froze {month_start:%B %Y}: {count} teachers.'))
