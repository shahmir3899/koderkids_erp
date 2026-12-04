from datetime import date, datetime, time, timedelta

from django.test import SimpleTestCase, TestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from employees.models import TeacherProfile
from reports.models import StudentReportGenerationEvent
from students.models import (
    Attendance, CustomUser, LessonPlan, School, Student, StudentImage, TeacherAttendance,
)
from tasks.models import Task

from . import scoring
from .defaults import DEFAULT_BANDS, DEFAULT_WEIGHTS
from .models import PerformanceSettings
from .service import compute

# June 2026: Mondays 1, 8, 15, 22, 29 and Wednesdays 3, 10, 17, 24 -> 9 working days
JUNE = (date(2026, 6, 1), date(2026, 6, 30))
AFTER_JUNE = date(2026, 7, 20)   # well past the report deadline
MON, WED = 0, 2


def aware(d, hh=10, mm=0):
    return timezone.make_aware(datetime.combine(d, time(hh, mm)))


def june_days(weekdays=(MON, WED)):
    d, out = JUNE[0], []
    while d <= JUNE[1]:
        if d.weekday() in weekdays:
            out.append(d)
        d += timedelta(days=1)
    return out


# ============================================
# Pure scoring maths
# ============================================

class ScoringMathTests(SimpleTestCase):
    def test_measure_score_is_credit_over_due_capped(self):
        self.assertIsNone(scoring.measure_score(0, 0))
        self.assertEqual(scoring.measure_score(10, 7.5), 75.0)
        self.assertEqual(scoring.measure_score(2, 5), 100.0)

    def test_non_applicable_measure_rescales_weights(self):
        scores = {'a': 80.0, 'b': None, 'c': 100.0}
        overall, effective = scoring.combine(scores, {'a': 50, 'b': 25, 'c': 25})
        self.assertIsNone(effective['b'])
        self.assertAlmostEqual(effective['a'], 66.6667, places=3)
        self.assertAlmostEqual(overall, 80 * 2 / 3 + 100 / 3, places=4)

    def test_zero_weight_measure_is_left_out(self):
        overall, effective = scoring.combine({'a': 50.0, 'b': 0.0}, {'a': 100, 'b': 0})
        self.assertEqual(overall, 50.0)
        self.assertIsNone(effective['b'])

    def test_nothing_applicable_gives_no_score(self):
        overall, _ = scoring.combine({'a': None}, {'a': 100})
        self.assertIsNone(overall)

    def test_bands(self):
        self.assertEqual(scoring.band_for(90, DEFAULT_BANDS)['key'], 'excellent')
        self.assertEqual(scoring.band_for(89.9, DEFAULT_BANDS)['key'], 'good')
        self.assertEqual(scoring.band_for(12, DEFAULT_BANDS)['key'], 'needs_attention')
        self.assertIsNone(scoring.band_for(None, DEFAULT_BANDS))

    def test_competition_ranking(self):
        ranks = scoring.competition_rank({1: 90.0, 2: 80.0, 3: 80.0, 4: 70.0, 5: None})
        self.assertEqual(ranks, {1: 1, 2: 2, 3: 2, 4: 4, 5: None})

    def test_quickest_wins_orders_by_points_lost(self):
        wins = scoring.quickest_wins({'a': 50.0, 'b': 90.0, 'c': 100.0}, {'a': 20, 'b': 50, 'c': 30})
        self.assertEqual([w['key'] for w in wins], ['a', 'b'])
        self.assertEqual(wins[0]['points'], 10.0)

    def test_validate_weights(self):
        self.assertEqual(scoring.validate_weights(DEFAULT_WEIGHTS), [])
        self.assertEqual(scoring.validate_weights({**DEFAULT_WEIGHTS, 'tasks': 6}), [])   # relative
        self.assertTrue(scoring.validate_weights({'nope': 100}))
        self.assertTrue(scoring.validate_weights({**DEFAULT_WEIGHTS, 'tasks': -5}))
        self.assertTrue(scoring.validate_weights({k: 0 for k in DEFAULT_WEIGHTS}))

    def test_default_weights_switch_off_checkins_and_scale_to_100(self):
        self.assertEqual(DEFAULT_WEIGHTS['weekly_checkin'], 0)
        self.assertEqual(DEFAULT_WEIGHTS['own_attendance'], 0)
        scaled = scoring.normalised_weights(DEFAULT_WEIGHTS)
        self.assertAlmostEqual(sum(scaled.values()), 100.0)
        self.assertAlmostEqual(scaled['lesson_plans'], 20 * 100 / 75)

    def test_validate_bands(self):
        self.assertEqual(scoring.validate_bands(DEFAULT_BANDS), [])
        self.assertTrue(scoring.validate_bands([{'key': 'x', 'label': 'X', 'min': 50}]))


