from datetime import date, timedelta
from decimal import Decimal

from rest_framework import status
from rest_framework.test import APITestCase

from employees.models import SalarySlip
from monitoring.models import (
    TeacherEvaluation,
    MonitoringVisit,
)
from students.models import CustomUser, School


# ============================================
# HELPERS
# ============================================

def make_user(username, role):
    return CustomUser.objects.create_user(
        username=username,
        password='testpass123',
        role=role,
    )


def make_school(name='Test School'):
    return School.objects.create(name=name)


# ============================================
# Salary Slip Monitoring Snapshot (Phase 1)
# ============================================

class SalarySlipMonitoringSnapshotTests(APITestCase):
    def setUp(self):
        self.admin = make_user('admin_salary_monitoring', 'Admin')
        self.bdm = make_user('bdm_salary_monitoring', 'BDM')
        self.teacher = make_user('teacher_salary_monitoring', 'Teacher')
        self.school = make_school('Salary Monitoring School')
        self.school.teachers.add(self.teacher)
        self.teacher.assigned_schools.add(self.school)
        self.base_date = date(2026, 4, 15)

    def _make_visit(self, *, visit_date, bdm=None, status='completed'):
        return MonitoringVisit.objects.create(
            school=self.school,
            bdm=bdm or self.bdm,
            visit_date=visit_date,
            status=status,
            purpose='Salary slip monitoring snapshot test',
        )

    def _make_eval(self, visit, score):
        return TeacherEvaluation.objects.create(
            visit=visit,
            teacher=self.teacher,
            normalized_score=Decimal(str(score)),
        )

    def _salary_payload(self, *, from_date, till_date, payment_date=None):
        payment_date = payment_date or till_date
        return {
            'teacher': self.teacher.id,
            'from_date': from_date.isoformat(),
            'till_date': till_date.isoformat(),
            'payment_date': payment_date.isoformat(),
            'company_name': 'EARLY BIRD KODER KIDS PVT LTD',
            'employee_name': self.teacher.get_full_name() or self.teacher.username,
            'employee_id_snapshot': '',
            'title': 'Teacher',
            'schools': self.school.name,
            'date_of_joining': None,
            'bank_name': 'HBL',
            'account_title': self.teacher.get_full_name() or self.teacher.username,
            'account_number': '1234567890',
            'basic_salary': '50000.00',
            'no_of_days': 30,
            'normalized_days': 30,
            'prorated_salary': '50000.00',
            'earnings_snapshot': [],
            'deductions_snapshot': [],
            'total_earnings': '50000.00',
            'total_deductions': '0.00',
            'net_pay': '50000.00',
            'line_spacing': '1.5',
        }

    def test_preview_teacher_rows_use_average_score_per_visit(self):
        visit = self._make_visit(visit_date=self.base_date)
        self._make_eval(visit, '60.00')
        self._make_eval(visit, '80.00')

        self.client.force_authenticate(user=self.admin)
        response = self.client.get(
            '/employees/salary-slips/monitoring-lines/',
            {
                'teacher_id': self.teacher.id,
                'from_date': date(2026, 4, 1).isoformat(),
                'till_date': date(2026, 4, 30).isoformat(),
            },
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['monitoring_visits_count'], 1)
        self.assertAlmostEqual(response.data['monitoring_visits_snapshot'][0]['score'], 70.0, places=2)

    def test_preview_bdm_rows_have_blank_score(self):
        self._make_visit(visit_date=self.base_date, bdm=self.bdm)
        self._make_visit(visit_date=self.base_date + timedelta(days=1), bdm=self.bdm)

        self.client.force_authenticate(user=self.bdm)
        response = self.client.get(
            '/employees/salary-slips/monitoring-lines/',
            {
                'from_date': date(2026, 4, 1).isoformat(),
                'till_date': date(2026, 4, 30).isoformat(),
            },
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['monitoring_visits_count'], 2)
        for row in response.data['monitoring_visits_snapshot']:
            self.assertIsNone(row['score'])

    def test_salary_slip_snapshot_persists_and_refreshes_on_update(self):
        visit1 = self._make_visit(visit_date=self.base_date)
        self._make_eval(visit1, '90.00')

        self.client.force_authenticate(user=self.admin)
        create_response = self.client.post(
            '/employees/salary-slips/create/',
            self._salary_payload(from_date=date(2026, 4, 1), till_date=date(2026, 4, 30)),
            format='json',
        )

        self.assertEqual(create_response.status_code, status.HTTP_201_CREATED)
        slip_id = create_response.data['id']
        self.assertEqual(create_response.data['monitoring_visits_count'], 1)

        # Add another visit after slip generation; historical snapshot should stay unchanged until update
        visit2 = self._make_visit(visit_date=self.base_date + timedelta(days=1))
        self._make_eval(visit2, '70.00')

        detail_before = self.client.get(f'/employees/salary-slips/{slip_id}/', format='json')
        self.assertEqual(detail_before.status_code, status.HTTP_200_OK)
        self.assertEqual(detail_before.data['monitoring_visits_count'], 1)

        update_response = self.client.put(
            f'/employees/salary-slips/{slip_id}/',
            {'payment_date': date(2026, 4, 30).isoformat()},
            format='json',
        )
        self.assertEqual(update_response.status_code, status.HTTP_200_OK)
        self.assertEqual(update_response.data['monitoring_visits_count'], 2)

        slip = SalarySlip.objects.get(id=slip_id)
        self.assertEqual(slip.monitoring_visits_count, 2)
        self.assertEqual(len(slip.monitoring_visits_snapshot), 2)



