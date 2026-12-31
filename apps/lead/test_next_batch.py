"""Interested in next batch: which batch, its start date, and a call a week before (requirement 21)."""
from datetime import datetime, timedelta
from unittest import mock

from django.utils import timezone

from apps.course.models import Course, CourseBatch
from apps.lead import next_batch
from apps.lead.followup_time import ANY_TIME, NEPAL, is_any_time
from apps.lead.models import FollowUp, LeadAction, LeadChange, NextBatchInterest
from apps.lead.test_parked import ParkedLeadTests


def nepal_today():
    return timezone.now().astimezone(NEPAL).date()


class NextBatchTests(ParkedLeadTests):
    # ParkedLeadTests' own tests run in their module.
    for name in [n for n in dir(ParkedLeadTests) if n.startswith('test_')]:
        locals()[name] = None
    del name

    def setUp(self):
        super().setUp()
        self.course = Course.objects.create(name='Video Editing')
        self.start = nepal_today() + timedelta(days=30)
        self.batch = CourseBatch.objects.create(
            name='Video Editing Feb', course=self.course, start_date=self.start, status='upcoming',
        )
        self.action = LeadAction._base_manager.filter(
            workspace_id=self.lead.workspace_id, kind=LeadAction.Kind.NEXT_BATCH,
        ).first()

    def interest(self):
        return NextBatchInterest._base_manager.get(lead=self.lead, status='active')

    def log_call(self, **extra):
        return self.client.post(f'/api/leads/{self.lead.id}/calls/', {
            'call_timestamp': timezone.now().isoformat(), 'caller': 'Mina', 'direction': 'outbound',
            'outcome': 'Talked', 'duration_seconds': 0, **extra,
        }, format='json')

    def test_complete_with_a_batch_sets_a_call_a_week_before(self):
        response = self._complete('next_batch', next_batch={'course_batch': self.batch.id})
        self.assertEqual(response.status_code, 200, response.data)
        interest = self.interest()
        self.assertEqual((interest.course_batch, interest.course, interest.start_date),
                         (self.batch, self.course, self.start))
        followup = interest.followup
        self.assertEqual(followup.scheduled_at, next_batch.call_time(self.start))
        self.assertEqual(followup.assigned_to, self.counselor)
        self.assertEqual(followup.status, 'pending')
        self.assertIn('Video Editing Feb', followup.purpose)
        self.assertTrue(LeadChange.objects.filter(
            lead=self.lead, field='next_batch', to_value='Video Editing Feb',
        ).exists())
        # The Next batch tab shows it.
        [row] = [r for r in self.client.get('/api/leads/', {'parked': 'next_batch'}).data['results']
                 if r['id'] == self.lead.id]
        self.assertEqual(row['next_batch']['course_batch_name'], 'Video Editing Feb')
        self.assertEqual(row['next_batch']['start_date'], self.start.isoformat())
        self.assertEqual(row['next_batch']['followup'], followup.id)

    def test_log_call_with_only_a_date_when_the_batch_is_not_made(self):
        soon = nepal_today() + timedelta(days=3)
        response = self.log_call(action=self.action.id, next_batch={'start_date': soon.isoformat(),
                                                                     'course': self.course.id})
        self.assertEqual(response.status_code, 201, response.data)
        interest = self.interest()
        self.assertEqual((interest.course_batch, interest.course, interest.start_date), (None, self.course, soon))
        # Less than a week away: call today.
        self.assertTrue(is_any_time(interest.followup.scheduled_at))
        self.assertEqual(interest.followup.scheduled_at.astimezone(NEPAL).date(), nepal_today())

    def test_a_batch_without_the_action_or_in_the_past_is_refused(self):
        response = self.log_call(next_batch={'course_batch': self.batch.id})
        self.assertEqual(response.status_code, 400)
        self.assertIn('next_batch', response.data)
        response = self._complete('done', next_batch={'course_batch': self.batch.id})
        self.assertEqual(response.status_code, 400)
        past = (nepal_today() - timedelta(days=1)).isoformat()
        response = self._complete('next_batch', next_batch={'start_date': past})
        self.assertEqual(response.status_code, 400)
        response = self._complete('next_batch', next_batch={})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(NextBatchInterest._base_manager.exists())

    def test_without_a_batch_it_works_as_before(self):
        response = self._complete('next_batch')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertFalse(NextBatchInterest._base_manager.exists())

    def test_another_batch_replaces_the_first_and_cancels_its_call(self):
        self._complete('next_batch', next_batch={'course_batch': self.batch.id})
        first = self.interest()
        later = CourseBatch.objects.create(
            name='Video Editing Mar', course=self.course, start_date=self.start + timedelta(days=30), status='upcoming',
        )
        response = self.log_call(action=self.action.id, next_batch={'course_batch': later.id})
        self.assertEqual(response.status_code, 201, response.data)
        first.refresh_from_db()
        self.assertEqual(first.status, 'replaced')
        self.assertEqual(first.followup.status, 'cancelled')
        self.assertEqual(self.interest().course_batch, later)

    def test_the_call_moves_when_the_batch_start_moves(self):
        self._complete('next_batch', next_batch={'course_batch': self.batch.id})
        new_start = self.start + timedelta(days=14)
        self.batch.start_date = new_start  # however it is saved (batch form, admin)
        self.batch.save()
        interest = self.interest()
        self.assertEqual(interest.start_date, new_start)
        self.assertEqual(interest.followup.scheduled_at, next_batch.call_time(new_start))

    def test_the_batch_lists_its_interested_leads_and_leads_filter_by_it(self):
        self._complete('next_batch', next_batch={'course_batch': self.batch.id})
        data = self.client.get(f'/api/course-batches/{self.batch.id}/interested/').data
        self.assertEqual((data['count'], data['results'][0]['lead']), (1, self.lead.id))
        self.assertEqual(data['results'][0]['counselor_name'], 'Mina')
        self.assertEqual(self._ids(interested_batch=self.batch.id), {self.lead.id})
        self.assertEqual(self._ids(interested_start_from=self.start.isoformat()), {self.lead.id})
        self.assertEqual(self._ids(interested_start_to=(self.start - timedelta(days=1)).isoformat()), set())

    def test_not_interested_or_becoming_a_student_closes_it(self):
        from apps.lead.services import mark_converted

        self._complete('next_batch', next_batch={'course_batch': self.batch.id})
        interest = self.interest()
        mark_converted(self.lead, user=self.counselor)
        interest.refresh_from_db()
        self.assertEqual(interest.status, 'joined')
        self.assertEqual(interest.followup.status, 'cancelled')

    def test_not_interested_drops_it(self):
        self._complete('next_batch', next_batch={'course_batch': self.batch.id})
        interest = self.interest()
        other = self._followup(days=2)
        self.assertEqual(self._complete('not_interested', followup=other).status_code, 200)
        interest.refresh_from_db()
        self.assertEqual(interest.status, 'dropped')
        self.assertEqual(interest.followup.status, 'cancelled')


class CallTimeTests(NextBatchTests):
    for name in [n for n in dir(NextBatchTests) if n.startswith('test_')]:
        locals()[name] = None
    del name

    def test_a_week_before_at_ten_and_sunday_for_saturday(self):
        now = datetime(2027, 1, 4, 9, 0, tzinfo=NEPAL)  # Monday
        with mock.patch('django.utils.timezone.now', return_value=now):
            self.assertEqual(next_batch.call_time(datetime(2027, 1, 20).date()),
                             datetime(2027, 1, 13, 10, 0, tzinfo=NEPAL))
            # A week before 23 Jan is Saturday 16 Jan: Sunday instead.
            self.assertEqual(next_batch.call_time(datetime(2027, 1, 23).date()),
                             datetime(2027, 1, 17, 10, 0, tzinfo=NEPAL))
            # Already past: today, any time.
            self.assertEqual(next_batch.call_time(datetime(2027, 1, 8).date()),
                             datetime(2027, 1, 4, ANY_TIME.hour, 59, 59, tzinfo=NEPAL))
