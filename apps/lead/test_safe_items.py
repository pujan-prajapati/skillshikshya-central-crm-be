"""Requirements 4 (follow-up remarks), 9 (Dues: owner, fields, bulk reminders) and
15 (bulk email from student lists)."""
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import Permission
from django.utils import timezone

from apps.account.models import User
from apps.global_config.models import EmailLog
from apps.lead.models import FollowUp, LeadCall
from apps.lead.test_flow_money import MoneyFlowBase
from apps.student.models import Student


class BulkEmailFromStudentListsTests(MoneyFlowBase):
    """Requirement 15: students or enrollments picked on a student list mean their leads."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch('apps.live.events._group_send')
        patcher.start()
        self.addCleanup(patcher.stop)
        self.first = self.confirmed()
        self.second = self.confirmed()
        self.hand_added = Student.objects.create(full_name='No Lead', phone='9811999999', email='nolead@example.com')

    def send(self, **body):
        return self.client.post('/api/leads/bulk-email/', {
            'subject': 'Class moved', 'body': '<p>Hi {{first_name}}</p>', **body,
        }, format='json')

    def test_students_and_enrollments_are_emailed_once_each(self):
        response = self.send(
            students=[self.first.student_id, self.hand_added.id], enrollments=[self.first.id, self.second.id],
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['sent'], 2)  # first is picked twice: one email
        self.assertEqual(
            set(EmailLog.objects.filter(kind=EmailLog.Kind.LEAD_EMAIL).values_list('lead_id', flat=True)),
            {self.first.lead_id, self.second.lead_id},
        )
        self.assertEqual(
            [s for s in response.data['skipped'] if s.get('student')],
            [{'id': self.hand_added.id, 'name': 'No Lead', 'reason': 'No lead', 'student': True}],
        )

    def test_dry_run_lists_students_without_a_lead(self):
        response = self.send(students=[self.hand_added.id, self.first.student_id], dry_run=True)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['no_lead'], [{'id': self.hand_added.id, 'name': 'No Lead'}])

    def test_leads_alone_still_work_and_someone_is_needed(self):
        self.assertEqual(self.send(leads=[self.first.lead_id]).status_code, 201)
        response = self.send()
        self.assertEqual(response.status_code, 400)
        self.assertIn('leads', response.data)

    def test_at_most_200_people(self):
        with mock.patch('apps.lead.lead_mail.BULK_LIMIT', 1):
            response = self.send(enrollments=[self.first.id, self.second.id])
        self.assertEqual(response.status_code, 400)


class DuesTests(MoneyFlowBase):
    """Requirement 9: a batch's dues owner, the Dues rows' fields, and reminders to many."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch('apps.live.events._group_send')
        patcher.start()
        self.addCleanup(patcher.stop)
        self.owner = User.objects.create_user(email='owner@test.com', name='Sita Owner', password='x')
        self.owing = self.confirmed(paid='5000', batch=self.batch, due_dates=[{'due_on': self.day(-2), 'amount': '25000'}])

    def who_owes(self, **params):
        response = self.client.get('/api/reports/who-owes/', params)
        self.assertEqual(response.status_code, 200, response.data)
        return response.data

    def test_set_and_clear_the_dues_owner(self):
        url = f'/api/course-batches/{self.batch.id}/dues-owner/'
        response = self.client.post(url, {'user': self.owner.id}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data, {'batch': self.batch.id, 'dues_owner': self.owner.id,
                                         'dues_owner_name': 'Sita Owner'})
        self.assertEqual(self.client.get(f'/api/course-batches/{self.batch.id}/').data['dues_owner_name'], 'Sita Owner')

        data = self.who_owes()
        [group] = [g for g in data['by_batch'] if g['batch'] == self.batch.id]
        self.assertEqual((group['dues_owner'], group['dues_owner_name']), (self.owner.id, 'Sita Owner'))
        [row] = [r for r in data['results'] if r['enrollment'] == self.owing.id]
        self.assertEqual((row['dues_owner_name'], row['email'], row['current_batch']),
                         ('Sita Owner', self.owing.lead.email, self.batch.id))
        self.assertEqual(row['next_due_on'], None)  # the only due date is late
        self.assertEqual(len(self.who_owes(dues_owner=self.owner.id)['results']), 1)
        self.assertEqual(len(self.who_owes(dues_owner='none')['results']), 0)

        self.assertEqual(self.client.post(url, {'user': None}, format='json').data['dues_owner'], None)
        self.assertEqual(len(self.who_owes(dues_owner='none')['results']), 1)

    def test_the_owner_is_set_only_with_its_own_action_and_right(self):
        self.client.patch(f'/api/course-batches/{self.batch.id}/', {'dues_owner': self.owner.id}, format='json')
        self.batch.refresh_from_db()
        self.assertIsNone(self.batch.dues_owner)
        clerk = User.objects.create_user(email='clerk-d@test.com', name='Clerk', password='x')
        clerk.user_permissions.add(Permission.objects.get(codename='view_coursebatch'))
        self.client.force_authenticate(User.objects.get(pk=clerk.pk))
        response = self.client.post(f'/api/course-batches/{self.batch.id}/dues-owner/', {'user': self.owner.id},
                                    format='json')
        self.assertEqual(response.status_code, 403)
        inactive = User.objects.create_user(email='gone@test.com', name='Gone', password='x', is_active=False)
        self.client.force_authenticate(self.admin)
        response = self.client.post(f'/api/course-batches/{self.batch.id}/dues-owner/', {'user': inactive.id},
                                    format='json')
        self.assertEqual(response.status_code, 400)

    def test_send_reminders_to_many(self):
        paid_up = self.confirmed(paid='30000')
        no_email = self.confirmed(paid='5000', due_dates=[{'due_on': self.day(10), 'amount': '25000'}])
        no_email.lead.email = None
        no_email.lead.save(update_fields=['email'])
        if no_email.student_id:
            Student.objects.filter(pk=no_email.student_id).update(email=None)
        response = self.client.post('/api/enrollments/send-reminders/', {
            'enrollments': [self.owing.id, paid_up.id, no_email.id, 999999],
        }, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['sent'], 1)
        self.assertEqual(response.data['sent_to'][0]['enrollment'], self.owing.id)
        self.assertEqual(
            {(s['enrollment'], s['reason']) for s in response.data['skipped']},
            {(paid_up.id, 'Nothing is left to pay'), (no_email.id, 'No email address'), (999999, 'Not found')},
        )
        self.assertEqual(EmailLog.objects.filter(kind=EmailLog.Kind.PAYMENT_REMINDER, status='sent').count(), 1)

    def test_send_reminders_checks_the_body_and_the_right(self):
        self.assertEqual(self.client.post('/api/enrollments/send-reminders/', {}, format='json').status_code, 400)
        self.assertEqual(self.client.post('/api/enrollments/send-reminders/', {'enrollments': ['x']},
                                          format='json').status_code, 400)
        viewer = User.objects.create_user(email='viewer-d@test.com', name='Viewer', password='x')
        viewer.user_permissions.add(Permission.objects.get(codename='view_enrollment'))
        self.client.force_authenticate(User.objects.get(pk=viewer.pk))
        response = self.client.post('/api/enrollments/send-reminders/', {'enrollments': [self.owing.id]}, format='json')
        self.assertEqual(response.status_code, 403)