# ============================================
# Measures (through compute)
# ============================================

class MeasureTestBase(TestCase):
    def setUp(self):
        self.school = School.objects.create(name='Perf School', assigned_days=[MON, WED], start_time=time(9, 0))
        self.teacher = self.make_teacher('perf_teacher')
        self.students = {
            '1': self.make_student('S1', '1'),
            '2': self.make_student('S2', '2'),
        }

    _reg = 0

    def make_teacher(self, username, school=None):
        user = CustomUser.objects.create_user(username=username, password='x', role='Teacher',
                                              first_name=username)
        user.assigned_schools.add(school or self.school)
        return user

    def make_student(self, name, cls, school=None):
        MeasureTestBase._reg += 1
        student = Student.objects.create(name=name, reg_num=f'PERF-{MeasureTestBase._reg}',
                                         school=school or self.school, student_class=cls)
        # date_of_registration is auto_now_add (real today); move it before June
        Student.objects.filter(id=student.id).update(date_of_registration=date(2026, 1, 1))
        student.refresh_from_db()
        return student

    def mark(self, d, cls, teacher=None, created=None, topic='Loops'):
        row = Attendance.objects.create(student=self.students[cls], session_date=d, status='Present',
                                        teacher=teacher or self.teacher, achieved_topic=topic)
        Attendance.objects.filter(id=row.id).update(created_at=created or aware(d))

    def plan(self, d, cls, teacher=None, created=None):
        row = LessonPlan.objects.create(session_date=d, teacher=teacher or self.teacher,
                                        school=self.school, student_class=cls)
        LessonPlan.objects.filter(id=row.id).update(created_at=created or aware(d - timedelta(days=1)))

    def report(self, today=AFTER_JUNE, start=JUNE[0], end=JUNE[1]):
        return compute(start, end, today=today)

    def measure(self, report, key, teacher=None):
        teacher = teacher or self.teacher
        row = next(r for r in report['teachers'] if r['teacher_id'] == teacher.id)
        return next(m for m in row['measures'] if m['key'] == key)

    def row(self, report, teacher=None):
        teacher = teacher or self.teacher
        return next(r for r in report['teachers'] if r['teacher_id'] == teacher.id)