# ============================================
# Salary Slip: next-month default + month filter
# ============================================

class SalarySlipNextMonthTests(APITestCase):
    URL = '/employees/salary-slips/next-month/'

    def setUp(self):
        self.admin = make_user('admin_next_month', 'Admin')
        self.teacher = make_user('teacher_next_month', 'Teacher')
        self.other = make_user('other_next_month', 'Teacher')

    def _slip(self, teacher, from_date, till_date):
        return SalarySlip.objects.create(
            teacher=teacher,
            from_date=from_date,
            till_date=till_date,
            payment_date=till_date,
            employee_name=teacher.username,
        )

    def test_no_slips_defaults_to_current_month(self):
        from django.utils import timezone
        self.client.force_authenticate(user=self.admin)
        response = self.client.get(self.URL, {'teacher_id': self.teacher.id})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['month'], timezone.localdate().strftime('%Y-%m'))
        self.assertIsNone(response.data['last_slip_month'])

    def test_month_after_latest_slip_of_that_employee(self):
        self._slip(self.teacher, date(2026, 9, 1), date(2026, 9, 30))
        self._slip(self.teacher, date(2026, 10, 1), date(2026, 10, 31))
        # A later slip for someone else must not affect this teacher
        self._slip(self.other, date(2027, 2, 1), date(2027, 2, 28))

        self.client.force_authenticate(user=self.admin)
        response = self.client.get(self.URL, {'teacher_id': self.teacher.id})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['month'], '2026-11')
        self.assertEqual(response.data['last_slip_month'], '2026-10')

    def test_december_rolls_over_to_january(self):
        self._slip(self.teacher, date(2026, 12, 1), date(2026, 12, 31))
        self.client.force_authenticate(user=self.admin)
        response = self.client.get(self.URL, {'teacher_id': self.teacher.id})
        self.assertEqual(response.data['month'], '2027-01')

    def test_slip_spilling_into_next_month_counts_as_its_start_month(self):
        # February's slip ending on Mar 2 must not make March look paid
        self._slip(self.teacher, date(2026, 2, 1), date(2026, 3, 2))
        self.client.force_authenticate(user=self.admin)
        response = self.client.get(self.URL, {'teacher_id': self.teacher.id})
        self.assertEqual(response.data['month'], '2026-03')
        self.assertEqual(response.data['last_slip_month'], '2026-02')

    def test_admin_must_pass_teacher_id(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.get(self.URL)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_teacher_cannot_query_someone_else(self):
        self.client.force_authenticate(user=self.teacher)
        response = self.client.get(self.URL, {'teacher_id': self.other.id})
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_list_month_filter(self):
        self._slip(self.teacher, date(2026, 9, 1), date(2026, 9, 30))
        october = self._slip(self.teacher, date(2026, 10, 1), date(2026, 10, 31))
        self.client.force_authenticate(user=self.admin)
        response = self.client.get(
            '/employees/salary-slips/',
            {'teacher_id': self.teacher.id, 'month': '2026-10'},
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual([row['id'] for row in response.data], [october.id])


# ============================================
# Salary Slip: performance snapshot saved with the slip
# ============================================

class SalarySlipPerformanceSnapshotTests(APITestCase):
    def setUp(self):
        self.admin = make_user('admin_slip_perf', 'Admin')
        self.teacher = make_user('teacher_slip_perf', 'Teacher')
        self.bdm = make_user('bdm_slip_perf', 'BDM')
        school = make_school('Slip Perf School')
        school.assigned_days = [0, 2]
        school.save()
        self.teacher.assigned_schools.add(school)

    def _payload(self, user):
        return {
            'teacher': user.id, 'from_date': '2026-06-01', 'till_date': '2026-06-30',
            'payment_date': '2026-07-01', 'employee_name': user.username, 'basic_salary': '1000.00',
            'net_pay': '1000.00', 'working_days_snapshot': [],
        }

    def test_teacher_slip_saves_performance(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.post('/employees/salary-slips/create/', self._payload(self.teacher), format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        snap = response.data['performance_snapshot']
        self.assertEqual(snap['teacher']['teacher_id'], self.teacher.id)
        self.assertEqual(snap['period']['start'], '2026-06-01')
        self.assertIn('measures', snap['teacher'])

    def test_non_teacher_slip_has_no_performance(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.post('/employees/salary-slips/create/', self._payload(self.bdm), format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['performance_snapshot'], {})

    def test_client_cannot_write_performance_snapshot(self):
        self.client.force_authenticate(user=self.admin)
        payload = {**self._payload(self.bdm), 'performance_snapshot': {'teacher': {'overall_score': 100}}}
        response = self.client.post('/employees/salary-slips/create/', payload, format='json')
        self.assertEqual(response.data['performance_snapshot'], {})