class FollowUpRemarksTests(MoneyFlowBase):
    """Requirement 4: what goes in the middle of a follow-up row."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch('apps.live.events._group_send')
        patcher.start()
        self.addCleanup(patcher.stop)
        self.person = self.lead()
        self.person.notes = 'Prefers evening calls'
        self.person.save(update_fields=['notes'])
        self.followup = FollowUp.objects.create(
            lead=self.person, scheduled_at=timezone.now() + timedelta(days=1), purpose='Fee details',
        )

    def row(self):
        rows = self.client.get('/api/followups/').data['results']
        return next(r for r in rows if r['id'] == self.followup.id)

    def call(self, notes, minutes_ago=10):
        return LeadCall.objects.create(
            lead=self.person, call_timestamp=timezone.now() - timedelta(minutes=minutes_ago), caller='Mina',
            direction='outbound', notes=notes, created_by=self.admin,
        )

    def test_lead_notes_when_nothing_else(self):
        row = self.row()
        self.assertEqual((row['remarks'], row['remarks_source'], row['lead_notes']),
                         ('Prefers evening calls', 'lead', 'Prefers evening calls'))

    def test_newest_call_note_beats_lead_notes(self):
        self.call('Old note', minutes_ago=60)
        self.call('Will pay on Sunday', minutes_ago=5)
        self.call('', minutes_ago=1)  # empty notes are skipped
        row = self.row()
        self.assertEqual((row['remarks'], row['remarks_source'], row['remarks_by']),
                         ('Will pay on Sunday', 'last_call', 'Mina'))
        self.assertIsNotNone(row['remarks_at'])

    def test_the_call_that_set_it_then_its_completion_note(self):
        setting = self.call('Asked for the brochure', minutes_ago=30)
        self.call('Newer unrelated note', minutes_ago=5)
        FollowUp.objects.filter(pk=self.followup.pk).update(call=setting)
        row = self.row()
        self.assertEqual((row['remarks'], row['remarks_source'], row['remarks_by']),
                         ('Asked for the brochure', 'call', 'Admin'))
        self.assertEqual(row['last_call_notes'], 'Newer unrelated note')
        FollowUp.objects.filter(pk=self.followup.pk).update(notes='Sent the brochure', status='completed')
        row = self.row()
        self.assertEqual((row['remarks'], row['remarks_source']), ('Sent the brochure', 'followup'))

    def test_the_lead_follow_ups_have_it_too_and_the_list_has_no_query_per_row(self):
        rows = self.client.get(f'/api/leads/{self.person.id}/followups/').data['results']
        self.assertEqual(rows[0]['remarks'], 'Prefers evening calls')
        for _ in range(5):
            FollowUp.objects.create(lead=self.lead(), scheduled_at=timezone.now() + timedelta(days=1))
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as few:
            self.client.get('/api/followups/')
        for _ in range(5):
            FollowUp.objects.create(lead=self.lead(), scheduled_at=timezone.now() + timedelta(days=1))
        with CaptureQueriesContext(connection) as more:
            self.client.get('/api/followups/')
        self.assertEqual(len(few), len(more))
