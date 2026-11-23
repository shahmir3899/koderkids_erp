from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
import os
from django.http import JsonResponse
from django.utils import timezone
from django.utils.timezone import now
from django.db.models import Sum, Count, Q
from rest_framework import viewsets, status
from rest_framework.response import Response
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from supabase import create_client
from django.contrib.auth import get_user_model
from .models import Student, Fee, School, Attendance, CustomUser, LessonPlan, Badge, StudentBadge, TimeSlot, WeeklyCheckIn, SchoolInvoice
from .subtypes import StudentSubtype, DEFAULT_STUDENT_SUBTYPE
from .serializers import StudentSerializer, SchoolSerializer,  FeeSummarySerializer, StudentProfileSerializer, StudentProfileDetailSerializer, TimeSlotSerializer
from django.shortcuts import render
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from decimal import Decimal, ROUND_HALF_UP
from django.db import transaction
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from django.db.models import Count
import logging

from .serializers import SchoolSerializer, SchoolStatsSerializer
from core.cache_helpers import cached_api, get_user_schools_cached, get_classes_cached

from django.db import transaction
from django_filters.rest_framework import DjangoFilterBackend
import logging
from rest_framework import status
from django.db import transaction
from datetime import datetime
import uuid  # Add this import
from django.conf import settings
from students.models import StudentImage, LessonPlan
from rest_framework.views import APIView
from datetime import datetime, timedelta
from .models import StudentImage
from .utils import list_storage_folder
from employees.email_tasks import send_student_progress_email_task

logger = logging.getLogger(__name__)

# Initialize Supabase Client
supabase = create_client(settings.SUPABASE_URL, settings.SUPABASE_KEY)



def home(request):
    return render(request, 'index.html', {'user': request.user})


class StudentViewSet(viewsets.ModelViewSet):
    queryset = Student.objects.all()
    serializer_class = StudentSerializer
    filter_backends = [DjangoFilterBackend]                    # ← THIS LINE IS MISSING OR WRONG
    filterset_fields = ['school', 'student_class', 'status']


# In students/views.py
# ADD these imports at the top if not already present:




# ✅ ADD THIS NEW VIEWSET:

# In students/views.py
# ADD these imports at the top:

from rest_framework import viewsets, status
from rest_framework.decorators import api_view, permission_classes, action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django.db.models import Count, Sum
from .models import School, Student
from .serializers import SchoolSerializer, SchoolStatsSerializer


# ✅ ADD THIS NEW VIEWSET:

def _monthly_revenue(schools):
    """
    Expected monthly revenue across the given schools.
    Per-student schools: sum of active students' monthly_fee.
    Lumpsum (monthly_subscription) schools: the school's subscription amount.
    """
    per_student = Student.objects.filter(
        status='Active',
        school__in=schools.filter(payment_mode='per_student'),
    ).aggregate(total=Sum('monthly_fee'))['total'] or 0
    lumpsum = schools.filter(payment_mode='monthly_subscription').aggregate(
        total=Sum('monthly_subscription_amount')
    )['total'] or 0
    return per_student + lumpsum