class SessionMeasureTests(MeasureTestBase):
    def test_new_classes_are_due_every_working_day(self):
        m = self.measure(self.report(), 'lesson_plans')
        self.assertEqual(m['due'], 18)   # 9 working days x 2 classes
        self.assertEqual(m['done'], 0)
        self.assertEqual(m['score'], 0.0)

    def test_lesson_plan_on_time_full_late_half(self):
        days = june_days()
        self.plan(days[0], '1')                                    # day before: on time
        self.plan(days[1], '1', created=aware(days[1] + timedelta(days=2)))  # after: late
        m = self.measure(self.report(), 'lesson_plans')
        self.assertEqual((m['on_time'], m['late'], m['due']), (1, 1, 18))
        self.assertEqual(m['credit'], 1.5)
        self.assertIn('late', {item['status'] for item in m['missed']})
        # missing items are listed before late ones
        self.assertEqual(m['missed'][0]['status'], 'missing')
        self.assertEqual(m['missed'][-1]['status'], 'late')

    def test_attendance_marked_same_day_full_next_day_half(self):
        days = june_days()
        self.mark(days[0], '1')
        self.mark(days[1], '1', created=aware(days[2]))
        m = self.measure(self.report(), 'attendance_marked')
        self.assertEqual((m['on_time'], m['late']), (1, 1))

    def test_every_class_every_assigned_day_like_the_wizard(self):
        # Even if class 2 has only ever met on Mondays, it is due on every assigned day.
        for d in june_days((MON,)):
            self.mark(d, '2')
        m = self.measure(self.report(), 'attendance_marked')
        self.assertEqual(m['due'], 18)
        self.assertEqual(m['done'], 5)

    def test_class_with_no_active_students_is_not_due(self):
        Student.objects.filter(id=self.students['2'].id).update(status='Left')
        m = self.measure(self.report(), 'attendance_marked')
        self.assertEqual(m['due'], 9)

    def test_session_recorded_by_other_teacher_is_theirs_unrecorded_is_both(self):
        other = self.make_teacher('perf_other')
        days = june_days()
        self.mark(days[0], '1', teacher=other)
        report = self.report()
        mine = self.measure(report, 'attendance_marked')
        theirs = self.measure(report, 'attendance_marked', teacher=other)
        self.assertEqual(mine['due'], 17)      # the one other recorded is not mine
        self.assertEqual(theirs['due'], 18)
        self.assertEqual(theirs['done'], 1)

    def test_student_registered_after_month_has_no_report_due(self):
        Student.objects.filter(id=self.students['2'].id).update(date_of_registration=date(2026, 7, 2))
        m = self.measure(self.report(), 'student_reports')
        self.assertEqual(m['due'], 1)

    def test_joining_date_excludes_earlier_days(self):
        profile, _ = TeacherProfile.objects.get_or_create(user=self.teacher)
        profile.date_of_joining = date(2026, 6, 15)
        profile.save()
        m = self.measure(self.report(), 'attendance_marked')
        self.assertEqual(m['due'], 2 * 5)   # 15, 17, 22, 24, 29 x 2 classes

    def test_only_days_up_to_today_count_and_today_is_grace(self):
        # today = Wed 10 June: due days are 1, 3, 8 (10 is today, not yet done -> left out)
        m = self.measure(self.report(today=date(2026, 6, 10)), 'attendance_marked')
        self.assertEqual(m['due'], 3 * 2)
        self.mark(date(2026, 6, 10), '1')   # done today -> counts
        m = self.measure(self.report(today=date(2026, 6, 10)), 'attendance_marked')
        self.assertEqual((m['due'], m['done']), (7, 1))

    def test_topic_and_images_only_for_held_sessions(self):
        days = june_days()
        self.mark(days[0], '1', topic='Loops')
        self.mark(days[1], '1', topic='')
        StudentImage.objects.create(student=self.students['1'], session_date=days[0], image_url='https://x/y.png')
        report = self.report()
        topic = self.measure(report, 'topic_achieved')
        images = self.measure(report, 'progress_images')
        self.assertEqual((topic['due'], topic['done']), (2, 1))
        self.assertEqual((images['due'], images['done']), (2, 1))

    def test_no_sessions_held_drops_topic_and_images(self):
        report = self.report()
        self.assertFalse(self.measure(report, 'topic_achieved')['applicable'])
        self.assertFalse(self.measure(report, 'progress_images')['applicable'])


