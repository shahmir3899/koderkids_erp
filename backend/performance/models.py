"""Teacher performance: settings (one row) and frozen monthly results."""

from django.conf import settings
from django.db import models

from . import defaults


def _default_weights():
    return dict(defaults.DEFAULT_WEIGHTS)


def _default_bands():
    return [dict(b) for b in defaults.DEFAULT_BANDS]


class PerformanceSettings(models.Model):
    """Single-row settings for performance scoring. Use PerformanceSettings.load()."""

    weights = models.JSONField(default=_default_weights, help_text='{measure_key: weight}; relative, scaled to 100')
    bands = models.JSONField(default=_default_bands, help_text='[{key, label, min}], one band must start at 0')
    attendance_grace_minutes = models.PositiveIntegerField(default=defaults.DEFAULT_ATTENDANCE_GRACE_MINUTES)
    report_deadline_days = models.PositiveIntegerField(default=defaults.DEFAULT_REPORT_DEADLINE_DAYS)
    show_rank_to_teachers = models.BooleanField(default=True)
    enabled = models.BooleanField(default=True)

    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Performance Settings'
        verbose_name_plural = 'Performance Settings'

    def __str__(self):
        return 'Performance settings'

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def as_dict(self):
        """Plain dict of the knobs scoring uses (also stored on snapshots)."""
        weights = {key: float(self.weights.get(key, 0) or 0) for key in defaults.MEASURE_KEYS}
        return {
            'weights': weights,
            'bands': sorted(self.bands, key=lambda b: -float(b['min'])),
            'attendance_grace_minutes': self.attendance_grace_minutes,
            'report_deadline_days': self.report_deadline_days,
            'show_rank_to_teachers': self.show_rank_to_teachers,
        }


class PerformanceSnapshot(models.Model):
    """Frozen result for one teacher and one period (normally a whole past month)."""

    teacher = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='performance_snapshots',
    )
    period_start = models.DateField()
    period_end = models.DateField()
    overall_score = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    band = models.CharField(max_length=30, blank=True)
    rank = models.PositiveIntegerField(null=True, blank=True)
    out_of = models.PositiveIntegerField(default=0)
    breakdown = models.JSONField(default=dict, help_text='Full per-measure result incl. missed items')
    config_used = models.JSONField(default=dict, help_text='Settings in force when computed')
    computed_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-period_start', 'rank']
        constraints = [
            models.UniqueConstraint(
                fields=['teacher', 'period_start', 'period_end'], name='uniq_performance_snapshot_period',
            ),
        ]

    def __str__(self):
        return f'{self.teacher} {self.period_start}..{self.period_end}: {self.overall_score}'
