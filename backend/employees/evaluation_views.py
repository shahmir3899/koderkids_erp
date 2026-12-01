# ============================================
# TEACHER EVALUATION VIEWS
# ============================================
# BDM Proforma endpoints. (The old TeacherEvaluationScore endpoints were
# removed 2026-12-01; teacher scores now live in backend/performance/.)

from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from django.utils import timezone
from django.db.models import Avg

from .models import BDMVisitProforma
from students.models import CustomUser, School


# =============================================
# Permission Helpers
# =============================================

def is_bdm(user):
    """Check if user is a BDM."""
    return user.role == 'BDM'


def is_admin(user):
    """Check if user is an admin."""
    return user.role == 'Admin'


def is_admin_or_bdm(user):
    """Check if user is admin or BDM."""
    return user.role in ['Admin', 'BDM']


def is_teacher(user):
    """Check if user is a teacher."""
    return user.role == 'Teacher'


# =============================================
# BDM Proforma Endpoints
# =============================================

@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def bdm_proforma_list(request):
    """
    List or create BDM visit proformas.

    GET /api/employees/bdm/proforma/
    Query params:
    - teacher_id: filter by teacher (optional)
    - school_id: filter by school (optional)
    - month: filter by month (optional)
    - year: filter by year (optional)

    POST /api/employees/bdm/proforma/
    Body:
    {
        "teacher_id": 123,
        "school_id": 456,
        "visit_date": "2024-01-15",
        "month": 1,
        "year": 2024,
        "discipline_rating": 4,
        "communication_rating": 4,
        "child_handling_rating": 5,
        "professionalism_rating": 4,
        "content_knowledge_rating": 4,
        "remarks": "Good progress",
        "areas_of_improvement": "Time management",
        "teacher_strengths": "Student engagement"
    }
    """
    if not is_admin_or_bdm(request.user):
        return Response(
            {'error': 'Only BDM and Admin users can access this endpoint'},
            status=status.HTTP_403_FORBIDDEN
        )

    if request.method == 'GET':
        proformas = BDMVisitProforma.objects.select_related(
            'teacher', 'school', 'bdm'
        ).all()

        # Apply filters
        teacher_id = request.query_params.get('teacher_id')
        if teacher_id:
            proformas = proformas.filter(teacher_id=teacher_id)

        school_id = request.query_params.get('school_id')
        if school_id:
            proformas = proformas.filter(school_id=school_id)

        month = request.query_params.get('month')
        if month:
            proformas = proformas.filter(month=month)

        year = request.query_params.get('year')
        if year:
            proformas = proformas.filter(year=year)

        # If BDM, only show their own proformas
        if is_bdm(request.user):
            proformas = proformas.filter(bdm=request.user)

        proforma_list = []
        for p in proformas:
            proforma_list.append({
                'id': p.id,
                'teacher_id': p.teacher.id,
                'teacher_name': p.teacher.get_full_name(),
                'school_id': p.school.id,
                'school_name': p.school.name,
                'bdm_name': p.bdm.get_full_name(),
                'visit_date': p.visit_date,
                'month': p.month,
                'year': p.year,
                'ratings': {
                    'discipline': p.discipline_rating,
                    'communication': p.communication_rating,
                    'child_handling': p.child_handling_rating,
                    'professionalism': p.professionalism_rating,
                    'content_knowledge': p.content_knowledge_rating,
                },
                'overall_score': float(p.overall_attitude_score),
                'remarks': p.remarks,
                'created_at': p.created_at,
            })

        return Response({
            'count': len(proforma_list),
            'proformas': proforma_list
        })

    elif request.method == 'POST':
        # DEPRECATED: BDMVisitProforma creation is no longer supported.
        # Use the monitoring TeacherEvaluation workflow instead:
        #   1. Create a MonitoringVisit  → POST /api/monitoring/visits/
        #   2. Submit evaluations        → POST /api/monitoring/visits/<id>/evaluations/
        return Response(
            {
                'error': 'This endpoint has been retired.',
                'detail': (
                    'Creating BDMVisitProforma records directly is no longer supported. '
                    'Please use the monitoring visit workflow: create a MonitoringVisit and '
                    'submit TeacherEvaluations through /api/monitoring/visits/<id>/evaluations/.'
                ),
            },
            status=status.HTTP_410_GONE,
        )

        # --- DEAD CODE BELOW (kept for historical reference) ---
        # Validate required fields
        required_fields = ['teacher_id', 'school_id', 'visit_date', 'month', 'year']
        for field in required_fields:
            if field not in request.data:
                return Response(
                    {'error': f'Missing required field: {field}'},
                    status=status.HTTP_400_BAD_REQUEST
                )

        try:
            teacher = CustomUser.objects.get(id=request.data['teacher_id'], role='Teacher')
        except CustomUser.DoesNotExist:
            return Response(
                {'error': 'Teacher not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        try:
            school = School.objects.get(id=request.data['school_id'])
        except School.DoesNotExist:
            return Response(
                {'error': 'School not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        # Check for existing proforma
        month = request.data['month']
        year = request.data['year']
        existing = BDMVisitProforma.objects.filter(
            teacher=teacher,
            school=school,
            month=month,
            year=year
        ).first()

        if existing:
            return Response(
                {'error': 'Proforma already exists for this teacher/school/month'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Create proforma
        proforma = BDMVisitProforma.objects.create(
            teacher=teacher,
            school=school,
            bdm=request.user,
            visit_date=request.data['visit_date'],
            month=month,
            year=year,
            discipline_rating=request.data.get('discipline_rating', 3),
            communication_rating=request.data.get('communication_rating', 3),
            child_handling_rating=request.data.get('child_handling_rating', 3),
            professionalism_rating=request.data.get('professionalism_rating', 3),
            content_knowledge_rating=request.data.get('content_knowledge_rating', 3),
            remarks=request.data.get('remarks', ''),
            areas_of_improvement=request.data.get('areas_of_improvement', ''),
            teacher_strengths=request.data.get('teacher_strengths', ''),
        )

        return Response({
            'success': True,
            'message': 'Proforma created successfully',
            'proforma': {
                'id': proforma.id,
                'teacher_name': proforma.teacher.get_full_name(),
                'school_name': proforma.school.name,
                'overall_score': float(proforma.overall_attitude_score),
            }
        }, status=status.HTTP_201_CREATED)


@api_view(['GET', 'PUT'])
@permission_classes([IsAuthenticated])
def bdm_proforma_detail(request, proforma_id):
    """
    Get or update a specific proforma.

    GET /api/employees/bdm/proforma/{id}/
    PUT /api/employees/bdm/proforma/{id}/
    """
    if not is_admin_or_bdm(request.user):
        return Response(
            {'error': 'Only BDM and Admin users can access this endpoint'},
            status=status.HTTP_403_FORBIDDEN
        )

    try:
        proforma = BDMVisitProforma.objects.select_related(
            'teacher', 'school', 'bdm'
        ).get(id=proforma_id)
    except BDMVisitProforma.DoesNotExist:
        return Response(
            {'error': 'Proforma not found'},
            status=status.HTTP_404_NOT_FOUND
        )

    # BDM can only edit their own proformas
    if is_bdm(request.user) and proforma.bdm != request.user:
        return Response(
            {'error': 'You can only edit your own proformas'},
            status=status.HTTP_403_FORBIDDEN
        )

    if request.method == 'GET':
        return Response({
            'id': proforma.id,
            'teacher_id': proforma.teacher.id,
            'teacher_name': proforma.teacher.get_full_name(),
            'school_id': proforma.school.id,
            'school_name': proforma.school.name,
            'bdm_id': proforma.bdm.id,
            'bdm_name': proforma.bdm.get_full_name(),
            'visit_date': proforma.visit_date,
            'month': proforma.month,
            'year': proforma.year,
            'ratings': {
                'discipline': proforma.discipline_rating,
                'communication': proforma.communication_rating,
                'child_handling': proforma.child_handling_rating,
                'professionalism': proforma.professionalism_rating,
                'content_knowledge': proforma.content_knowledge_rating,
            },
            'overall_score': float(proforma.overall_attitude_score),
            'remarks': proforma.remarks,
            'areas_of_improvement': proforma.areas_of_improvement,
            'teacher_strengths': proforma.teacher_strengths,
            'created_at': proforma.created_at,
            'updated_at': proforma.updated_at,
        })

    elif request.method == 'PUT':
        # Update ratings
        if 'discipline_rating' in request.data:
            proforma.discipline_rating = request.data['discipline_rating']
        if 'communication_rating' in request.data:
            proforma.communication_rating = request.data['communication_rating']
        if 'child_handling_rating' in request.data:
            proforma.child_handling_rating = request.data['child_handling_rating']
        if 'professionalism_rating' in request.data:
            proforma.professionalism_rating = request.data['professionalism_rating']
        if 'content_knowledge_rating' in request.data:
            proforma.content_knowledge_rating = request.data['content_knowledge_rating']

        # Update text fields
        if 'remarks' in request.data:
            proforma.remarks = request.data['remarks']
        if 'areas_of_improvement' in request.data:
            proforma.areas_of_improvement = request.data['areas_of_improvement']
        if 'teacher_strengths' in request.data:
            proforma.teacher_strengths = request.data['teacher_strengths']

        proforma.save()  # This will recalculate overall_attitude_score

        return Response({
            'success': True,
            'message': 'Proforma updated successfully',
            'overall_score': float(proforma.overall_attitude_score)
        })