class OwnAttendanceTests(MeasureTestBase):
    def checkin(self, d, hh, mm, status_value='present'):
        row = TeacherAttendance.objects.create(teacher=self.teacher, school=self.school, date=d,
                                               status=status_value)
        TeacherAttendance.objects.filter(id=row.id).update(login_time=aware(d, hh, mm))

    def test_on_time_late_out_of_range_and_missing(self):
        days = june_days()
        self.checkin(days[0], 9, 10)                        # within 15 min grace -> full
        self.checkin(days[1], 9, 40)                        # late -> half
        self.checkin(days[2], 8, 50, 'out_of_range')        # half
        m = self.measure(self.report(), 'own_attendance')
        self.assertEqual(m['due'], 9)
        self.assertEqual((m['on_time'], m['late']), (1, 2))
        self.assertEqual(m['credit'], 2.0)
        self.assertEqual(m['missed_total'], 2 + 6)          # 2 late + 6 missing

    def test_no_start_time_means_any_check_in_is_on_time(self):
        self.school.start_time = None
        self.school.save()
        self.checkin(june_days()[0], 13, 0)
        m = self.measure(self.report(), 'own_attendance')
        self.assertEqual(m['on_time'], 1)


class StudentReportTests(MeasureTestBase):
    def event(self, student, by, generated_at, month='2026-06'):
        row = StudentReportGenerationEvent.objects.create(
            event_type='single_pdf', generated_by=by, student=student, school=self.school,
            student_class=student.student_class, period_mode='month', period_month=month,
            period_start=JUNE[0], period_end=JUNE[1],
        )
        StudentReportGenerationEvent.objects.filter(id=row.id).update(generated_at=generated_at)

    def test_month_still_running_leaves_missing_reports_out(self):
        m = self.measure(self.report(today=date(2026, 6, 25)), 'student_reports')
        self.assertEqual(m['due'], 0)
        self.assertFalse(m['applicable'])

    def test_month_ended_counts_all_reports_even_before_deadline(self):
        # 5 July: June is over, so both June reports are due (deadline is 10 July)
        self.event(self.students['1'], self.teacher, aware(date(2026, 7, 3)))
        m = self.measure(self.report(today=date(2026, 7, 5)), 'student_reports')
        self.assertEqual((m['due'], m['on_time'], m['missed_total']), (2, 1, 1))

    def test_after_deadline_done_on_time_late_and_missing(self):
        self.event(self.students['1'], self.teacher, aware(date(2026, 7, 3)))
        self.event(self.students['2'], self.teacher, aware(date(2026, 7, 15)))   # after Jul 10
        m = self.measure(self.report(), 'student_reports')
        self.assertEqual((m['due'], m['on_time'], m['late']), (2, 1, 1))

    def test_report_by_another_teacher_is_not_due(self):
        other = self.make_teacher('perf_reporter')
        self.event(self.students['1'], other, aware(date(2026, 7, 3)))
        m = self.measure(self.report(), 'student_reports')
        self.assertEqual((m['due'], m['done']), (1, 0))

    def test_partial_month_period_has_no_report_due(self):
        m = self.measure(self.report(start=date(2026, 6, 1), end=date(2026, 6, 20)), 'student_reports')
        self.assertEqual(m['due'], 0)


