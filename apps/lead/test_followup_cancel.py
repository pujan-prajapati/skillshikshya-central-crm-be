"""Cancel a follow-up with a reason (requirement 23); a new student's open follow-ups
are cancelled (requirement 29)."""
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.utils import timezone

from apps.lead.followup_cancel import BECAME_STUDENT, cancel_for_new_student
from apps.lead.models import Enrollment, FollowUp, LeadChange
from apps.lead.test_followup_owner import FollowUpOwnerTests
from apps.lead.test_one_step_enroll import OneStepEnrollTests
from apps.lead.timeline import lead_timeline
from apps.workspace.context import use_workspace


class CancelFollowUpTests(FollowUpOwnerTests):
    """Same people and follow-up as FollowUpOwnerTests (Alish owns it)."""

    # The owner tests themselves run in their own module.
    for name in [n for n in dir(FollowUpOwnerTests) if n.startswith('test_')]:
        locals()[name] = None
    del name

    def test_the_owner_cancels_with_a_reason_and_it_shows_in_the_history(self):
        self.sign_in(self.alish)
        response = self.client.post(self.url('cancel/'), {'reason': 'Lead asked not to call'}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['status'], 'cancelled')
        self.assertEqual(response.data['cancel_reason'], 'Lead asked not to call')
        self.assertEqual(response.data['cancelled_by_name'], 'Alish')
        self.assertIsNotNone(response.data['cancelled_at'])
        followup = self.fresh()
        self.assertEqual((followup.status, followup.cancelled_by_id), ('cancelled', self.alish.id))
        self.assertEqual(self.changes(), [
            ('fu_status', 'Pending', 'Cancelled', 'Reason: Lead asked not to call · Office visit', 'Alish'),
        ])

    def test_reason_is_needed(self):
        self.sign_in(self.alish)
        for body in ({}, {'reason': '   '}):
            response = self.client.post(self.url('cancel/'), body, format='json')
            self.assertEqual(response.status_code, 400)
            self.assertEqual(response.data['detail'], 'Say why the follow-up is cancelled.')
        self.assertEqual(self.fresh().status, 'pending')

    def test_only_open_follow_ups_and_only_by_their_person(self):
        self.sign_in(self.ashok)
        response = self.client.post(self.url('cancel/'), {'reason': 'x'}, format='json')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data['code'], 'followup_owner_needed')
        FollowUp._base_manager.filter(pk=self.followup.pk).update(status='completed')
        self.sign_in(self.alish)
        response = self.client.post(self.url('cancel/'), {'reason': 'x'}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['detail'], 'This follow-up is already completed.')

    def test_a_missed_follow_up_can_be_cancelled(self):
        FollowUp._base_manager.filter(pk=self.followup.pk).update(status='missed')
        self.sign_in(self.alish)
        response = self.client.post(self.url('cancel/'), {'reason': 'Wrong number'}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(self.changes()[0][1:3], ('Missed', 'Cancelled'))

    def test_the_global_list_shows_who_cancelled_and_why(self):
        self.sign_in(self.alish)
        self.client.post(self.url('cancel/'), {'reason': 'Duplicate'}, format='json')
        rows = self.client.get('/api/followups/', {'status': 'cancelled'}).data['results']
        self.assertEqual([(r['id'], r['cancel_reason'], r['cancelled_by_name']) for r in rows],
                         [(self.followup.id, 'Duplicate', 'Alish')])

    def test_timeline_says_who_cancelled_and_the_reason(self):
        self.sign_in(self.alish)
        self.client.post(self.url('cancel/'), {'reason': 'Duplicate'}, format='json')
        with use_workspace(self.b2c.id):
            items = [i for i in lead_timeline(self.lead, self.admin) if 'cancelled' in i['title']]
        self.assertEqual(items[0]['title'], 'Alish cancelled the follow-up')
        self.assertIn('Reason: Duplicate', items[0]['detail'])

    def test_no_reminder_after_cancel(self):
        from apps.lead.tasks import send_followup_reminders_task

        FollowUp._base_manager.filter(pk=self.followup.pk).update(reminder_at=timezone.now() - timedelta(minutes=1))
        self.sign_in(self.alish)
        self.client.post(self.url('cancel/'), {'reason': 'Duplicate'}, format='json')
        with mock.patch("apps.lead.tasks._remind") as notify:
            send_followup_reminders_task()
        notify.assert_not_called()

    def test_reopening_clears_the_cancel(self):
        self.sign_in(self.alish)
        self.client.post(self.url('cancel/'), {'reason': 'Duplicate'}, format='json')
        response = self.client.patch(self.url(), {'status': 'pending'}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        followup = self.fresh()
        self.assertEqual((followup.cancel_reason, followup.cancelled_by_id, followup.cancelled_at), ('', None, None))

    def test_old_patch_cancel_still_records_who(self):
        self.sign_in(self.alish)
        response = self.client.patch(self.url(), {'status': 'cancelled', 'cancel_reason': 'Busy'}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        followup = self.fresh()
        self.assertEqual((followup.cancelled_by_id, followup.cancel_reason), (self.alish.id, 'Busy'))


class NewStudentFollowUpsTests(OneStepEnrollTests):
    for name in [n for n in dir(OneStepEnrollTests) if n.startswith('test_')]:
        locals()[name] = None
    del name

    def test_becoming_a_student_cancels_open_follow_ups(self):
        lead = self.lead()
        due = timezone.now() + timedelta(days=1)
        pending = FollowUp.objects.create(lead=lead, scheduled_at=due, purpose='Call back')
        missed = FollowUp.objects.create(lead=lead, scheduled_at=due, status='missed')
        done = FollowUp.objects.create(lead=lead, scheduled_at=due, status='completed')
        _, response = self.enroll_now(lead=lead)
        self.assertEqual(response.status_code, 201, response.data)
        for followup, status in ((pending, 'cancelled'), (missed, 'cancelled'), (done, 'completed')):
            followup.refresh_from_db()
            self.assertEqual(followup.status, status)
        pending.refresh_from_db()
        self.assertEqual((pending.cancel_reason, pending.cancelled_by_id), (BECAME_STUDENT, self.admin.id))
        lead.refresh_from_db()
        self.assertIsNone(lead.next_followup_at)
        self.assertTrue(LeadChange.objects.filter(
            lead=lead, field='fu_status', to_value='Cancelled', note__startswith=f'Reason: {BECAME_STUDENT}',
        ).exists())

    def test_payment_follow_ups_stay(self):
        lead, response = self.enroll_now()
        enrollment = Enrollment.objects.get(pk=response.data['id'])
        payment_call = FollowUp.objects.create(
            lead=lead, enrollment=enrollment, scheduled_at=timezone.now() + timedelta(days=1),
        )
        self.assertEqual(cancel_for_new_student(lead), 0)
        payment_call.refresh_from_db()
        self.assertEqual(payment_call.status, 'pending')

    def test_command_cleans_up_students_converted_before(self):
        lead, _ = self.enroll_now()
        old = FollowUp.objects.create(lead=lead, scheduled_at=timezone.now() + timedelta(days=1))
        out = StringIO()
        call_command('cancel_student_followups', '--dry-run', stdout=out)
        self.assertIn('1 open follow-ups on 1 students.', out.getvalue())
        old.refresh_from_db()
        self.assertEqual(old.status, 'pending')
        call_command('cancel_student_followups', stdout=StringIO())
        old.refresh_from_db()
        self.assertEqual(old.status, 'cancelled')
