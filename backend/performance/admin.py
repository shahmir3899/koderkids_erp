from django.contrib import admin

from .models import PerformanceSettings, PerformanceSnapshot


@admin.register(PerformanceSettings)
class PerformanceSettingsAdmin(admin.ModelAdmin):
    list_display = ('id', 'enabled', 'show_rank_to_teachers', 'updated_by', 'updated_at')


@admin.register(PerformanceSnapshot)
class PerformanceSnapshotAdmin(admin.ModelAdmin):
    list_display = ('teacher', 'period_start', 'period_end', 'overall_score', 'band', 'rank', 'computed_at')
    list_filter = ('period_start', 'band')
    search_fields = ('teacher__username', 'teacher__first_name', 'teacher__last_name')