class TaskAndOverallTests(MeasureTestBase):
    def test_checkins_off_by_default(self):
        report = self.report()
        self.assertFalse(self.measure(report, 'weekly_checkin')['applicable'])
        # geo check-in is still computed (for when it's switched back on) but not scored
        own = self.measure(report, 'own_attendance')
        self.assertFalse(own['applicable'])
        self.assertEqual(own['due'], 9)

    def test_no_tasks_drops_measure_and_rescales(self):
        report = self.report()
        tasks = self.measure(report, 'tasks')
        self.assertFalse(tasks['applicable'])
        total = sum(m['effective_weight'] or 0 for m in self.row(report)['measures'])
        self.assertAlmostEqual(total, 100.0, places=1)

    def test_task_late_is_half_and_future_not_due(self):
        admin = CustomUser.objects.create_user(username='perf_admin', password='x', role='Admin')
        Task.objects.create(title='On time', assigned_to=self.teacher, assigned_by=admin, status='completed',
                            due_date=aware(date(2026, 6, 10), 17), completed_date=aware(date(2026, 6, 9)))
        Task.objects.create(title='Late', assigned_to=self.teacher, assigned_by=admin, status='completed',
                            due_date=aware(date(2026, 6, 10), 17), completed_date=aware(date(2026, 6, 12)))
        Task.objects.create(title='Missed', assigned_to=self.teacher, assigned_by=admin, status='pending',
                            due_date=aware(date(2026, 6, 11), 17))
        m = self.measure(self.report(), 'tasks')
        self.assertEqual((m['due'], m['on_time'], m['late']), (3, 1, 1))
        self.assertEqual(m['score'], 50.0)

    def test_teacher_without_schools_is_unranked(self):
        lonely = CustomUser.objects.create_user(username='perf_lonely', password='x', role='Teacher')
        report = self.report()
        row = self.row(report, lonely)
        self.assertIsNone(row['overall_score'])
        self.assertIsNone(row['rank'])

    def test_rank_is_across_all_teachers_even_when_filtered(self):
        other = self.make_teacher('perf_better')
        for d in june_days():
            self.mark(d, '1', teacher=other)
        report = compute(*JUNE, teacher_ids=[self.teacher.id], today=AFTER_JUNE)
        self.assertEqual(len(report['teachers']), 1)
        self.assertEqual(report['teachers'][0]['rank'], 2)
        self.assertEqual(report['out_of'], 2)


# ============================================
# API & permissions
# ============================================