class SchoolViewSet(viewsets.ModelViewSet):
    """
    ViewSet for School CRUD operations
    Admin: Full access | Teacher: Read-only
    """
    queryset = School.objects.all()
    serializer_class = SchoolSerializer
    permission_classes = [IsAuthenticated]
    
    # ✅ ADD THIS METHOD:
    def get_queryset(self):
        """
        Filter schools based on user role:
        - Admin: See all schools (active by default, include deactivated if requested)
        - Teacher: See only assigned active schools
        """
        user = self.request.user

        if user.role == 'Admin':
            # Admin can see deactivated schools if explicitly requested
            include_deactivated = self.request.query_params.get('include_deactivated', 'false').lower() == 'true'
            if include_deactivated:
                qs = School.objects.all()
            else:
                qs = School.objects.filter(is_active=True)
            return self._annotate_counts(qs)
        elif user.role == 'Teacher':
            # Teachers only see their assigned active schools
            return self._annotate_counts(user.assigned_schools.filter(is_active=True))
        else:
            return self._annotate_counts(School.objects.filter(is_active=True))
    """
    ViewSet for School CRUD operations
    Admin: Full access | Teacher: Read-only
    """
    queryset = School.objects.all()
    serializer_class = SchoolSerializer
    permission_classes = [IsAuthenticated]

    @staticmethod
    def _annotate_counts(qs):
        """Avoid N+1 in SchoolSerializer.get_total_students/get_total_classes,
        which used to run 2 (really 3, counting the redundant one in
        get_capacity_utilization) separate .count() queries per school.
        distinct=True on both is required: combining two Count() annotations
        over the same 'students' relation in one query causes a join fanout
        that silently inflates both counts unless distinct is set.
        """
        return qs.annotate(
            _total_students=Count('students', filter=Q(students__status='Active'), distinct=True),
            _total_classes=Count('students__student_class', filter=Q(students__status='Active'), distinct=True),
        )

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context['revenue_by_school'] = self._get_revenue_by_school()
        return context

    def _get_revenue_by_school(self):
        """Precompute monthly_revenue for every school in the current list
        response in 2 queries total, instead of SchoolSerializer.get_monthly_revenue
        running 2 queries per school. Only worth doing for the list action —
        for a single-object retrieve, the serializer's per-object fallback is
        already just 2 queries, no batching benefit.
        """
        if self.action != 'list':
            return {}
        try:
            school_ids = list(self.filter_queryset(self.get_queryset()).values_list('id', flat=True))
        except Exception:
            return {}
        if not school_ids:
            return {}

        # Latest billed month per school (per-student fees and lumpsum invoices)
        from .billing import latest_revenue_for_schools
        return latest_revenue_for_schools(school_ids)

    def create(self, request, *args, **kwargs):
        """Only admin can create schools"""
        if request.user.role != 'Admin':
            return Response(
                {'error': 'Only admins can create schools'},
                status=status.HTTP_403_FORBIDDEN
            )
        return super().create(request, *args, **kwargs)
    
    def update(self, request, *args, **kwargs):
        """Admin and BDM can update schools"""
        if request.user.role not in ['Admin', 'BDM']:
            return Response(
                {'error': 'Only admins and BDMs can update schools'},
                status=status.HTTP_403_FORBIDDEN
            )
        return super().update(request, *args, **kwargs)

    def partial_update(self, request, *args, **kwargs):
        """Admin and BDM can partially update schools"""
        if request.user.role not in ['Admin', 'BDM']:
            return Response(
                {'error': 'Only admins and BDMs can update schools'},
                status=status.HTTP_403_FORBIDDEN
            )
        return super().partial_update(request, *args, **kwargs)
    
    def destroy(self, request, *args, **kwargs):
        """
        Soft delete school - deactivates school and related entities.
        - Sets school is_active=False
        - Marks all active students as 'Left'
        - Removes school from all teachers' assigned_schools
        """
        if request.user.role != 'Admin':
            return Response(
                {'error': 'Only admins can delete schools'},
                status=status.HTTP_403_FORBIDDEN
            )

        school = self.get_object()

        if not school.is_active:
            return Response(
                {'error': 'School is already deactivated'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Perform soft delete with cascading deactivation
        with transaction.atomic():
            # 1. Deactivate all active students in this school (mark as 'Left')
            deactivated_students = school.students.filter(status='Active').update(status='Left')

            # 2. Remove this school from all teachers' assigned_schools
            teachers_affected = school.teachers.all()
            teacher_count = teachers_affected.count()
            for teacher in teachers_affected:
                teacher.assigned_schools.remove(school)

            # 3. Mark school as inactive
            school.is_active = False
            school.deactivated_at = timezone.now()
            school.deactivated_by = request.user
            school.save()

        return Response({
            'message': 'School deactivated successfully',
            'details': {
                'school_id': school.id,
                'school_name': school.name,
                'students_deactivated': deactivated_students,
                'teachers_unassigned': teacher_count
            }
        }, status=status.HTTP_200_OK)
    
    @action(detail=True, methods=['get'])
    def stats(self, request, pk=None):
        """
        Get detailed statistics for a specific school
        Endpoint: /api/schools/{id}/stats/
        """
        school = self.get_object()
        serializer = SchoolStatsSerializer(school)
        return Response(serializer.data)

    @action(detail=True, methods=['post'])
    def reactivate(self, request, pk=None):
        """
        Reactivate a deactivated school
        Endpoint: POST /api/schools/{id}/reactivate/
        Note: Students are NOT automatically reactivated - they must be manually reactivated
        """
        if request.user.role != 'Admin':
            return Response(
                {'error': 'Only admins can reactivate schools'},
                status=status.HTTP_403_FORBIDDEN
            )

        # Get school including deactivated ones
        school = School.objects.filter(pk=pk).first()
        if not school:
            return Response(
                {'error': 'School not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        if school.is_active:
            return Response(
                {'error': 'School is already active'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Reactivate the school
        school.is_active = True
        school.deactivated_at = None
        school.deactivated_by = None
        school.save()

        return Response({
            'message': 'School reactivated successfully',
            'school': SchoolSerializer(school).data
        }, status=status.HTTP_200_OK)

    @action(detail=False, methods=['get'])
    def deactivated(self, request):
        """
        List all deactivated schools (Admin only)
        Endpoint: GET /api/schools/deactivated/
        """
        if request.user.role != 'Admin':
            return Response(
                {'error': 'Only admins can view deactivated schools'},
                status=status.HTTP_403_FORBIDDEN
            )

        schools = School.objects.filter(is_active=False)
        serializer = self.get_serializer(schools, many=True)
        return Response(serializer.data)

    @action(detail=False, methods=['get'])
    def overview(self, request):
        """
        Get overview statistics for all schools
        Endpoint: /api/schools/overview/
        """
        schools = School.objects.filter(is_active=True)
        
        total_students = Student.objects.filter(
            status='Active',
            school__in=schools
        ).count()
        
        total_revenue = _monthly_revenue(schools)
        
        data = {
            'total_schools': schools.count(),
            'total_students': total_students,
            'total_monthly_revenue': float(total_revenue),
            'schools': SchoolSerializer(schools, many=True).data
        }
        
        return Response(data)
    
    def list(self, request, *args, **kwargs):
        """List all schools with basic stats (live: includes fee revenue, so never cached)"""
        queryset = self.filter_queryset(self.get_queryset())
        
        # Filter by active status if requested
        is_active = request.query_params.get('is_active')
        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() == 'true')
        
        serializer = self.get_serializer(queryset, many=True)
        return Response(serializer.data)


# ✅ UPDATE your existing get_schools_with_classes function:
# FIND the existing function and REPLACE it with this:

@api_view(['GET'])
@permission_classes([IsAuthenticated])
@cached_api('schools', per_user=False)

def get_schools_with_classes(request):
    """
    Returns schools with their class breakdown and student counts
    Enhanced with new school fields
    """
    schools = School.objects.filter(is_active=True)
    
    result = []
    for school in schools:
        # Get class breakdown
        classes = school.students.filter(status='Active').values('student_class').annotate(
            strength=Count('id')
        ).order_by('student_class')
        
        result.append({
            'id': school.id,
            'name': school.name,
            'address': school.address or school.location or 'N/A',
            'logo': school.logo,
            'latitude': float(school.latitude) if school.latitude else None,
            'longitude': float(school.longitude) if school.longitude else None,
            'contact_email': school.contact_email,
            'contact_phone': school.contact_phone,
            'total_capacity': school.total_capacity,
            'is_active': school.is_active,
            'classes': [
                {
                    'className': cls['student_class'],
                    'strength': cls['strength']
                }
                for cls in classes
            ]
        })
    
    return Response(result)


# ✅ ADD these new API endpoints:

@api_view(['POST'])
@permission_classes([IsAuthenticated])
def create_school(request):
    """
    Create a new school (Admin only)
    Endpoint: POST /api/schools/create/
    """
    if request.user.role != 'Admin':
        return Response(
            {'error': 'Only admins can create schools'},
            status=status.HTTP_403_FORBIDDEN
        )
    
    serializer = SchoolSerializer(data=request.data)
    if serializer.is_valid():
        serializer.save()
        return Response(serializer.data, status=status.HTTP_201_CREATED)
    return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


@api_view(['PUT', 'PATCH'])
@permission_classes([IsAuthenticated])
def update_school(request, pk):
    """
    Update a school (Admin and Teacher)
    Endpoint: PUT/PATCH /api/schools/update/{id}/
    Teachers can only update their assigned schools.
    """
    if request.user.role not in ['Admin', 'Teacher']:
        return Response(
            {'error': 'Only admins and teachers can update schools'},
            status=status.HTTP_403_FORBIDDEN
        )

    # For teachers, verify they are assigned to this school
    if request.user.role == 'Teacher':
        if not request.user.assigned_schools.filter(pk=pk).exists():
            return Response(
                {'error': 'You can only update schools assigned to you'},
                status=status.HTTP_403_FORBIDDEN
            )
    
    try:
        school = School.objects.get(pk=pk)
    except School.DoesNotExist:
        return Response(
            {'error': 'School not found'},
            status=status.HTTP_404_NOT_FOUND
        )
    
    partial = request.method == 'PATCH'
    serializer = SchoolSerializer(school, data=request.data, partial=partial)
    
    if serializer.is_valid():
        serializer.save()
        return Response(serializer.data)
    return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


@api_view(['DELETE'])
@permission_classes([IsAuthenticated])
def delete_school(request, pk):
    """
    Delete a school (Admin only)
    Endpoint: DELETE /api/schools/delete/{id}/
    """
    if request.user.role != 'Admin':
        return Response(
            {'error': 'Only admins can delete schools'},
            status=status.HTTP_403_FORBIDDEN
        )
    
    try:
        school = School.objects.get(pk=pk)
    except School.DoesNotExist:
        return Response(
            {'error': 'School not found'},
            status=status.HTTP_404_NOT_FOUND
        )
    
    # Check if school has students
    if school.students.exists():
        return Response(
            {'error': 'Cannot delete school with active students'},
            status=status.HTTP_400_BAD_REQUEST
        )
    
    school.delete()
    return Response(
        {'message': 'School deleted successfully'},
        status=status.HTTP_204_NO_CONTENT
    )


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def get_school_stats(request, pk):
    """
    Get detailed statistics for a specific school
    Endpoint: GET /api/schools/stats/{id}/
    """
    try:
        school = School.objects.get(pk=pk)
    except School.DoesNotExist:
        return Response(
            {'error': 'School not found'},
            status=status.HTTP_404_NOT_FOUND
        )
    
    serializer = SchoolStatsSerializer(school)
    return Response(serializer.data)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def get_schools_overview(request):
    """
    Get overview statistics for all schools
    Endpoint: GET /api/schools/overview/
    """
    schools = School.objects.filter(is_active=True)
    
    total_students = Student.objects.filter(
        status='Active',
        school__in=schools
    ).count()
    
    total_revenue = _monthly_revenue(schools)
    
    data = {
        'total_schools': schools.count(),
        'total_students': total_students,
        'total_monthly_revenue': float(total_revenue),
        'schools': SchoolSerializer(schools, many=True).data
    }
    
    return Response(data)

# ✅ ADD THIS HELPER VIEW for getting schools with classes (like your current SchoolsPage needs):

from rest_framework.views import APIView

class SchoolsWithClassesView(APIView):
    """
    Returns schools with their class breakdown and student counts
    This is what your current SchoolsPage.js expects
    Endpoint: /api/schools/with-classes/
    """
    permission_classes = [IsAuthenticated]
    
    def get(self, request):
        schools = School.objects.filter(is_active=True)
        
        result = []
        for school in schools:
            # Get class breakdown
            classes = school.students.filter(status='Active').values('student_class').annotate(
                strength=Count('id')
            ).order_by('student_class')
            
            result.append({
                'id': school.id,
                'name': school.name,
                'address': school.address or school.location or 'N/A',
                'logo': school.logo,
                'latitude': float(school.latitude) if school.latitude else None,
                'longitude': float(school.longitude) if school.longitude else None,
                'classes': [
                    {
                        'className': cls['student_class'],
                        'strength': cls['strength']
                    }
                    for cls in classes
                ]
            })
        
        return Response(result)



@permission_classes([IsAuthenticated])
def get_class_image_count(request):
    school_id = request.GET.get("school_id")
    
    if not school_id:
        return JsonResponse({"error": "School ID required"}, status=400)

    # Get start & end of the current week (Monday to Sunday)
    start_of_week = now().date() - timedelta(days=now().weekday())  # Monday
    end_of_week = start_of_week + timedelta(days=6)  # Sunday

    # Query images uploaded in this week, grouped by class
    image_counts = (
        StudentImage.objects.filter(
            student__school_id=school_id,
            uploaded_at__date__range=[start_of_week, end_of_week]
        )
        .values("student__class_id")
        .annotate(image_count=Count("id"))
    )

    # Convert QuerySet to dictionary
    response_data = {item["student__class_id"]: item["image_count"] for item in image_counts}
    
    return JsonResponse(response_data)

    

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def get_schools(request):
    schools_data = get_user_schools_cached(request.user)
    if schools_data is None:
        return Response({"error": "Unauthorized"}, status=403)
    return Response(schools_data)



  
@api_view(['GET'])
@permission_classes([IsAuthenticated])
def get_classes(request):
    """Return unique class names for a given school."""
    user = request.user
    school_id = request.GET.get("school", None)

    # ✅ Validate authentication
    if not user.is_authenticated:
        return Response({"error": "Authentication credentials were not provided."}, status=401)

    # ✅ Ensure school ID is provided
    if not school_id:
        return Response({"error": "School ID is required"}, status=400)

    try:
        classes = get_classes_cached(school_id)

        if not classes:
            return Response({"error": "No classes found for this school."}, status=404)

        return Response(classes)

    except Exception as e:
        return Response({"error": str(e)}, status=500)


class FeeSummaryView(APIView):
    def get(self, request):
        month = request.query_params.get('month')
        if not month:
            return Response({"error": "Month parameter is required"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            # Aggregate fee data by school for the specified month
            fee_summary = Fee.objects.filter(month=month).values('school_id').annotate(
                total_fee=Sum('total_fee'),
                paid_amount=Sum('paid_amount'),
                balance_due=Sum('balance_due')
            )

            # Fetch school names
            schools = School.objects.all()
            school_map = {school.id: school.name for school in schools}

            # Per-student fee rows + lumpsum school invoices, merged per school
            from .billing import invoice_totals_by_school
            merged = {}
            for entry in fee_summary:
                merged[entry['school_id']] = {
                    'total_fee': float(entry['total_fee'] or 0),
                    'paid_amount': float(entry['paid_amount'] or 0),
                    'balance_due': float(entry['balance_due'] or 0),
                }
            for inv in invoice_totals_by_school(month):
                m = merged.setdefault(inv['school_id'], {'total_fee': 0.0, 'paid_amount': 0.0, 'balance_due': 0.0})
                m['total_fee'] += float(inv['total'] or 0)
                m['paid_amount'] += float(inv['paid'] or 0)
                m['balance_due'] += float(inv['balance'] or 0)

            # Prepare response data
            result = []
            for school_id, m in merged.items():
                result.append({
                    'school_id': school_id,
                    'school_name': school_map.get(school_id, f"School {school_id}"),
                    'total_fee': m['total_fee'],
                    'paid_amount': m['paid_amount'],
                    'balance_due': m['balance_due'],
                })

            serializer = FeeSummarySerializer(result, many=True)
            return Response(serializer.data, status=status.HTTP_200_OK)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)



logger = logging.getLogger(__name__)


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def get_students(request):
    logger.debug(f"Backend Request: School={request.GET.get('school', '')}, Class={request.GET.get('class', '')}")
    user = request.user

    if request.method == 'POST':
            

            try:
                data = request.data
                school_id = data.get("school")
                password = data.get("password")  # From frontend

                if not school_id:
                    return Response({"error": "School ID is required"}, status=400)
                if not password:
                    return Response({"error": "Password is required"}, status=400)

                try:
                    school = School.objects.get(id=school_id)
                except School.DoesNotExist:
                    return Response({"error": "Invalid school ID"}, status=400)

                # ─────── Generate reg_num exactly as before (server-side) ───────
                school_code = ''.join(word[0].upper() for word in school.name.strip().split())
                year = datetime.now().year % 100
                existing_count = Student.objects.filter(school=school).count() + 1
                reg_num = f"{year:02d}-KK-{school_code}-{existing_count:03d}"

                while Student.objects.filter(reg_num=reg_num).exists() or CustomUser.objects.filter(username=reg_num).exists():
                    existing_count += 1
                    reg_num = f"{year:02d}-KK-{school_code}-{existing_count:03d}"

                # ─────── Atomic: Create User + Student together ───────
                with transaction.atomic():
                    requested_subtype = str(data.get("student_subtype") or '').strip().upper()
                    valid_subtypes = {choice[0] for choice in StudentSubtype.choices}
                    student_subtype = requested_subtype if requested_subtype in valid_subtypes else DEFAULT_STUDENT_SUBTYPE

                    # 1. Create CustomUser with username = reg_num
                    User = get_user_model()
                    user = User.objects.create_user(
                        username=reg_num,                  # ← EXACTLY the reg_num
                        first_name=data.get("name", "").split(maxsplit=1)[0] if data.get("name") else "",
                        role="Student",
                        password=password
                    )

                    # 2. Create Student and link it
                    student = Student.objects.create(
                        name=data.get("name"),
                        reg_num=reg_num,                   # same as username
                        school=school,
                        student_class=data.get("student_class"),
                        student_subtype=student_subtype,
                        # Lumpsum schools bill at school level; no per-student fee
                        monthly_fee=0 if school.payment_mode == 'monthly_subscription' else data.get("monthly_fee"),
                        phone=data.get("phone"),
                        gender=data.get("gender", "Male"),
                        date_of_registration=data.get("date_of_registration") or datetime.now().date(),
                        user=user                          # OneToOne link
                    )

                return Response({
                    "message": "Student added successfully",
                    "id": student.id,
                    "reg_num": student.reg_num,
                    "username": user.username,             # same as reg_num
                    "login_info": f"Username: {reg_num} | Password: (as set)"
                }, status=201)

            except Exception as e:
                logger.error(f"❌ Error adding student: {str(e)}")
                return Response({"error": str(e)}, status=400)
    
    elif request.method == 'GET':  # ✅ Handle fetching students
        school_name = request.GET.get("school", "")
        student_class = request.GET.get("class", "")

        # Pagination parameters
        page = request.GET.get("page", None)
        page_size = int(request.GET.get("page_size", 50))

        print(f"🔍 Backend Request: School={school_name}, Class={student_class}, User={user.username}, Role={user.role}")

        try:
            # Base queryset with select_related to prevent N+1 queries
            # This fetches school and user in a single query instead of 500+ queries
            base_queryset = Student.objects.select_related("school", "user")

            if user.role == "Admin":
                students = base_queryset.filter(status="Active")

            elif user.role == "Teacher":
                # Teacher can access only their assigned schools
                assigned_school_names = user.assigned_schools.values_list("name", flat=True)
                assigned_school_ids   = user.assigned_schools.values_list("id", flat=True)

                print(f"Teacher {user.username} → Assigned schools: {list(assigned_school_names)}")

                # CASE 1: Frontend sends a specific school name → validate it
                if school_name:
                    if school_name not in assigned_school_names:
                        print(f"Unauthorized attempt: {user.username} tried to access {school_name}")
                        return Response([])  # silently return empty (security)

                    # Filter by the requested school name
                    students = base_queryset.filter(school__name=school_name, status="Active")

                # CASE 2: No school_name sent → AUTO-FILTER to teacher's schools
                else:
                    if not assigned_school_ids:
                        print(f"Teacher {user.username} has no assigned schools")
                        return Response([])

                    print(f"Auto-filtering to teacher's assigned schools: {list(assigned_school_names)}")
                    students = base_queryset.filter(school_id__in=assigned_school_ids, status="Active")

                # Apply class filter if provided
                if student_class:
                    students = students.filter(student_class=student_class)

            else:
                print("❌ Unauthorized access attempt by:", user.username)
                return Response({"error": "Unauthorized"}, status=403)

            # Order by name for consistent results
            students = students.order_by("name")

            # Get total count before pagination (single COUNT query)
            total_count = students.count()
            print(f"✅ Found {total_count} students for {user.username}")

            # Apply pagination if requested
            if page is not None:
                from django.core.paginator import Paginator, EmptyPage
                paginator = Paginator(students, page_size)
                try:
                    page_obj = paginator.page(int(page))
                    students = page_obj.object_list
                except EmptyPage:
                    students = []

            # Convert to list (evaluates queryset once)
            student_list = list(students)

            student_data = [
                {
                    "id": student.id,
                    "reg_num": student.reg_num,
                    "name": student.name,
                    "school": student.school.name if student.school else "Unknown",
                    "student_class": student.student_class,
                    "monthly_fee": student.monthly_fee,
                    "phone": student.phone,
                    "status": student.status,
                    # Additional fields for student details modal
                    "gender": student.gender,
                    "date_of_birth": student.date_of_birth.isoformat() if student.date_of_birth else None,
                    "date_of_registration": student.date_of_registration.isoformat() if student.date_of_registration else None,
                    "address": student.address,
                    # User account info for password reset
                    "user_id": student.user.id if student.user else None,
                    "username": student.user.username if student.user else None,
                    "email": student.user.email if student.user else None,
                }
                for student in student_list
            ]

            print(f"✅ Returning {len(student_data)} students")

            # Return paginated response if pagination was requested
            if page is not None:
                return Response({
                    "results": student_data,
                    "count": total_count,
                    "page": int(page),
                    "page_size": page_size,
                    "total_pages": (total_count + page_size - 1) // page_size,
                })

            # Return simple list for backwards compatibility
            return Response(student_data)

        except Exception as e:
            print(f"❌ ERROR in get_students: {str(e)}")
            return Response({"error": "Server error, check logs"}, status=500)



@api_view(['GET'])
@permission_classes([IsAuthenticated])
def get_school_details(request):
    """Fetch school details using either school ID or school name"""
    school_id = request.GET.get("school_id", None)
    school_name = request.GET.get("school_name", None)

    if school_id:
        try:
            school = School.objects.get(id=school_id)
            return JsonResponse({"id": school.id, "name": school.name})
        except School.DoesNotExist:
            return JsonResponse({"error": "Invalid school ID"}, status=400)

    if school_name:
        try:
            school = School.objects.get(name=school_name)
            return JsonResponse({"id": school.id, "name": school.name})
        except School.DoesNotExist:
            return JsonResponse({"error": "Invalid school name"}, status=400)

    return JsonResponse({"error": "Provide either school_id or school_name"}, status=400)


# 2️⃣ Add a new student
@api_view(['POST'])
def add_student(request):
    data = request.data

    try:
        school_id = data.get("school")  # ✅ Get school as an ID
        school = School.objects.get(id=school_id)  # ✅ Retrieve school object
        requested_subtype = str(data.get("student_subtype") or '').strip().upper()
        valid_subtypes = {choice[0] for choice in StudentSubtype.choices}
        student_subtype = requested_subtype if requested_subtype in valid_subtypes else DEFAULT_STUDENT_SUBTYPE

        student = Student.objects.create(
            name=data.get("name"),
            reg_num=data.get("reg_num"),
            school=school,  # ✅ Assign school object
            student_class=data.get("student_class") or "N/A",
            student_subtype=student_subtype,
            monthly_fee=0 if school.payment_mode == 'monthly_subscription' else (data.get("monthly_fee") or 0),
            phone=data.get("phone") or "",
            gender=data.get("gender") or "Male",
            date_of_birth=data.get("date_of_birth") or None,
            address=data.get("address") or "",
            date_of_registration=data.get("date_of_registration"),  # ✅ Save registration date
        )

        # Assign time_slot if provided (ONLINE students)
        time_slot_id = data.get("time_slot")
        if time_slot_id:
            try:
                ts = TimeSlot.objects.get(id=time_slot_id)
                student.time_slot = ts
                student.save(update_fields=['time_slot'])
            except TimeSlot.DoesNotExist:
                pass

        return Response({"message": "Student added successfully", "id": student.id}, status=201)

    except School.DoesNotExist:
        return Response({"error": "Invalid school ID"}, status=400)

    except Exception as e:
        return Response({"error": str(e)}, status=400)




# 3️⃣ Update a student
@api_view(['PUT'])
def update_student(request, pk):
    try:
        student = Student.objects.get(pk=pk)
        data = request.data

        # Basic fields
        student.name = data.get('name', student.name)
        student.reg_num = data.get('reg_num', student.reg_num)
        student.student_class = data.get('student_class', student.student_class)
        student.monthly_fee = data.get('monthly_fee', student.monthly_fee)
        student.phone = data.get('phone', student.phone)

        # Handle school - can be ID or name
        school_data = data.get('school')
        if school_data is not None:
            if isinstance(school_data, int) or (isinstance(school_data, str) and school_data.isdigit()):
                # It's a school ID
                try:
                    student.school = School.objects.get(id=int(school_data))
                except School.DoesNotExist:
                    pass  # Keep existing school if invalid ID
            elif isinstance(school_data, str):
                # It's a school name - try to find by name
                try:
                    student.school = School.objects.get(name=school_data)
                except School.DoesNotExist:
                    pass  # Keep existing school if not found

        # Additional fields
        if 'gender' in data:
            student.gender = data.get('gender', student.gender)
        if 'status' in data:
            student.status = data.get('status', student.status)
        if 'address' in data:
            student.address = data.get('address', student.address)
        if 'date_of_birth' in data and data.get('date_of_birth'):
            student.date_of_birth = data.get('date_of_birth')
        # Note: date_of_registration is typically not editable after creation

        student.save()
        return Response({"message": "Student updated successfully"})
    except Student.DoesNotExist:
        return Response({"error": "Student not found"}, status=404)
    except Exception as e:
        return Response({"error": str(e)}, status=400)
    
@api_view(['GET'])
def students_per_school(request):
    """Return total active students per school with school names instead of IDs."""
    data = (
        Student.objects.filter(status="Active")  # Filter for active students only
        .values('school')  # Group by school_id
        .annotate(total_students=Count('id'))  # Count active students per school
        .order_by('-total_students')  # Optional: Sort by descending count for presentation
    )

    # Convert school_id to school name
    formatted_data = []
    for entry in data:
        try:
            school = School.objects.get(id=entry['school'])  # Use .get() for efficiency with primary key
            school_name = school.name
        except School.DoesNotExist:
            school_name = "Unknown"
        
        formatted_data.append({
            'school': school_name,
            'total_students': entry['total_students']
        })

    return Response(formatted_data)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def update_fees(request):
    """
    Updates total_fee, status, paid_amount and date_received in the Fee table.

    Supports "pay_in_full": true per fee (paid_amount = total_fee, date_received = today).
    Batched: fees and students are loaded in one query each, everything is validated
    first, then written with a single bulk_update inside one transaction (all or nothing).

    Permission: Admin or Teacher only
    """
    from .permissions import IsAdminOrTeacher, check_school_access, check_timeslot_access

    permission = IsAdminOrTeacher()
    if not permission.has_permission(request, None):
        return Response({
            "error": "Only administrators and teachers can update fee records."
        }, status=status.HTTP_403_FORBIDDEN)

    fees_data = request.data.get("fees", [])
    if not fees_data:
        return Response({"error": "No fee data received"}, status=400)

    try:
        fee_ids = [int(fd["id"]) for fd in fees_data]
    except (KeyError, TypeError, ValueError):
        return Response({"error": "Each fee update needs a valid 'id'"}, status=400)

    fees_by_id = {f.id: f for f in Fee.objects.filter(id__in=fee_ids).select_related('school')}
    students_by_id = {
        st.id: st for st in Student.objects
        .filter(id__in={f.student_id for f in fees_by_id.values()})
        .select_related('time_slot__teacher')
    }

    school_access_cache = {}
    to_update = []
    today = datetime.now().date()

    for fee_data in fees_data:
        fee = fees_by_id.get(int(fee_data["id"]))
        if fee is None:
            continue  # unknown id: skipped, as before

        # Access: time-slot ownership for ONLINE students, school access otherwise
        student = students_by_id.get(fee.student_id)
        if student is not None and student.student_subtype == 'ONLINE':
            if not check_timeslot_access(request.user, student):
                return Response({
                    "error": "You don't have permission to update fees for this online student."
                }, status=status.HTTP_403_FORBIDDEN)
        elif fee.school_id:
            if fee.school_id not in school_access_cache:
                school_access_cache[fee.school_id] = check_school_access(request.user, fee.school_id)
            if not school_access_cache[fee.school_id]:
                return Response({
                    "error": "You don't have permission to update fees for this school."
                }, status=status.HTTP_403_FORBIDDEN)

        try:
            if "total_fee" in fee_data:
                fee.total_fee = Decimal(str(fee_data["total_fee"]))

            # Received amount: pay in full, explicit amount, or keep what is stored
            if fee_data.get("pay_in_full"):
                paid_amount = fee.total_fee
                if not fee_data.get("date_received"):
                    fee.date_received = today
            elif "paid_amount" in fee_data:
                paid_amount = Decimal(str(fee_data["paid_amount"]))
            else:
                paid_amount = fee.paid_amount

            if fee_data.get("date_received"):
                fee.date_received = datetime.strptime(str(fee_data["date_received"])[:10], "%Y-%m-%d").date()
        except Exception as e:
            return Response({"error": f"Invalid data for fee ID {fee.id}: {e}"}, status=400)

        if paid_amount > fee.total_fee:
            return Response({
                "error": f"Paid amount {paid_amount} exceeds total fee {fee.total_fee} for fee ID {fee.id}"
            }, status=400)

        fee.paid_amount = paid_amount
        fee.balance_due = fee.total_fee - fee.paid_amount
        fee.status = "Paid" if fee.balance_due == 0 else "Pending"
        to_update.append(fee)

    if to_update:
        with transaction.atomic():
            Fee.objects.bulk_update(
                to_update,
                ['total_fee', 'paid_amount', 'balance_due', 'status', 'date_received'],
                batch_size=500,
            )

    updated_fees = [{
        "id": fee.id,
        "total_fee": str(fee.total_fee),
        "paid_amount": str(fee.paid_amount),
        "balance_due": str(fee.balance_due),
        "status": fee.status,
        "date_received": fee.date_received.isoformat() if fee.date_received else None,
        "student_name": fee.student_name,
        "student_class": fee.student_class,
        "month": fee.month,
        "school": fee.school.name if fee.school else "",
    } for fee in to_update]

    return Response({"message": "Fee records updated successfully!", "fees": updated_fees})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def schools_list(request):
    """Return all schools"""
    schools = School.objects.all()
    
    print(f"🔍 Schools Found: {schools.count()}")  # ✅ Debugging
    
    serializer = SchoolSerializer(schools, many=True)
    print(f"✅ Returning Schools: {serializer.data}")  # ✅ Log response

    return Response(serializer.data)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def get_fees(request):
    fees = Fee.objects.all()

    # Use school_id, class, and month filters
    school_id = request.GET.get("school_id")
    student_class = request.GET.get("class")
    month = request.GET.get("month")
    time_slot_id = request.GET.get("time_slot")

    if school_id:
        fees = fees.filter(school_id=school_id)
    if student_class:
        fees = fees.filter(student_class=student_class)
    if month:
        fees = fees.filter(month=month)

    # Filter by time_slot: look up which student IDs belong to that time slot
    if time_slot_id:
        student_ids = list(
            Student.objects.filter(time_slot_id=time_slot_id).values_list('id', flat=True)
        )
        fees = fees.filter(student_id__in=student_ids)

    fee_list = [{
        "id": fee.id,
        "student_name": fee.student_name,
        "school": fee.school,
        "school": fee.school.name if fee.school else "",  # ✅ FIXED HERE
        "student_class": fee.student_class,
        "monthly_fee": fee.monthly_fee,
        "month": fee.month,
        "total_fee": fee.total_fee,
        "paid_amount": fee.paid_amount,
        "balance_due": fee.balance_due,
        "payment_date": fee.payment_date,
        "date_received": fee.date_received,
        "status": fee.status,
        "student_id": fee.student_id
    } for fee in fees]

    return Response(fee_list)


@api_view(['GET'])
def fee_received_per_month(request):
    data = list(Fee.objects.values('school', 'month').annotate(total_fee=Sum('paid_amount')))
    # Lumpsum schools: received amount per invoice month (same row shape)
    data += [
        {'school': r['school_id'], 'month': r['month'], 'total_fee': r['total']}
        for r in SchoolInvoice.objects.values('school_id', 'month').annotate(total=Sum('paid_amount'))
    ]
    return Response(data)

@api_view(['DELETE'])
def delete_student(request, pk):
    try:
        student = Student.objects.get(pk=pk)
        student.delete()
        return Response({"message": "Student deleted successfully"}, status=204)
    except Student.DoesNotExist:
        return Response({"error": "Student not found"}, status=404)


from django.db.models import Count
from datetime import timedelta
from django.utils.timezone import now

@api_view(['GET'])
def new_registrations(request):
    thirty_days_ago = now() - timedelta(days=30)
    
    # ✅ Count students per school in DATABASE
    registrations = Student.objects.filter(
        date_of_registration__gte=thirty_days_ago,
        status='Active'
    ).values('school__name').annotate(
        count=Count('id')
    ).order_by('-count')
    
    data = [
        {
            'school': reg['school__name'] or 'Unknown',
            'count': reg['count']
        }
        for reg in registrations
    ]
    
    return Response(data)



def _generate_school_invoice(school_instance, month_str, force_overwrite):
    """
    Lumpsum (monthly_subscription) schools get ONE invoice per month instead of
    per-student fee rows. Class/student counts are snapshotted now.
    """
    from . import billing

    amount = school_instance.monthly_subscription_amount
    if not amount or amount <= 0:
        return Response({
            "error": "School is in Monthly Subscription mode but subscription amount is not set or invalid.",
            "action_required": "Set monthly_subscription_amount for this school."
        }, status=400)

    existing_invoice = SchoolInvoice.objects.filter(school=school_instance, month=month_str)
    legacy_rows = Fee.objects.filter(school=school_instance, month=month_str)
    if (existing_invoice.exists() or legacy_rows.exists()) and not force_overwrite:
        return Response({
            "warning": f"Records for {month_str} already exist.",
            "action_required": "Set 'force_overwrite' to True to replace."
        }, status=409)

    students_count, classes_count, class_names = billing.snapshot_school_counts(school_instance)
    if students_count == 0:
        return Response({
            "warning": f"No active students found for {school_instance.name}.",
            "records_created": 0
        }, status=200)

    total = Decimal(str(amount))
    with transaction.atomic():
        existing_invoice.delete()
        legacy_rows.delete()
        invoice = SchoolInvoice.objects.create(
            school=school_instance,
            month=month_str,
            invoice_no=billing.build_invoice_no(school_instance, month_str),
            total_amount=total,
            students_count=students_count,
            classes_count=classes_count,
            class_names=class_names,
            paid_amount=Decimal('0.00'),
            balance_due=total,
            status="Pending",
        )

    return Response({
        "message": f"✅ Invoice created for {school_instance.name} - {month_str}",
        "records_created": 1,
        "payment_mode": school_instance.payment_mode,
        "school_name": school_instance.name,
        "month": month_str,
        "invoice": billing.invoice_to_dict(invoice),
    }, status=201)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def create_new_month_fees(request):
    """
    Create monthly fee records for a school.
    - Per Student: one Fee row per active student using student.monthly_fee
    - Monthly Subscription (lumpsum): a single SchoolInvoice for the school
      (school name, classes covered, students enrolled, subscription amount)

    Permission: Admin or Teacher only
    """
    from .permissions import IsAdminOrTeacher, check_school_access
    from . import billing

    # Check permissions
    permission = IsAdminOrTeacher()
    if not permission.has_permission(request, None):
        return Response({
            "error": "Only administrators and teachers can create fee records."
        }, status=status.HTTP_403_FORBIDDEN)

    school_id = request.data.get("school_id")
    selected_month = request.data.get("month")
    force_overwrite = request.data.get("force_overwrite", False)

    # Check school access for teachers
    if school_id and not check_school_access(request.user, school_id):
        return Response({
            "error": "You don't have permission to create fees for this school."
        }, status=status.HTTP_403_FORBIDDEN)

    # Validation
    if not school_id:
        return Response({"error": "Missing school_id in request."}, status=400)

    try:
        school_instance = School.objects.get(id=school_id)
    except School.DoesNotExist:
        return Response({"error": "Invalid school_id provided."}, status=400)

    # Determine month
    if selected_month:
        month_str = selected_month
    else:
        latest_month, _, _ = billing.latest_billed_month(school_id)
        if latest_month:
            prev_month_date = datetime.strptime(latest_month, "%b-%Y")
            next_month = prev_month_date.month + 1
            next_year = prev_month_date.year
            if next_month > 12:
                next_month = 1
                next_year += 1
            month_str = datetime(next_year, next_month, 1).strftime("%b-%Y")
        else:
            month_str = datetime.now().strftime("%b-%Y")

    # Lumpsum schools: one invoice, no per-student rows
    if school_instance.payment_mode == 'monthly_subscription':
        return _generate_school_invoice(school_instance, month_str, force_overwrite)

    # Check for existing records
    existing = Fee.objects.filter(school_id=school_id, month=month_str)
    if existing.exists() and not force_overwrite:
        return Response({
            "warning": f"Records for {month_str} already exist.",
            "action_required": "Set 'force_overwrite' to True to replace."
        }, status=409)

    # Get active students
    active_students = Student.objects.filter(status="Active", school_id=school_id)
    student_count = active_students.count()

    if student_count == 0:
        return Response({
            "warning": f"No active students found for {school_instance.name}.",
            "records_created": 0
        }, status=200)

    # Delete existing if overwrite
    if force_overwrite:
        existing.delete()

    # Create fee records (each student pays their own monthly_fee)
    now = datetime.now()
    new_fees = []

    with transaction.atomic():
        for student in active_students:
            student_fee = student.monthly_fee

            new_fees.append(Fee(
                student_id=student.id,
                student_name=student.name,
                student_class=student.student_class,
                monthly_fee=student_fee,
                month=month_str,
                total_fee=student_fee,
                paid_amount=Decimal('0.00'),
                balance_due=student_fee,
                payment_date=now.strftime("%Y-%m-15"),
                status="Pending",
                school=school_instance
            ))

        Fee.objects.bulk_create(new_fees)

    # Response
    return Response({
        "message": f"✅ Fee records created for {school_instance.name} - {month_str}",
        "records_created": len(new_fees),
        "payment_mode": school_instance.payment_mode,
        "school_name": school_instance.name,
        "month": month_str,
    }, status=201)


# ---------------- Lumpsum school invoices ----------------

def _invoice_access_error(request, invoice):
    from .permissions import IsAdminOrTeacher, check_school_access
    if not IsAdminOrTeacher().has_permission(request, None):
        return Response({"error": "Only administrators and teachers can manage invoices."},
                        status=status.HTTP_403_FORBIDDEN)
    if not check_school_access(request.user, invoice.school_id):
        return Response({"error": "You don't have permission to access this school's invoices."},
                        status=status.HTTP_403_FORBIDDEN)
    return None


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def get_school_invoices(request):
    """
    GET /api/fees/invoices/?school_id=&month=
    Invoices for lumpsum schools (Admin: all schools; Teacher: assigned schools).
    """
    from .permissions import IsAdminOrTeacher, check_school_access
    from . import billing

    if not IsAdminOrTeacher().has_permission(request, None):
        return Response({"error": "Only administrators and teachers can view invoices."},
                        status=status.HTTP_403_FORBIDDEN)

    school_id = request.GET.get("school_id")
    month = request.GET.get("month")

    qs = SchoolInvoice.objects.select_related('school')
    if school_id:
        if not check_school_access(request.user, school_id):
            return Response([])
        qs = qs.filter(school_id=school_id)
    elif request.user.role == 'Teacher':
        qs = qs.filter(school_id__in=request.user.assigned_schools.values_list('id', flat=True))
    if month:
        qs = qs.filter(month=month)

    return Response([billing.invoice_to_dict(inv) for inv in qs])


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def update_school_invoice(request):
    """
    POST /api/fees/invoices/update/
    {"id": 1, "paid_amount": 5000}                  partial / explicit payment
    {"id": 1, "pay_in_full": true}                  received = payable, dated today
    {"id": 1, "date_received": "2026-10-05"}        date only (amount unchanged)
    """
    from . import billing

    try:
        invoice = SchoolInvoice.objects.select_related('school').get(id=request.data.get("id"))
    except (SchoolInvoice.DoesNotExist, ValueError, TypeError):
        return Response({"error": "Invoice not found"}, status=404)

    denied = _invoice_access_error(request, invoice)
    if denied:
        return denied

    data = request.data
    try:
        if data.get("pay_in_full"):
            paid_amount = invoice.total_amount
            if not data.get("date_received"):
                invoice.date_received = datetime.now().date()
        elif "paid_amount" in data:
            paid_amount = Decimal(str(data["paid_amount"]))
        else:
            paid_amount = invoice.paid_amount

        if data.get("date_received"):
            invoice.date_received = datetime.strptime(str(data["date_received"])[:10], "%Y-%m-%d").date()
    except Exception as e:
        return Response({"error": f"Invalid data: {e}"}, status=400)

    if paid_amount < 0 or paid_amount > invoice.total_amount:
        return Response({
            "error": f"Received amount must be between 0 and {invoice.total_amount}"
        }, status=400)

    billing.apply_payment(invoice, paid_amount)
    invoice.save()
    return Response({"message": "Invoice updated", "invoice": billing.invoice_to_dict(invoice)})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def delete_school_invoice(request):
    """POST /api/fees/invoices/delete/  {"id": 1}"""
    try:
        invoice = SchoolInvoice.objects.select_related('school').get(id=request.data.get("id"))
    except (SchoolInvoice.DoesNotExist, ValueError, TypeError):
        return Response({"error": "Invoice not found"}, status=404)

    denied = _invoice_access_error(request, invoice)
    if denied:
        return denied

    invoice.delete()
    return Response({"message": "Invoice deleted"})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def upload_student_image(request):
    """Uploads student images to Supabase Storage and sends progress email if student uploads"""

    if 'image' not in request.FILES:
        return Response({"error": "No image provided"}, status=400)

    image = request.FILES['image']
    student_id = request.data.get('student_id')
    session_date = request.data.get('session_date')

    if not student_id or not session_date:
        return Response({"error": "Student ID and Date are required"}, status=400)

    # Generate a unique filename
    ext = os.path.splitext(image.name)[1]  # Get file extension (.jpg, .png, etc.)
    unique_filename = f"{student_id}/{session_date}_{uuid.uuid4().hex}{ext}"

    try:
        # Upload to Supabase Storage - use "student-images" bucket for progress images
        STUDENT_IMAGES_BUCKET = "student-images"

        logger.info(f"Uploading image for student {student_id}, date {session_date}, filename: {unique_filename}")
        logger.info(f"Using bucket: {STUDENT_IMAGES_BUCKET}")

        response = supabase.storage.from_(STUDENT_IMAGES_BUCKET).upload(
            unique_filename, image.read()
        )

        logger.info(f"Supabase upload response: {response}")

        # Check for errors in response
        if isinstance(response, dict) and "error" in response:
            logger.error(f"Supabase upload error: {response}")
            return Response({"error": response["error"]["message"]}, status=500)

        # Generate a signed URL (valid for 7 days)
        signed_url_response = supabase.storage.from_(STUDENT_IMAGES_BUCKET).create_signed_url(
            unique_filename, 604800  # 7 days in seconds
        )

        logger.info(f"Signed URL response: {signed_url_response}")

        if isinstance(signed_url_response, dict) and "error" in signed_url_response:
            logger.error(f"Signed URL error: {signed_url_response}")
            return Response({"error": signed_url_response["error"]["message"]}, status=500)

        image_url = signed_url_response['signedURL']
        logger.info(f"Image uploaded successfully: {image_url}")

        # Initialize email result
        email_result = {
            'email_sent': False,
            'has_email': False,
            'email_message': None
        }

        # Check if the uploader is a Student and send progress email
        if request.user.role == 'Student':
            try:
                # Get student profile via the reverse relation
                student = request.user.student_profile

                # Get lesson plan for today's session
                lesson_plan = LessonPlan.objects.filter(
                    school=student.school,
                    student_class=student.student_class,
                    session_date=session_date
                ).first()

                # Send progress email (async)
                send_student_progress_email_task.delay(
                    student.id, session_date, image_url,
                    lesson_plan.id if lesson_plan else None
                )

                has_email = bool(getattr(student, 'user', None) and student.user.email)
                email_result = {
                    'email_sent': has_email,
                    'has_email': has_email,
                    'email_message': 'Email queued for delivery' if has_email else 'No email configured for this student'
                }

                logger.info(f"Progress email queued for student {student.name}")

            except Student.DoesNotExist:
                logger.warning(f"Student profile not found for user {request.user.username}")
                email_result['email_message'] = 'Student profile not linked'
            except Exception as e:
                logger.error(f"Error sending progress email: {str(e)}")
                email_result['email_message'] = f'Email error: {str(e)}'

        return Response({
            "message": "Image uploaded successfully",
            "image_url": image_url,
            "student_id": student_id,
            "date": session_date,
            **email_result
        }, status=201)

    except Exception as e:
        return Response({"error": str(e)}, status=500)
    


supabase = create_client(settings.SUPABASE_URL, settings.SUPABASE_KEY)

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def get_student_images(request):
    """
    Get student progress images from Supabase storage.

    Query params:
    - student_id: Required - the student's ID
    - session_date: Optional - specific date (YYYY-MM-DD) to fetch single day's image
    - month: Optional - month (YYYY-MM) to fetch all images for that month

    If neither session_date nor month provided, defaults to current month.
    Returns images sorted by date (newest first) with date metadata.
    """
    student_id = request.GET.get('student_id')
    session_date = request.GET.get('session_date')
    month = request.GET.get('month')

    if not student_id:
        return Response({"error": "student_id is required"}, status=400)

    try:
        # Get all images for the student from Supabase storage
        folder_path = f"{student_id}/"
        response = list_storage_folder(supabase, "student-images", folder_path)

        # Handle error response - response is a list when successful
        if isinstance(response, dict) and "error" in response:
            return Response({"error": response["error"]["message"]}, status=500)

        if not response:
            return Response({"images": [], "monthly_images": []})

        # Determine filter pattern
        if session_date:
            # Fetch single day's image (original behavior)
            filter_pattern = session_date
        elif month:
            # Fetch all images for the month
            filter_pattern = month
        else:
            # Default to current month
            from datetime import datetime
            filter_pattern = datetime.now().strftime('%Y-%m')

        # Filter files matching the pattern
        matching_files = [f for f in response if f.get('name', '').startswith(filter_pattern)]

        # Sort by filename (date) descending (newest first)
        matching_files.sort(key=lambda x: x.get('name', ''), reverse=True)

        # Generate signed URLs with date metadata
        images = []
        monthly_images = []

        for file in matching_files:
            filename = file.get('name', '')
            signed_url_response = supabase.storage.from_("student-images").create_signed_url(
                f"{folder_path}{filename}", 604800
            )

            # Extract date from filename (format: YYYY-MM-DD_uuid.jpg)
            date_str = filename.split('_')[0] if '_' in filename else None

            image_data = {
                "url": signed_url_response.get('signedURL') or signed_url_response.get('signedUrl'),
                "filename": filename,
                "date": date_str,
            }

            monthly_images.append(image_data)

            # For backward compatibility - also add raw signed URL to images array
            images.append(signed_url_response)

        return Response({
            "images": images,  # Backward compatible format
            "monthly_images": monthly_images  # New format with date metadata
        })

    except Exception as e:
        return Response({"error": str(e)}, status=500)



# API for reports

@permission_classes([IsAuthenticated])
def get_student_details(request):
    student_id = request.GET.get('student_id')

    if not student_id:
        return JsonResponse({"error": "student_id is required"}, status=400)

    try:
        student = Student.objects.get(id=student_id)
        data = {
            "name": student.name,
            "reg_num": student.reg_num,  # ✅ Corrected field
            "class": student.student_class,  # ✅ Direct string field
            "school": student.school.name  # ✅ Get only the school name, not the object
        }
        return JsonResponse(data, safe=False)
    except Student.DoesNotExist:
        return JsonResponse({"error": "Student not found"}, status=404)


@api_view(["GET"])
def debug_cors(request):
    referer = request.headers.get("Referer", "No Referer")
    origin = request.headers.get("Origin", "No Origin")
    return Response({"Referer": referer, "Origin": origin})


# ============================================
# ADD TO: backend/students/views.py
# Student Profile Photo Upload/Delete Views
# ============================================

# STEP 1: ADD THESE IMPORTS AT TOP (if not already present)
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from django.conf import settings
import os
import uuid

# For Supabase (if not already imported)
try:
    from supabase import create_client
except ImportError:
    pass


# ============================================
# HELPER FUNCTION - Supabase Client
# ============================================

def get_supabase_client():
    """Initialize Supabase client if configured"""
    try:
        from supabase import create_client
        supabase_url = os.environ.get('REACT_APP_SUPABASE_URL', getattr(settings, 'SUPABASE_URL', ''))
        supabase_key = os.environ.get('REACT_APP_SUPABASE_SEC_KEY', getattr(settings, 'SUPABASE_KEY', ''))
        
        if not supabase_url or not supabase_key:
            return None
        
        return create_client(supabase_url, supabase_key)
    except ImportError:
        return None
    except Exception as e:
        print(f"Warning: Could not initialize Supabase: {e}")
        return None


# ============================================
# STUDENT PHOTO UPLOAD VIEW
# ============================================

class StudentProfilePhotoUploadView(APIView):
    """
    POST: Upload student profile photo to Supabase
    Organizes photos in: students/{student_id}/profile.jpg
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        """Upload student profile photo"""
        # Verify user is a student
        if request.user.role != 'Student':
            return Response(
                {'error': 'Only students can access this endpoint'},
                status=status.HTTP_403_FORBIDDEN
            )
        
        try:
            # Get uploaded file
            photo = request.FILES.get('photo')
            if not photo:
                return Response(
                    {'error': 'No photo file provided'},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Initialize Supabase client
            supabase = get_supabase_client()
            if not supabase:
                return Response(
                    {'error': 'Supabase not configured'},
                    status=status.HTTP_500_INTERNAL_SERVER_ERROR
                )
            
            # Get student's registration number or ID for folder name
            student_identifier = f"student_{request.user.id}"
            
            # Try to get student object to use reg_num
            try:
                from .models import Student
                student = Student.objects.filter(user=request.user).first()
                if student and student.reg_num:
                    student_identifier = student.reg_num
            except Exception as e:
                print(f"Warning: Could not get student reg_num: {e}")
            
            # Use simple filename (will overwrite previous uploads for this student)
            file_extension = os.path.splitext(photo.name)[1] or '.jpg'
            filename = f"profile{file_extension}"
            
            # Organize in student-specific folder
            folder_path = f"students/{student_identifier}"
            full_path = f"{folder_path}/{filename}"
            
            bucket_name = getattr(settings, 'SUPABASE_BUCKET', 'profile-photos')
            
            # Read file content
            file_content = photo.read()
            
            # Delete old photo if exists (same path)
            if request.user.profile_photo_url:
                try:
                    # Extract path from URL
                    old_path = request.user.profile_photo_url.split('/public/')[-1]
                    if old_path.startswith(bucket_name):
                        old_path = old_path.replace(f"{bucket_name}/", "", 1)
                    
                    supabase.storage.from_(bucket_name).remove([old_path])
                    print(f"✅ Deleted old photo: {old_path}")
                except Exception as e:
                    print(f"Warning: Could not delete old photo: {e}")
            
            # Upload file (upsert to overwrite if exists)
            response = supabase.storage.from_(bucket_name).upload(
                path=full_path,
                file=file_content,
                file_options={
                    "content-type": photo.content_type,
                    "upsert": "true"  # Overwrite if exists
                }
            )
            
            # Get public URL
            public_url = supabase.storage.from_(bucket_name).get_public_url(full_path)
            
            # Update user profile
            request.user.profile_photo_url = public_url
            request.user.save()
            
            print(f"✅ Uploaded student photo to: {full_path}")
            
            return Response({
                'profile_photo_url': public_url,
                'message': 'Profile photo uploaded successfully'
            })
            
        except Exception as e:
            print(f"❌ Upload error: {str(e)}")
            return Response(
                {'error': f'Failed to upload photo: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )


# ============================================
# STUDENT PHOTO DELETE VIEW
# ============================================

class StudentProfilePhotoDeleteView(APIView):
    """
    DELETE: Delete student profile photo from Supabase
    """
    permission_classes = [IsAuthenticated]

    def delete(self, request):
        """Delete student profile photo"""
        # Verify user is a student
        if request.user.role != 'Student':
            return Response(
                {'error': 'Only students can access this endpoint'},
                status=status.HTTP_403_FORBIDDEN
            )
        
        try:
            if request.user.profile_photo_url:
                # Initialize Supabase client
                supabase = get_supabase_client()
                if supabase:
                    try:
                        bucket_name = getattr(settings, 'SUPABASE_BUCKET', 'profile-photos')
                        
                        # Extract path from URL
                        file_path = request.user.profile_photo_url.split('/public/')[-1]
                        if file_path.startswith(bucket_name):
                            file_path = file_path.replace(f"{bucket_name}/", "", 1)
                        
                        # Delete from Supabase
                        supabase.storage.from_(bucket_name).remove([file_path])
                        print(f"✅ Deleted photo: {file_path}")
                    except Exception as e:
                        print(f"Warning: Could not delete photo from Supabase: {e}")
                
                # Clear URL from user
                request.user.profile_photo_url = None
                request.user.save()
            
            return Response({'message': 'Profile photo deleted successfully'})
            
        except Exception as e:
            return Response(
                {'error': f'Failed to delete photo: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )


# ============================================
# STUDENT PHOTO DELETE VIEW
# ============================================

class StudentProfilePhotoDeleteView(APIView):
    """
    DELETE: Delete student profile photo from Supabase
    Only students can delete their own photo
    """
    permission_classes = [IsAuthenticated]

    def delete(self, request):
        """Delete student profile photo"""
        # Verify user is a student
        if request.user.role != 'Student':
            return Response(
                {'error': 'Only students can access this endpoint'},
                status=status.HTTP_403_FORBIDDEN
            )
        
        try:
            if request.user.profile_photo_url:
                # Initialize Supabase client
                supabase = get_supabase_client()
                if supabase:
                    try:
                        # Extract filename from URL
                        filename = request.user.profile_photo_url.split('/')[-1]
                        bucket_name = getattr(settings, 'SUPABASE_BUCKET', 'profile-photos')

                        # Delete from Supabase
                        supabase.storage.from_(bucket_name).remove([f"profile_photos/{filename}"])
                    except Exception as e:
                        print(f"Warning: Could not delete photo from Supabase: {e}")
                
                # Clear URL from user
                request.user.profile_photo_url = None
                request.user.save()
            
            return Response({'message': 'Profile photo deleted successfully'})
            
        except Exception as e:
            return Response(
                {'error': f'Failed to delete photo: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

class StudentProfileViewSet(viewsets.ModelViewSet):
    """
    ViewSet for student to manage their own profile.
    
    Endpoints:
    - GET /api/students/profile/ - Get student's profile
    - PUT /api/students/profile/ - Update entire profile
    - PATCH /api/students/profile/ - Partial update
    
    Permissions:
    - Only authenticated students can access
    - Students can only see/edit their own profile
    """
    
    permission_classes = [IsAuthenticated]
    serializer_class = StudentProfileSerializer
    http_method_names = ['get', 'put', 'patch', 'head', 'options']  # No delete
    
    def get_queryset(self):
        """
        Filter queryset to only return the current student's profile.
        """
        # Only return the student profile for the logged-in user
        return Student.objects.filter(user=self.request.user).select_related('user', 'school')
    
    def get_object(self):
        """
        Get the current student's profile.
        Ensures students can only access their own profile.
        """
        # Check if user is a student
        if self.request.user.role != 'Student':
            from rest_framework.exceptions import PermissionDenied
            raise PermissionDenied("Only students can access this endpoint.")
        
        # Get the student profile for this user
        try:
            return self.request.user.student_profile
        except Student.DoesNotExist:
            from rest_framework.exceptions import NotFound
            raise NotFound("Student profile not found.")
    
    def get_serializer_class(self):
        """
        Use detailed serializer for GET (includes fees/attendance),
        Use basic serializer for PUT/PATCH (for updates)
        """
        if self.action == 'retrieve':
            return StudentProfileDetailSerializer
        return StudentProfileSerializer
    
    def list(self, request, *args, **kwargs):
        """
        Override list to return single profile instead of array.
        Since students only have one profile, return it as an object.
        """
        instance = self.get_object()
        serializer = self.get_serializer(instance)
        return Response(serializer.data)
    
    def retrieve(self, request, *args, **kwargs):
        """
        Get the student's profile.
        """
        instance = self.get_object()
        serializer = self.get_serializer(instance)
        return Response(serializer.data)
    
    def update(self, request, *args, **kwargs):
        """
        Update the student's profile (PUT - full update).
        """
        partial = kwargs.pop('partial', False)
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        
        if serializer.is_valid():
            self.perform_update(serializer)
            
            # Return updated data with detailed serializer (includes fees/attendance)
            response_serializer = StudentProfileDetailSerializer(instance)
            return Response(response_serializer.data)
        
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    def partial_update(self, request, *args, **kwargs):
        """
        Partial update of student's profile (PATCH).
        """
        kwargs['partial'] = True
        return self.update(request, *args, **kwargs)


# ============================================
# KEEP YOUR EXISTING FUNCTION-BASED VIEW
# (for backward compatibility or other uses)
# ============================================

from rest_framework.decorators import api_view, permission_classes
from .models import Fee, Attendance

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def my_student_data(request):
    """
    LEGACY ENDPOINT (Optional - keep for backward compatibility)
    Returns the logged-in student's FULL profile.
    
    NOTE: Consider using StudentProfileViewSet instead for new code.
    """
    # 1. Role Check
    if request.user.role != 'Student':
        return Response({"error": "Access denied"}, status=403)

    # 2. Get the linked Student profile
    try:
        student = request.user.student_profile 
        user = request.user 
    except AttributeError:
        return Response({"error": "Student profile not found"}, status=404)

    # 3. Construct Data
    # Student.name is the single source of truth for student names
    data = {
        # --- FROM AUTH TABLE ---
        "user_id": user.id,
        "username": user.username,
        "email": user.email,

        # --- FROM STUDENT TABLE (name is source of truth) ---
        "name": student.name,
        "full_name": student.name if student.name and student.name != 'Unknown' else user.username,
        "id": student.id,
        "reg_num": student.reg_num,
        "school": student.school.name,
        "class": student.student_class,
        "phone": student.phone,
        "address": student.address,
        "date_of_birth": student.date_of_birth,
        "status": student.status,
        
        # Photo: User table (centralized)
        "profile_photo_url": user.profile_photo_url,

        # --- EXTRAS ---
        "fees": list(
            Fee.objects.filter(student_id=student.id)
            .values("month", "balance_due", "status")
            .order_by("-month")[:10]
        ),
        "attendance": list(
            Attendance.objects.filter(student=student)
            .values("session_date", "status")
            .order_by("-session_date")[:30]
        ),
    }

    return Response(data, status=200)



logger = logging.getLogger(__name__)


# ============================================
# STUDENT DASHBOARD HELPER FUNCTIONS
# ============================================

def calculate_learning_streak(student):
    """
    Calculate consecutive days of attendance (Present status).
    Counts backwards from the most recent attendance date.
    """
    from datetime import timedelta

    attendances = Attendance.objects.filter(
        student=student,
        status='Present'
    ).order_by('-session_date').values_list('session_date', flat=True)

    if not attendances:
        return 0

    streak = 0
    dates_list = list(attendances)

    if not dates_list:
        return 0

    # Start from the most recent attendance
    expected_date = dates_list[0]

    for att_date in dates_list:
        if att_date == expected_date:
            streak += 1
            expected_date = att_date - timedelta(days=1)
        elif att_date < expected_date:
            # Allow for gaps (weekends/holidays) - just count consecutive present days
            streak += 1
            expected_date = att_date - timedelta(days=1)
        else:
            break

    return streak


def _attendance_percentage_for_range(student, start_date, end_date):
    """Returns the Present-day percentage in [start_date, end_date], or None if no records exist."""
    total_days = Attendance.objects.filter(
        student=student,
        session_date__gte=start_date,
        session_date__lte=end_date
    ).count()

    if total_days == 0:
        return None

    present_days = Attendance.objects.filter(
        student=student,
        session_date__gte=start_date,
        session_date__lte=end_date,
        status='Present'
    ).count()

    return round((present_days / total_days) * 100)


def calculate_monthly_attendance(student):
    """
    Calculate attendance percentage for the current month.

    Falls back to the most recent month that actually has attendance records
    when the current month has none yet (e.g. the first few days of a new
    month before sessions resume) — otherwise "no data yet" was indistinguishable
    from "the student was marked absent every day", both showing as a flat 0%.
    Returns percentage (0-100).
    """
    from calendar import monthrange
    from django.utils import timezone

    today = timezone.now().date()
    first_of_month = today.replace(day=1)

    percentage = _attendance_percentage_for_range(student, first_of_month, today)
    if percentage is not None:
        return percentage

    latest = Attendance.objects.filter(student=student).order_by('-session_date').first()
    if not latest:
        return 0

    last_month_start = latest.session_date.replace(day=1)
    last_month_end = latest.session_date.replace(
        day=monthrange(latest.session_date.year, latest.session_date.month)[1]
    )
    fallback = _attendance_percentage_for_range(student, last_month_start, last_month_end)
    return fallback if fallback is not None else 0


def get_weekly_attendance(student):
    """
    Get attendance data for the current week (Monday to Sunday).
    Returns dict with days_attended, total_school_days, and daily breakdown.
    """
    from datetime import timedelta
    from django.utils import timezone

    today = timezone.now().date()
    # Get Monday of current week
    monday = today - timedelta(days=today.weekday())
    sunday = monday + timedelta(days=6)

    # Get school's assigned days
    school = student.school
    assigned_days = school.assigned_days if school.assigned_days else [0, 1, 2, 3, 4]  # Default Mon-Fri

    # Get attendance records for this week
    week_attendance = Attendance.objects.filter(
        student=student,
        session_date__gte=monday,
        session_date__lte=today
    ).values('session_date', 'status')

    attendance_dict = {att['session_date']: att['status'] for att in week_attendance}

    # Count days
    days_attended = sum(1 for att in week_attendance if att['status'] == 'Present')

    # Calculate total school days up to today
    total_school_days = sum(
        1 for i in range(min((today - monday).days + 1, 7))
        if (monday + timedelta(days=i)).weekday() in assigned_days
    )

    # Build daily breakdown
    day_names = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
    daily = []
    for i in range(7):
        day_date = monday + timedelta(days=i)
        if day_date.weekday() in assigned_days:
            status = attendance_dict.get(day_date, 'upcoming' if day_date > today else 'no_record')
            daily.append({
                'day': day_names[i],
                'date': day_date.isoformat(),
                'status': status,
                'is_school_day': True
            })

    return {
        'days_attended': days_attended,
        'total_school_days': total_school_days,
        'percentage': round((days_attended / total_school_days * 100) if total_school_days > 0 else 0),
        'daily': daily
    }


def get_today_topics(student):
    """
    Get topics learned today from the lesson plan.
    Returns list of topic strings.
    """
    from django.utils import timezone

    today = timezone.now().date()

    # Get today's attendance record with lesson plan
    attendance = Attendance.objects.filter(
        student=student,
        session_date=today
    ).select_related('lesson_plan').first()

    topics = []

    if attendance and attendance.lesson_plan:
        lesson_plan = attendance.lesson_plan
        # Get planned topics from the lesson plan
        if lesson_plan.planned_topic:
            # Split by common delimiters
            for line in lesson_plan.planned_topic.split('\n'):
                line = line.strip()
                if line and not line.startswith('---'):
                    topics.append(line)

        # Also get from M2M relationship if available
        planned_topics_qs = lesson_plan.planned_topics.all()
        for topic in planned_topics_qs:
            topics.append(topic.title)

    # Limit to 5 topics
    return topics[:5] if topics else []


def get_latest_teacher_note(student):
    """
    Get the most recent achieved_topic note from attendance (used as teacher's note).
    """
    attendance = Attendance.objects.filter(
        student=student,
        achieved_topic__isnull=False
    ).exclude(achieved_topic='').order_by('-session_date').first()

    if attendance and attendance.achieved_topic:
        return attendance.achieved_topic
    return None


def get_next_class_info(student):
    """
    Get information about the next scheduled class.
    Returns dict with date, time, and countdown info.
    """
    from django.utils import timezone
    from datetime import timedelta

    today = timezone.now().date()

    # Find next lesson plan for this student's class
    next_lesson = LessonPlan.objects.filter(
        school=student.school,
        student_class=student.student_class,
        session_date__gt=today
    ).order_by('session_date').first()

    if not next_lesson:
        return None

    # Calculate days until next class
    days_until = (next_lesson.session_date - today).days

    return {
        'date': next_lesson.session_date.isoformat(),
        'days_until': days_until,
        'topic': next_lesson.planned_topic[:100] if next_lesson.planned_topic else None
    }


def count_activities_completed(student):
    """
    Count total attendance sessions marked as Present (activities completed).
    """
    return Attendance.objects.filter(
        student=student,
        status='Present'
    ).count()


def get_total_activities(student):
    """
    Get total number of attendance records (all sessions).
    """
    return Attendance.objects.filter(student=student).count()


def get_this_week_learning(student):
    """
    Get learning topics for each day of the current week.
    """
    from datetime import timedelta
    from django.utils import timezone

    today = timezone.now().date()
    monday = today - timedelta(days=today.weekday())

    week_learning = []
    day_names = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']

    for i in range(7):
        day_date = monday + timedelta(days=i)

        attendance = Attendance.objects.filter(
            student=student,
            session_date=day_date
        ).select_related('lesson_plan').first()

        topic = None
        completed = False

        if attendance:
            completed = attendance.status == 'Present'
            if attendance.lesson_plan and attendance.lesson_plan.planned_topic:
                # Get first line of topic
                topic = attendance.lesson_plan.planned_topic.split('\n')[0].strip()[:50]

        if day_date <= today and day_date.weekday() in (student.school.assigned_days or [0, 1, 2, 3, 4]):
            week_learning.append({
                'day': day_names[i],
                'date': day_date.isoformat(),
                'topic': topic,
                'completed': completed
            })

    return week_learning


def get_student_badges(student):
    """
    Get all badges earned by the student.
    """
    from .models import StudentBadge

    badges = StudentBadge.objects.filter(
        student=student
    ).select_related('badge').values(
        'badge__name',
        'badge__icon',
        'badge__description',
        'badge__badge_type',
        'earned_at'
    )

    return list(badges)


def check_and_award_badges(student):
    """
    Check if student qualifies for any new badges and award them.
    Called after attendance is marked.
    """
    from .models import Badge, StudentBadge

    streak = calculate_learning_streak(student)

    # Get all badges the student doesn't have yet
    existing_badge_types = StudentBadge.objects.filter(
        student=student
    ).values_list('badge__badge_type', flat=True)

    # Check streak badges
    streak_badges = [
        ('streak_5', 5),
        ('streak_10', 10),
        ('streak_30', 30),
    ]

    for badge_type, required_streak in streak_badges:
        if badge_type not in existing_badge_types and streak >= required_streak:
            badge = Badge.objects.filter(badge_type=badge_type).first()
            if badge:
                StudentBadge.objects.create(student=student, badge=badge)


# ============================================
# STUDENT DASHBOARD ENDPOINT
# ============================================

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def my_student_data(request):
    """
    Returns the logged-in student's FULL profile with dashboard data.
    Includes learning streak, badges, attendance stats, and more.
    """
    # 1. Role Check
    if request.user.role != 'Student':
        return Response({"error": "Access denied"}, status=403)

    # 2. Get the linked Student profile
    try:
        # Assuming your User model has a related_name='student_profile' 
        # based on your previous code. If not, it might be request.user.students_student
        student = request.user.student_profile 
        user = request.user 
    except AttributeError:
        return Response({"error": "Student profile not found"}, status=404)

    # 3. Construct Data (Student.name is the single source of truth)
    data = {
        # --- FROM AUTH TABLE (students_customuser) ---
        "user_id": user.id,
        "username": user.username,
        "email": user.email,

        # --- FROM STUDENT TABLE (name is source of truth) ---
        "name": student.name,
        "full_name": student.name if student.name and student.name != 'Unknown' else user.username,
        "id": student.id,
        "reg_num": student.reg_num,
        "school": student.school.name,
        "school_id": student.school.id,
        "class": student.student_class,
        "phone": student.phone,
        "address": student.address,
        "status": student.status,
        "date_of_birth": student.date_of_birth.isoformat() if student.date_of_birth else None,

        # Photo
        "profile_photo_url": student.profile_photo_url,

        # --- DASHBOARD DATA ---
        # Learning streak (consecutive present days)
        "learning_streak": calculate_learning_streak(student),

        # Attendance percentage this month
        "attendance_percentage": calculate_monthly_attendance(student),

        # Weekly attendance (for weekly goal card)
        "weekly_attendance": get_weekly_attendance(student),

        # Badges earned
        "badges": get_student_badges(student),
        "badges_count": len(get_student_badges(student)),

        # Today's topics learned
        "today_learned": get_today_topics(student),

        # Teacher's latest note
        "teacher_note": get_latest_teacher_note(student),

        # Next class info
        "next_class": get_next_class_info(student),

        # Activity progress (attendance sessions)
        "activities_completed": count_activities_completed(student),
        "total_activities": get_total_activities(student),

        # This week's learning breakdown
        "this_week_learning": get_this_week_learning(student),

        # --- LEGACY DATA (for backward compatibility) ---
        "fees": list(
            Fee.objects.filter(student_id=student.id)
            .values("month", "balance_due", "status")
            .order_by("-month")[:10]
        ),
        "attendance": list(
            Attendance.objects.filter(student=student)
            .values("session_date", "status")
            .order_by("-session_date")[:30]
        ),
    }

    return Response(data, status=200)





@api_view(['POST'])
@permission_classes([IsAuthenticated])
def create_single_fee(request):
    """
    Create a single fee record for a specific student.
    Auto-fetches monthly_fee from the Student model.

    Endpoint: POST /api/fees/create-single/

    Permission: Admin or Teacher only

    Payload:
    {
        "student_id": 123,
        "month": "Dec-2024",
        "paid_amount": 0,  # optional, defaults to 0
    }
    """
    from .permissions import IsAdminOrTeacher

    # Check permissions
    permission = IsAdminOrTeacher()
    if not permission.has_permission(request, None):
        return Response({
            "error": "Only administrators and teachers can create fee records."
        }, status=status.HTTP_403_FORBIDDEN)

    try:
        student_id = request.data.get('student_id')
        month = request.data.get('month')
        paid_amount = request.data.get('paid_amount', 0)

        # Validation
        if not student_id or not month:
            return Response({
                'error': 'student_id and month are required'
            }, status=status.HTTP_400_BAD_REQUEST)

        # Validate student exists
        try:
            student = Student.objects.get(id=student_id)
        except Student.DoesNotExist:
            return Response({
                'error': 'Student not found'
            }, status=status.HTTP_404_NOT_FOUND)

        # Check school access for ONSITE students; check time_slot access for ONLINE students
        from .permissions import check_school_access, check_timeslot_access
        if student.student_subtype == 'ONLINE':
            if not check_timeslot_access(request.user, student):
                return Response({
                    "error": "You don't have permission to create fees for this online student. "
                             "They must be in one of your time slots."
                }, status=status.HTTP_403_FORBIDDEN)
        else:
            if student.school_id and not check_school_access(request.user, student.school_id):
                return Response({
                    "error": "You don't have permission to create fees for this student's school."
                }, status=status.HTTP_403_FORBIDDEN)

        # Check for existing fee record for this student/month
        existing_fee = Fee.objects.filter(
            student_id=student_id,
            month=month
        ).first()

        if existing_fee:
            return Response({
                'error': f'Fee record already exists for {student.name} in {month}',
                'existing_fee_id': existing_fee.id
            }, status=status.HTTP_409_CONFLICT)

        # Lumpsum schools are billed with one monthly invoice, not per-student rows
        student_school = student.school
        if student_school and student_school.payment_mode == 'monthly_subscription':
            return Response({
                'error': f'{student_school.name} is billed as a lumpsum subscription. '
                         f'Use "Create Monthly Records" to generate the school invoice instead of a student fee.'
            }, status=status.HTTP_400_BAD_REQUEST)

        fee_amount = Decimal(str(student.monthly_fee or 0))

        total_fee = float(fee_amount)
        paid_amount = float(paid_amount or 0)
        balance_due = total_fee - paid_amount
        
        # Determine status
        if balance_due <= 0:
            fee_status = 'Paid'
        elif paid_amount > 0:
            fee_status = 'Pending'
        else:
            fee_status = 'Pending'

        # Create fee record (matching existing create_new_month_fees structure)
        fee = Fee.objects.create(
            student_id=student.id,
            student_name=student.name,
            student_class=student.student_class,
            monthly_fee=fee_amount,
            month=month,
            total_fee=total_fee,
            paid_amount=paid_amount,
            balance_due=balance_due,
            payment_date=datetime.now().strftime("%Y-%m-15"),
            status=fee_status,
            school=student.school,
        )

        return Response({
            'message': f'Fee record created for {student.name}',
            'fee': {
                'id': fee.id,
                'student_id': fee.student_id,
                'student_name': fee.student_name,
                'student_class': fee.student_class,
                'monthly_fee': str(fee.monthly_fee),
                'month': fee.month,
                'total_fee': str(fee.total_fee),
                'paid_amount': str(fee.paid_amount),
                'balance_due': str(fee.balance_due),
                'status': fee.status,
            }
        }, status=status.HTTP_201_CREATED)

    except Exception as e:
        import traceback
        print(f"❌ Error in create_single_fee: {str(e)}")
        print(traceback.format_exc())
        return Response({
            'error': f'Failed to create fee record: {str(e)}'
        }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def delete_fees(request):
    """
    Delete one or more fee records.

    Endpoint: POST /api/fees/delete/

    Permission: Admin or Teacher only

    Payload:
    {
        "fee_ids": [1, 2, 3]
    }
    """
    from .permissions import IsAdminOrTeacher, check_school_access

    # Check permissions - Admins and Teachers can delete fees
    permission = IsAdminOrTeacher()
    if not permission.has_permission(request, None):
        return Response({
            "error": "Only administrators and teachers can delete fee records."
        }, status=status.HTTP_403_FORBIDDEN)

    try:
        fee_ids = request.data.get('fee_ids', [])

        print(f"🗑️ Delete request received for fee_ids: {fee_ids}")  # Debug log

        if not fee_ids:
            return Response({
                'error': 'No fee IDs provided'
            }, status=status.HTTP_400_BAD_REQUEST)

        # Validate all fees exist
        fees = Fee.objects.filter(id__in=fee_ids)
        found_ids = list(fees.values_list('id', flat=True))
        missing_ids = set(fee_ids) - set(found_ids)

        print(f"🔍 Found fees: {found_ids}, Missing: {missing_ids}")  # Debug log

        if missing_ids:
            return Response({
                'error': f'Some fee records not found: {list(missing_ids)}'
            }, status=status.HTTP_404_NOT_FOUND)

        # Permission check for teachers
        user = request.user
        if user.role == 'Teacher':
            allowed_school_ids = list(user.assigned_schools.values_list('id', flat=True))
            unauthorized = fees.exclude(school_id__in=allowed_school_ids)
            if unauthorized.exists():
                return Response({
                    'error': 'You do not have permission to delete some of these records'
                }, status=status.HTTP_403_FORBIDDEN)

        # Delete fees
        with transaction.atomic():
            deleted_count, _ = fees.delete()

        print(f"✅ Successfully deleted {deleted_count} fee records")  # Debug log

        return Response({
            'message': f'Successfully deleted {deleted_count} fee record(s)',
            'deleted_count': deleted_count,
            'deleted_ids': fee_ids
        }, status=status.HTTP_200_OK)

    except Exception as e:
        import traceback
        print(f"❌ Error in delete_fees: {str(e)}")
        print(traceback.format_exc())
        return Response({
            'error': f'Failed to delete fee records: {str(e)}'
        }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def my_progress(request):
    """
    Get comprehensive progress data for the logged-in student.
    Includes attendance summary, today's lesson plan, and recent progress history.

    Query params:
    - date: Target date (YYYY-MM-DD), defaults to today
    - days: Number of days for history, defaults to 7

    Returns:
    {
        "student": { id, name, school, class },
        "attendance_summary": { month_name, total_school_days, present_days, absent_days, percentage, today_status },
        "today_lesson": { date, planned_topic, achieved_topic, teacher_name },
        "recent_progress": [{ date, attendance_status, achieved_topic, has_image, image_url }, ...]
    }
    """
    try:
        # 1. Role Check
        if request.user.role != 'Student':
            return Response({"error": "Only students can access this endpoint"}, status=403)

        # 2. Get the linked Student profile
        try:
            student = request.user.student_profile
        except AttributeError:
            return Response({"error": "Student profile not found"}, status=404)

        # 3. Parse parameters
        from datetime import datetime, timedelta
        from calendar import monthrange

        target_date_str = request.GET.get('date')
        days_param = request.GET.get('days', '7')
        try:
            days = int(days_param) if days_param else 7
        except (ValueError, TypeError):
            days = 7

        if target_date_str:
            try:
                target_date = datetime.strptime(target_date_str, '%Y-%m-%d').date()
            except ValueError:
                return Response({"error": "Invalid date format. Use YYYY-MM-DD"}, status=400)
        else:
            target_date = timezone.now().date()

        # 4. Build student info
        student_info = {
            "id": student.id,
            "name": student.name,
            "school": student.school.name,
            "school_id": student.school.id,
            "class": student.student_class,
        }

        # 5. Get attendance summary for current month — falls back to the most
        # recent month with actual records if the target month has none yet, but
        # only for the default "today" case (no explicit ?date=), since an
        # explicitly requested historical month coming back empty is a
        # legitimate answer, not something to paper over.
        first_day_of_month = target_date.replace(day=1)
        last_day_of_month = target_date.replace(day=monthrange(target_date.year, target_date.month)[1])

        month_attendance = Attendance.objects.filter(
            student=student,
            session_date__gte=first_day_of_month,
            session_date__lte=last_day_of_month
        )

        summary_month_date = target_date

        if not target_date_str and not month_attendance.exists():
            latest = Attendance.objects.filter(student=student).order_by('-session_date').first()
            if latest:
                first_day_of_month = latest.session_date.replace(day=1)
                last_day_of_month = latest.session_date.replace(
                    day=monthrange(latest.session_date.year, latest.session_date.month)[1]
                )
                month_attendance = Attendance.objects.filter(
                    student=student,
                    session_date__gte=first_day_of_month,
                    session_date__lte=last_day_of_month
                )
                summary_month_date = latest.session_date

        present_days = month_attendance.filter(status='Present').count()
        absent_days = month_attendance.filter(status='Absent').count()
        total_school_days = present_days + absent_days

        # Get today's attendance status — always reflects the real target_date,
        # even when the summary above fell back to a previous month with data.
        today_attendance = Attendance.objects.filter(student=student, session_date=target_date).first()
        today_status = today_attendance.status if today_attendance else "Not Marked"

        attendance_summary = {
            "month_name": summary_month_date.strftime('%B %Y'),
            "total_school_days": total_school_days,
            "present_days": present_days,
            "absent_days": absent_days,
            "percentage": round((present_days / total_school_days * 100), 1) if total_school_days > 0 else 0,
            "today_status": today_status,
        }

        # 6. Get today's lesson plan for the student's school and class
        today_lesson_plan = LessonPlan.objects.filter(
            school=student.school,
            student_class=student.student_class,
            session_date=target_date
        ).first()

        today_lesson = None
        if today_lesson_plan:
            # Get the planned topic - prefer M2M topics, fallback to text field
            planned_topic = today_lesson_plan._build_planned_topic_from_fks()
            if not planned_topic:
                planned_topic = today_lesson_plan.planned_topic or ""

            # Get achieved topic from attendance record (specific to student) or lesson plan
            achieved_topic = ""
            if today_attendance and today_attendance.achieved_topic:
                achieved_topic = today_attendance.achieved_topic
            elif today_lesson_plan.achieved_topic:
                achieved_topic = today_lesson_plan.achieved_topic

            today_lesson = {
                "date": target_date.isoformat(),
                "planned_topic": planned_topic,
                "achieved_topic": achieved_topic,
                "teacher_name": today_lesson_plan.teacher.get_full_name() or today_lesson_plan.teacher.username,
            }

        # 7. Get recent progress (last N days)
        start_date = target_date - timedelta(days=days - 1)

        # Get attendance records for the date range
        recent_attendance = Attendance.objects.filter(
            student=student,
            session_date__gte=start_date,
            session_date__lte=target_date
        ).order_by('-session_date')

        # Get lesson plans for the date range
        recent_lessons = LessonPlan.objects.filter(
            school=student.school,
            student_class=student.student_class,
            session_date__gte=start_date,
            session_date__lte=target_date
        ).order_by('-session_date')

        # Convert to dict for easy lookup
        attendance_dict = {a.session_date: a for a in recent_attendance}

        # Get images for the date range from Supabase
        images_dict = {}
        try:
            folder_path = f"{student.id}/"
            response = list_storage_folder(supabase, "student-images", folder_path)

            if isinstance(response, list):
                for file in response:
                    filename = file.get('name', '')
                    if '_' in filename:
                        date_str = filename.split('_')[0]
                        try:
                            file_date = datetime.strptime(date_str, '%Y-%m-%d').date()
                            if start_date <= file_date <= target_date:
                                signed_url = supabase.storage.from_("student-images").create_signed_url(
                                    f"{folder_path}{filename}", 604800
                                )
                                images_dict[file_date] = signed_url.get('signedURL') or signed_url.get('signedUrl')
                        except ValueError:
                            continue
        except Exception as e:
            logger.warning(f"Error fetching images for student {student.id}: {str(e)}")

        # Build recent progress list - ONLY for dates that have lesson plans
        recent_progress = []
        for lesson in recent_lessons:
            single_date = lesson.session_date
            attendance = attendance_dict.get(single_date)
            image_url = images_dict.get(single_date)

            # Get achieved topic - from attendance or lesson plan
            achieved_topic = ""
            if attendance and attendance.achieved_topic:
                achieved_topic = attendance.achieved_topic
            elif lesson.achieved_topic:
                achieved_topic = lesson.achieved_topic

            # Get planned topic for display
            planned_topic = lesson._build_planned_topic_from_fks()
            if not planned_topic:
                planned_topic = lesson.planned_topic or ""

            recent_progress.append({
                "date": single_date.isoformat(),
                "attendance_status": attendance.status if attendance else "Not Marked",
                "planned_topic": planned_topic,
                "achieved_topic": achieved_topic,
                "has_image": image_url is not None,
                "image_url": image_url,
            })

        return Response({
            "student": student_info,
            "attendance_summary": attendance_summary,
            "today_lesson": today_lesson,
            "recent_progress": recent_progress,
        })

    except Exception as e:
        logger.error(f"Error in my_progress: {str(e)}")
        import traceback
        logger.error(traceback.format_exc())
        return Response({"error": f"Server error: {str(e)}"}, status=500)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def my_progress_images(request):
    """
    Get the logged-in student's own activity/progress images for a given month.

    Self-scoped equivalent of reports.get_student_progress_images: resolves
    student_id from the authenticated user rather than accepting it as a
    param, so a student can only ever see their own photos.

    GET /api/students/my-progress-images/?month=YYYY-MM
    """
    if request.user.role != 'Student':
        return Response({"error": "Only students can access this endpoint"}, status=403)

    try:
        student = request.user.student_profile
    except AttributeError:
        return Response({"error": "Student profile not found"}, status=404)

    month = request.GET.get('month')
    if not month:
        return Response({"error": "month is required (format: YYYY-MM)"}, status=400)

    from .utils import fetch_progress_images_for_student

    images = fetch_progress_images_for_student(student.id, month)
    if images is None:
        return Response({"error": "Failed to fetch images"}, status=500)

    return Response({"progress_images": images})


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def weekly_check_in(request):
    """
    POST /api/students/check-in/ - Record a check-in for the current week (Mon-Sun).
    Idempotent: get_or_create on (user, this week's Monday) — repeat opens in the
    same week are silent no-ops. The week boundary is always computed server-side
    from the server clock, never trusted from the client.

    GET /api/students/check-in/ - Read the current streak without recording a
    check-in (for display-only use, e.g. re-fetching on pull-to-refresh).

    Returns: {"current_streak": int, "longest_streak": int, "checked_in_this_week": bool}
    """
    today = timezone.now().date()
    this_monday = today - timedelta(days=today.weekday())

    if request.method == 'POST':
        WeeklyCheckIn.objects.get_or_create(user=request.user, week_start_date=this_monday)

    checkin_weeks = set(
        WeeklyCheckIn.objects.filter(user=request.user).values_list('week_start_date', flat=True)
    )

    # Current streak counts back from this week if already checked in, otherwise
    # from last week — so the streak doesn't appear broken before the user has
    # had a chance to check in yet during an still-ongoing week.
    checked_in_this_week = this_monday in checkin_weeks
    cursor = this_monday if checked_in_this_week else this_monday - timedelta(weeks=1)
    current_streak = 0
    while cursor in checkin_weeks:
        current_streak += 1
        cursor -= timedelta(weeks=1)

    # Longest streak ever: longest run of consecutive weekly entries in history.
    sorted_weeks = sorted(checkin_weeks)
    longest_streak = 0
    run = 0
    prev_week = None
    for week in sorted_weeks:
        run = run + 1 if prev_week is not None and week == prev_week + timedelta(weeks=1) else 1
        longest_streak = max(longest_streak, run)
        prev_week = week

    return Response({
        'current_streak': current_streak,
        'longest_streak': longest_streak,
        'checked_in_this_week': checked_in_this_week,
    })


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def my_narrative(request):
    """
    GET /api/students/my-narrative/?month=YYYY-MM

    Returns the logged-in student's cached AI-generated monthly narrative, if
    one has been generated. Never generates on demand — narratives are
    produced by a monthly Celery job (reports.tasks.generate_monthly_narratives).
    For the current/future month (not yet processed), this cleanly returns
    generated=False rather than an error.
    """
    if request.user.role != 'Student':
        return Response({"error": "Only students can access this endpoint"}, status=403)

    try:
        student = request.user.student_profile
    except AttributeError:
        return Response({"error": "Student profile not found"}, status=404)

    month = request.GET.get('month')
    if not month:
        return Response({"error": "month is required (format: YYYY-MM)"}, status=400)

    from reports.models import MonthlyNarrative

    narrative = MonthlyNarrative.objects.filter(student=student, month=month).first()
    if not narrative:
        return Response({"generated": False, "narrative": None, "month": month})

    return Response({
        "generated": True,
        "narrative": narrative.narrative,
        "month": month,
        "generated_at": narrative.generated_at,
    })


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def online_student_dashboard(request):
    """
    Consolidated dashboard data for ONLINE subtype students.

    Returns all dashboard data in a single response:
    - student profile
    - enrolled books with per-book progress
    - continue_learning (most recently accessed book + topic)
    - learning streak (days with topic completions)
    - recent_activity (last 5 completed topics)
    - recent_quizzes (last 3 quiz attempts)
    - fees (same shape as my-data)
    - badges

    Access: Student role + ONLINE subtype only → 403 otherwise.
    """
    try:
        # 1. Role check
        if request.user.role != 'Student':
            return Response({"error": "Only students can access this endpoint"}, status=403)

        # 2. Student profile
        try:
            student = request.user.student_profile
        except AttributeError:
            return Response({"error": "Student profile not found"}, status=404)

        # 3. Subtype check
        if student.student_subtype != 'ONLINE':
            return Response({"error": "This endpoint is only available for Online students"}, status=403)

        # 4. Imports
        from datetime import datetime, timedelta
        from courses.models import CourseEnrollment, TopicProgress, QuizAttempt

        today = timezone.now().date()

        # 5. Student info
        profile_photo_url = None
        try:
            from supabase import create_client as _sc
            from django.conf import settings as _s
            _supa = _sc(_s.SUPABASE_URL, _s.SUPABASE_KEY)
            filename = f"student_{student.id}.jpg"
            profile_photo_url = _supa.storage.from_("profile-photos").get_public_url(filename)
        except Exception:
            pass

        student_info = {
            "id": student.id,
            "name": student.name,
            "reg_num": student.reg_num,
            "school": student.school.name,
            "school_id": student.school.id,
            "student_class": student.student_class,
            "status": student.status,
            "photo_url": profile_photo_url,
        }

        # 6. Enrolled books (active enrollments)
        enrollments = (
            CourseEnrollment.objects
            .filter(student=student, status='active')
            .select_related('course', 'last_topic')
            .order_by('-last_accessed_at')
        )

        enrolled_books = []
        for enrollment in enrollments:
            book = enrollment.course
            total_topics = book.topics.filter(is_required=True).count()
            completed_topics = enrollment.topic_progress.filter(status='completed').count()
            progress_pct = enrollment.get_progress_percentage()

            last_topic_data = None
            if enrollment.last_topic:
                last_topic_data = {
                    "id": enrollment.last_topic.id,
                    "title": enrollment.last_topic.title,
                }

            enrolled_books.append({
                "enrollment_id": enrollment.id,
                "book_id": book.id,
                "title": book.title,
                "cover_url": book.cover.url if book.cover else None,
                "status": enrollment.status,
                "progress_percent": progress_pct,
                "total_topics": total_topics,
                "completed_topics": completed_topics,
                "last_topic": last_topic_data,
                "last_accessed_at": enrollment.last_accessed_at.isoformat() if enrollment.last_accessed_at else None,
            })

        # 7. Continue learning — most recently accessed enrollment
        continue_learning = None
        if enrolled_books:
            most_recent = enrolled_books[0]
            continue_learning = {
                "enrollment_id": most_recent["enrollment_id"],
                "book_id": most_recent["book_id"],
                "book_title": most_recent["title"],
                "topic_id": most_recent["last_topic"]["id"] if most_recent["last_topic"] else None,
                "topic_title": most_recent["last_topic"]["title"] if most_recent["last_topic"] else None,
            }

        # 8. Learning streak — count distinct days in last 30 with at least one topic completion
        thirty_days_ago = today - timedelta(days=30)
        completion_dates = (
            TopicProgress.objects
            .filter(
                enrollment__student=student,
                status='completed',
                completed_at__date__gte=thirty_days_ago,
                completed_at__isnull=False,
            )
            .values_list('completed_at__date', flat=True)
            .distinct()
            .order_by('-completed_at__date')
        )

        # Current streak: count consecutive days ending today/yesterday
        streak_dates = sorted(set(completion_dates), reverse=True)
        current_streak = 0
        if streak_dates:
            expected = today
            for d in streak_dates:
                if d == expected:
                    current_streak += 1
                    expected = expected - timedelta(days=1)
                elif d == expected - timedelta(days=1):
                    # Allow yesterday as start
                    current_streak += 1
                    expected = d - timedelta(days=1)
                else:
                    break

        learning_streak = {
            "current_days": current_streak,
            "active_days_last_30": len(streak_dates),
        }

        # 9. Recent activity — last 5 completed topics
        recent_topic_progress = (
            TopicProgress.objects
            .filter(
                enrollment__student=student,
                status='completed',
                completed_at__isnull=False,
            )
            .select_related('topic', 'enrollment__course')
            .order_by('-completed_at')[:5]
        )

        recent_activity = [
            {
                "topic_id": tp.topic.id,
                "topic_title": tp.topic.title,
                "book_title": tp.enrollment.course.title,
                "completed_at": tp.completed_at.isoformat(),
                "time_spent_minutes": round(tp.time_spent_seconds / 60, 1) if tp.time_spent_seconds else 0,
            }
            for tp in recent_topic_progress
        ]

        # 10. Recent quizzes — last 3 completed quiz attempts
        recent_quiz_attempts = (
            QuizAttempt.objects
            .filter(
                enrollment__student=student,
                completed_at__isnull=False,
            )
            .select_related('quiz__topic', 'enrollment__course')
            .order_by('-completed_at')[:3]
        )

        recent_quizzes = [
            {
                "quiz_id": qa.quiz.id,
                "topic_title": qa.quiz.topic.title if qa.quiz.topic else None,
                "book_title": qa.enrollment.course.title,
                "score": float(qa.score) if qa.score is not None else None,
                "passed": qa.passed,
                "completed_at": qa.completed_at.isoformat(),
            }
            for qa in recent_quiz_attempts
        ]

        # 11. Fees — last 10 fee records for this student
        fee_records = Fee.objects.filter(
            student_id=student.id
        ).order_by('-month')[:10]

        fees = [
            {
                "month": f.month,
                "total_fee": float(f.total_fee),
                "paid_amount": float(f.paid_amount),
                "balance_due": float(f.balance_due),
                "status": f.status,
                "payment_date": f.payment_date.isoformat() if f.payment_date else None,
            }
            for f in fee_records
        ]

        # 12. Badges
        badges = get_student_badges(student)

        return Response({
            "student": student_info,
            "enrolled_books": enrolled_books,
            "continue_learning": continue_learning,
            "learning_streak": learning_streak,
            "recent_activity": recent_activity,
            "recent_quizzes": recent_quizzes,
            "fees": fees,
            "badges": badges,
        })

    except Exception as e:
        logger.error(f"Error in online_student_dashboard: {str(e)}")
        import traceback
        logger.error(traceback.format_exc())
        return Response({"error": f"Server error: {str(e)}"}, status=500)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def get_fee_defaulters(request):
    """Get students with unpaid fees for N consecutive months."""
    from django.db.models import Count, Sum
    from dateutil.relativedelta import relativedelta
    from datetime import date

    months_threshold = int(request.query_params.get('months', 3))
    school_id = request.query_params.get('school_id')

    # Get last N months
    now = date.today()
    month_strings = []
    for i in range(months_threshold):
        d = now - relativedelta(months=i)
        month_strings.append(d.strftime('%b-%Y'))

    query = Fee.objects.filter(
        month__in=month_strings,
        status__in=['Pending', 'Overdue'],
        balance_due__gt=0
    )
    if school_id:
        query = query.filter(school_id=school_id)

    defaulters = query.values(
        'student_id', 'student_name', 'student_class', 'school__name'
    ).annotate(
        unpaid_months=Count('id'),
        total_due=Sum('balance_due')
    ).filter(
        unpaid_months__gte=months_threshold
    ).order_by('-total_due')

    # Lumpsum schools: unpaid invoices in each of the last N months
    invoice_query = SchoolInvoice.objects.filter(
        month__in=month_strings,
        status__in=['Pending', 'Overdue'],
        balance_due__gt=0,
    )
    if school_id:
        invoice_query = invoice_query.filter(school_id=school_id)
    school_defaulters = invoice_query.values('school_id', 'school__name').annotate(
        unpaid_months=Count('id'),
        total_due=Sum('balance_due'),
    ).filter(unpaid_months__gte=months_threshold).order_by('-total_due')

    return Response({
        "defaulters": list(defaulters),
        "count": defaulters.count(),
        "school_defaulters": list(school_defaulters),
        "school_defaulters_count": school_defaulters.count(),
        "months_checked": months_threshold,
        "months": month_strings
    })


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def compare_fee_months(request):
    """Compare fee collection between two months."""
    from django.db.models import Sum, Count, Q

    month1 = request.query_params.get('month1')
    month2 = request.query_params.get('month2')
    school_id = request.query_params.get('school_id')

    if not month1 or not month2:
        return Response({"error": "Both month1 and month2 are required"}, status=400)

    def get_stats(month):
        query = Fee.objects.filter(month=month)
        if school_id:
            query = query.filter(school_id=school_id)
        stats = query.aggregate(
            total_fee=Sum('total_fee'),
            total_paid=Sum('paid_amount'),
            total_balance=Sum('balance_due'),
            total_records=Count('id'),
            paid_count=Count('id', filter=Q(status='Paid')),
            pending_count=Count('id', filter=Q(status__in=['Pending', 'Overdue']))
        )
        stats['month'] = month

        # Lumpsum invoices count as one record per enrolled student
        inv = SchoolInvoice.objects.filter(month=month)
        if school_id:
            inv = inv.filter(school_id=school_id)
        inv_stats = inv.aggregate(
            total_fee=Sum('total_amount'),
            total_paid=Sum('paid_amount'),
            total_balance=Sum('balance_due'),
            records=Sum('students_count'),
            paid_records=Sum('students_count', filter=Q(status='Paid')),
            pending_records=Sum('students_count', filter=Q(status__in=['Pending', 'Overdue'])),
        )
        stats['total_fee'] = (stats['total_fee'] or 0) + (inv_stats['total_fee'] or 0)
        stats['total_paid'] = (stats['total_paid'] or 0) + (inv_stats['total_paid'] or 0)
        stats['total_balance'] = (stats['total_balance'] or 0) + (inv_stats['total_balance'] or 0)
        stats['total_records'] = (stats['total_records'] or 0) + (inv_stats['records'] or 0)
        stats['paid_count'] = (stats['paid_count'] or 0) + (inv_stats['paid_records'] or 0)
        stats['pending_count'] = (stats['pending_count'] or 0) + (inv_stats['pending_records'] or 0)

        total_fee = float(stats['total_fee'] or 0)
        total_paid = float(stats['total_paid'] or 0)
        stats['recovery_rate'] = round(total_paid / total_fee * 100, 1) if total_fee > 0 else 0
        return stats

    stats1 = get_stats(month1)
    stats2 = get_stats(month2)

    diff = {
        'collection_change': float(stats2.get('total_paid') or 0) - float(stats1.get('total_paid') or 0),
        'recovery_change': stats2['recovery_rate'] - stats1['recovery_rate'],
        'student_change': (stats2.get('total_records') or 0) - (stats1.get('total_records') or 0),
    }

    return Response({
        "month1": stats1,
        "month2": stats2,
        "comparison": diff
    })


# ============================================
# TIME SLOT MANAGEMENT
# ============================================

@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def time_slot_list(request):
    """
    GET  /api/time-slots/           — list time slots (Admin: all; Teacher: their own)
    POST /api/time-slots/           — create a time slot
        Admin: can specify any teacher
        Teacher: auto-assigned as teacher (must be assigned to the school)
    """
    user = request.user

    if request.method == 'GET':
        school_id = request.GET.get('school_id')
        qs = TimeSlot.objects.select_related('school', 'teacher__user')

        if user.role == 'Admin':
            if school_id:
                qs = qs.filter(school_id=school_id)
        elif user.role == 'Teacher':
            try:
                teacher_profile = user.teacher_profile
            except Exception:
                return Response({"error": "Teacher profile not found"}, status=400)
            qs = qs.filter(teacher=teacher_profile)
            if school_id:
                qs = qs.filter(school_id=school_id)
        else:
            return Response({"error": "Permission denied"}, status=403)

        serializer = TimeSlotSerializer(qs, many=True)
        return Response(serializer.data)

    elif request.method == 'POST':
        if user.role not in ['Admin', 'Teacher']:
            return Response({"error": "Permission denied"}, status=403)

        data = request.data.copy()

        if user.role == 'Teacher':
            try:
                teacher_profile = user.teacher_profile
            except Exception:
                return Response({"error": "Teacher profile not found"}, status=400)
            # Teachers are auto-assigned as the teacher of the slot
            data['teacher'] = teacher_profile.id
            # Verify teacher is assigned to the school
            school_id = data.get('school')
            if school_id and not user.assigned_schools.filter(id=school_id).exists():
                return Response(
                    {"error": "You are not assigned to this school."},
                    status=403
                )

        serializer = TimeSlotSerializer(data=data)
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data, status=201)
        return Response(serializer.errors, status=400)


@api_view(['GET', 'PUT', 'PATCH', 'DELETE'])
@permission_classes([IsAuthenticated])
def time_slot_detail(request, pk):
    """
    GET    /api/time-slots/<pk>/   — retrieve a single time slot
    PUT    /api/time-slots/<pk>/   — full update
    PATCH  /api/time-slots/<pk>/   — partial update
    DELETE /api/time-slots/<pk>/   — delete (Admin only)
    """
    user = request.user

    try:
        time_slot = TimeSlot.objects.select_related('school', 'teacher__user').get(pk=pk)
    except TimeSlot.DoesNotExist:
        return Response({"error": "Time slot not found"}, status=404)

    # Permission check: Teacher can only manage their own slots
    if user.role == 'Teacher':
        try:
            teacher_profile = user.teacher_profile
        except Exception:
            return Response({"error": "Teacher profile not found"}, status=400)
        if time_slot.teacher != teacher_profile:
            return Response({"error": "You can only manage your own time slots."}, status=403)
    elif user.role != 'Admin':
        return Response({"error": "Permission denied"}, status=403)

    if request.method == 'GET':
        serializer = TimeSlotSerializer(time_slot)
        return Response(serializer.data)

    elif request.method in ['PUT', 'PATCH']:
        partial = request.method == 'PATCH'
        data = request.data.copy()
        # Teachers cannot reassign the teacher field
        if user.role == 'Teacher':
            data.pop('teacher', None)
        serializer = TimeSlotSerializer(time_slot, data=data, partial=partial)
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data)
        return Response(serializer.errors, status=400)

    elif request.method == 'DELETE':
        if user.role != 'Admin':
            return Response({"error": "Only admins can delete time slots."}, status=403)
        time_slot.delete()
        return Response(status=204)