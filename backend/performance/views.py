"""Teacher performance API.

GET  /api/performance/?month=YYYY-MM | ?start=&end=   Admin: ranked list (no missed items)
GET  /api/performance/<teacher_id>/?month=            Admin: one teacher, full breakdown
GET  /api/performance/my/?month=                      Teacher: own breakdown (rank only if allowed)
GET  /api/performance/config/                         Admin: settings
PUT  /api/performance/config/                         Admin: update settings (weights are relative)
GET  /api/performance/explainer/                      Any signed-in staff: info-button content
"""

from datetime import date, timedelta

from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from students.models import CustomUser

from .defaults import MEASURE_KEYS
from .explain import build_explainer
from .models import PerformanceSettings
from .scoring import validate_bands, validate_weights
from .service import month_range
from .snapshots import report_for

MAX_RANGE_DAYS = 93
STAFF_ROLES = ('Admin', 'Teacher', 'BDM')


class PeriodError(ValueError):
    pass


def _parse_period(params):
    """?month=YYYY-MM or ?start=YYYY-MM-DD&end=YYYY-MM-DD; default: current month."""
    month = params.get('month')
    start_raw, end_raw = params.get('start'), params.get('end')
    try:
        if start_raw or end_raw:
            if not (start_raw and end_raw):
                raise PeriodError('Give both start and end.')
            start, end = date.fromisoformat(start_raw), date.fromisoformat(end_raw)
        else:
            month = month or timezone.localdate().strftime('%Y-%m')
            start, end = month_range(month)
    except PeriodError:
        raise
    except (TypeError, ValueError):
        raise PeriodError('Use month=YYYY-MM or start/end as YYYY-MM-DD.')
    if end < start:
        raise PeriodError('End date is before start date.')
    if (end - start).days + 1 > MAX_RANGE_DAYS:
        raise PeriodError(f'Period can be at most {MAX_RANGE_DAYS} days.')
    return start, end


def _is_admin(user):
    return getattr(user, 'role', None) == 'Admin'


def _forbidden(message='Only administrators can view this.'):
    return Response({'error': message}, status=status.HTTP_403_FORBIDDEN)


def _report_or_error(request, **kwargs):
    try:
        start, end = _parse_period(request.query_params)
    except PeriodError as exc:
        return None, Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    return report_for(start, end, **kwargs), None


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def performance_list(request):
    if not _is_admin(request.user):
        return _forbidden()
    report, error = _report_or_error(request, include_missed=False)
    return error or Response(report)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def performance_detail(request, teacher_id):
    if not _is_admin(request.user):
        return _forbidden()
    get_object_or_404(CustomUser, id=teacher_id, role='Teacher')
    report, error = _report_or_error(request, teacher_ids=[teacher_id])
    if error:
        return error
    if not report['teachers']:
        return Response({'error': 'This teacher is not active.'}, status=status.HTTP_404_NOT_FOUND)
    return Response({**report, 'teacher': report['teachers'][0]})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def performance_my(request):
    if request.user.role != 'Teacher':
        return _forbidden('Performance scores are only kept for teachers.')
    report, error = _report_or_error(request, teacher_ids=[request.user.id])
    if error:
        return error
    if not report['teachers']:
        return Response({'error': 'No performance data for your account.'}, status=status.HTTP_404_NOT_FOUND)
    row = report['teachers'][0]
    if not report['config']['show_rank_to_teachers']:
        row['rank'] = None
        row['out_of'] = None
    # Teachers see their own data only; strip settings not meant for them.
    return Response({
        'period': report['period'],
        'notes': report['notes'],
        'teacher': row,
    })


@api_view(['GET', 'PUT'])
@permission_classes([IsAuthenticated])
def performance_config(request):
    if not _is_admin(request.user):
        return _forbidden()
    settings_row = PerformanceSettings.load()

    if request.method == 'PUT':
        data = request.data
        errors = {}
        if 'weights' in data:
            weight_errors = validate_weights(data['weights'])
            if weight_errors:
                errors['weights'] = weight_errors
            else:
                # Missing measures mean weight 0 (measure switched off)
                settings_row.weights = {k: float(data['weights'].get(k, 0)) for k in MEASURE_KEYS}
        if 'bands' in data:
            band_errors = validate_bands(data['bands'])
            if band_errors:
                errors['bands'] = band_errors
            else:
                settings_row.bands = [
                    {'key': b['key'], 'label': b['label'], 'min': float(b['min'])} for b in data['bands']
                ]
        for field in ('attendance_grace_minutes', 'report_deadline_days'):
            if field in data:
                try:
                    value = int(data[field])
                    if value < 0:
                        raise ValueError
                    setattr(settings_row, field, value)
                except (TypeError, ValueError):
                    errors[field] = ['Must be a whole number, 0 or more.']
        for field in ('show_rank_to_teachers', 'enabled'):
            if field in data:
                setattr(settings_row, field, bool(data[field]))
        if errors:
            return Response({'errors': errors}, status=status.HTTP_400_BAD_REQUEST)
        settings_row.updated_by = request.user
        settings_row.save()

    return Response({
        **settings_row.as_dict(),
        'enabled': settings_row.enabled,
        'updated_at': settings_row.updated_at,
        'updated_by': (settings_row.updated_by.get_full_name() or settings_row.updated_by.username)
        if settings_row.updated_by else None,
    })


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def performance_explainer(request):
    if request.user.role not in STAFF_ROLES:
        return _forbidden('Only staff can view this.')
    return Response(build_explainer(PerformanceSettings.load().as_dict()))