class PerformanceApiTests(APITestCase):
    def setUp(self):
        self.school = School.objects.create(name='Api School', assigned_days=[MON, WED])
        self.admin = CustomUser.objects.create_user(username='api_admin', password='x', role='Admin')
        self.teacher = CustomUser.objects.create_user(username='api_teacher', password='x', role='Teacher')
        self.other = CustomUser.objects.create_user(username='api_other', password='x', role='Teacher')
        for t in (self.teacher, self.other):
            t.assigned_schools.add(self.school)

    def test_admin_list_has_all_teachers_without_missed_items(self):
        self.client.force_authenticate(self.admin)
        response = self.client.get('/api/performance/', {'month': '2026-06'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual({r['teacher_id'] for r in response.data['teachers']}, {self.teacher.id, self.other.id})
        self.assertNotIn('missed', response.data['teachers'][0]['measures'][0])

    def test_teacher_cannot_see_list_or_someone_elses_detail(self):
        self.client.force_authenticate(self.teacher)
        self.assertEqual(self.client.get('/api/performance/').status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.client.get(f'/api/performance/{self.other.id}/').status_code,
                         status.HTTP_403_FORBIDDEN)

    def test_my_returns_only_own_row_and_respects_rank_setting(self):
        self.client.force_authenticate(self.teacher)
        response = self.client.get('/api/performance/my/', {'month': '2026-06'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['teacher']['teacher_id'], self.teacher.id)
        self.assertNotIn('teachers', response.data)

        settings_row = PerformanceSettings.load()
        settings_row.show_rank_to_teachers = False
        settings_row.save()
        response = self.client.get('/api/performance/my/', {'month': '2026-06'})
        self.assertIsNone(response.data['teacher']['rank'])

    def test_admin_detail(self):
        self.client.force_authenticate(self.admin)
        response = self.client.get(f'/api/performance/{self.teacher.id}/', {'month': '2026-06'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['teacher']['teacher_id'], self.teacher.id)
        self.assertIn('missed', response.data['teacher']['measures'][0])

    def test_bad_period_is_400(self):
        self.client.force_authenticate(self.admin)
        self.assertEqual(self.client.get('/api/performance/', {'month': 'June'}).status_code, 400)
        self.assertEqual(self.client.get('/api/performance/', {'start': '2026-01-01', 'end': '2026-06-30'})
                         .status_code, 400)

    def test_config_weights_validated(self):
        self.client.force_authenticate(self.admin)
        bad = {**DEFAULT_WEIGHTS, 'tasks': -1}
        response = self.client.put('/api/performance/config/', {'weights': bad}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        good = {**DEFAULT_WEIGHTS, 'tasks': 10, 'weekly_checkin': 5}
        response = self.client.put('/api/performance/config/', {'weights': good}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['weights']['weekly_checkin'], 5)
        self.assertEqual(PerformanceSettings.load().updated_by, self.admin)

    def test_teacher_cannot_change_config_but_can_read_explainer(self):
        self.client.force_authenticate(self.teacher)
        self.assertEqual(self.client.put('/api/performance/config/', {}, format='json').status_code, 403)
        response = self.client.get('/api/performance/explainer/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # weekly check-in and geo check-in are weight 0 by default, so they aren't explained
        self.assertEqual(len(response.data['measures']), 6)
        self.assertAlmostEqual(sum(m['weight'] for m in response.data['measures']), 100, delta=0.5)


# ============================================
# Snapshots (monthly freeze)
# ============================================

from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError

from .models import PerformanceSnapshot
from .snapshots import final_after, freeze_due_month, freeze_month, report_for


class SnapshotTests(MeasureTestBase):
    def test_final_after_is_month_end_plus_deadline(self):
        self.assertEqual(final_after(date(2026, 6, 1)), date(2026, 7, 11))

    def test_freeze_due_month_waits_for_report_deadline_and_runs_once(self):
        self.assertEqual(freeze_due_month(date(2026, 7, 10)), (date(2026, 6, 1), None))
        month, count = freeze_due_month(date(2026, 7, 11))
        self.assertEqual((month, count), (date(2026, 6, 1), 1))
        self.assertEqual(freeze_due_month(date(2026, 7, 12)), (date(2026, 6, 1), None))   # already frozen

    def test_frozen_month_is_read_back_and_does_not_drift(self):
        self.mark(june_days()[0], '1')
        freeze_month(date(2026, 6, 1), today=AFTER_JUNE)
        snap = PerformanceSnapshot.objects.get(teacher=self.teacher)
        self.assertEqual(snap.rank, 1)

        # Later the teacher is moved to another school: the live score would change...
        self.teacher.assigned_schools.clear()
        report = report_for(*JUNE)
        row = report['teachers'][0]
        self.assertIsNotNone(report['period']['frozen_at'])
        self.assertEqual(row['overall_score'], float(snap.overall_score))
        self.assertEqual(row['schools'], ['Perf School'])
        # ...and the missed items can be stripped for the list view
        stripped = report_for(*JUNE, include_missed=False)
        self.assertNotIn('missed', stripped['teachers'][0]['measures'][0])

    def test_unfrozen_or_partial_periods_are_live(self):
        freeze_month(date(2026, 6, 1), today=AFTER_JUNE)
        self.assertIsNone(report_for(date(2026, 6, 1), date(2026, 6, 20))['period']['frozen_at'])
        self.assertIsNone(report_for(date(2026, 5, 1), date(2026, 5, 31))['period']['frozen_at'])

    def test_refreeze_replaces_rows(self):
        freeze_month(date(2026, 6, 1), today=AFTER_JUNE)
        freeze_month(date(2026, 6, 1), today=AFTER_JUNE)
        self.assertEqual(PerformanceSnapshot.objects.count(), 1)

    def test_command_month_rules(self):
        out = StringIO()
        call_command('freeze_performance', '--month', '2026-06', stdout=out)
        self.assertIn('Froze June 2026', out.getvalue())
        with self.assertRaises(CommandError):
            call_command('freeze_performance', '--month', '2026-06', stdout=StringIO())   # already frozen
        call_command('freeze_performance', '--month', '2026-06', '--force', stdout=StringIO())
        with self.assertRaises(CommandError):
            call_command('freeze_performance', '--month', '2999-01', stdout=StringIO())   # not ended
