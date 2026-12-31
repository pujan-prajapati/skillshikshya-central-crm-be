"""SMS (Easy Service) and WhatsApp (Branding Beam): numbers, the providers'
requests, one message, bulk sends with a pause between messages, cancel and resume.

Nothing here reaches a provider or the Celery broker: requests.post and the
tasks' delay are replaced in every test.
"""
from datetime import timedelta
from unittest import mock

import requests
from django.contrib.auth.models import Permission
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from apps.account.models import User
from apps.lead import messaging
from apps.lead.models import Lead, Message, MessageBatch
from apps.lead.test_flow_money import MoneyFlowBase

PROVIDERS = dict(
    EASY_SERVICE_SMS_ENDPOINT='https://sms.test/send', EASY_SERVICE_SMS_X_API_KEY='sms-key',
    NT_SENDER_ID='NT_ID', NCELL_SENDER_ID='NCELL_ID',
    BRANDING_BEAM_ENDPOINT='https://wa.test/send', BRANDING_BEAM_X_API_KEY='wa-key', BRANDING_BEAM_DELAY_MS=1500,
)
NOT_SET_UP = dict(EASY_SERVICE_SMS_ENDPOINT='', BRANDING_BEAM_ENDPOINT='')


def reply(status=200, data=None):
    answer = mock.Mock(status_code=status, ok=200 <= status < 300, text='')
    answer.json.return_value = {'success': True} if data is None else data
    return answer


class NumberAndTextTests(SimpleTestCase):
    def test_sms_takes_the_ten_digit_nepal_mobile(self):
        for raw in ['9800000001', '+977 980-0000001', '9779800000001', ' 980 000 0001 ']:
            self.assertEqual(messaging.sms_number(raw), '9800000001', raw)
        for raw in ['', None, '01-4412345', '+44 7700 900123', '98000000']:
            self.assertEqual(messaging.sms_number(raw), '', raw)

    def test_whatsapp_takes_plus_977_or_another_country(self):
        self.assertEqual(messaging.whatsapp_number('9800000001'), '+9779800000001')
        self.assertEqual(messaging.whatsapp_number('977-9800000001'), '+9779800000001')
        self.assertEqual(messaging.whatsapp_number('+44 7700 900123'), '+447700900123')
        self.assertEqual(messaging.whatsapp_number('01-4412345'), '')

    def test_sms_parts(self):
        self.assertEqual(messaging.sms_parts('a' * 160), 1)
        self.assertEqual(messaging.sms_parts('a' * 161), 2)
        self.assertEqual(messaging.sms_parts('नमस्ते ' * 10), 1)  # 70 characters fit one Nepali SMS
        self.assertEqual(messaging.sms_parts('नमस्ते ' * 11), 2)


@override_settings(**PROVIDERS)
class ProviderTests(TestCase):  # sending reads Settings › SMS and WhatsApp from the database
    @mock.patch('apps.lead.messaging.requests.post', return_value=reply())
    def test_sms_request_is_the_easy_service_one(self, post):
        messaging.send_sms('9800000001', 'Hello, Test')
        post.assert_called_once()
        args, kwargs = post.call_args
        self.assertEqual(args[0], 'https://sms.test/send')
        self.assertEqual(kwargs['headers']['X-API-KEY'], 'sms-key')
        self.assertEqual(kwargs['json'], {
            'to': ['9800000001'], 'text': 'Hello, Test',
            'sender_id': {'NT': 'NT_ID', 'Ncell': 'NCELL_ID'}, 'message_type': 'plain',
        })

    @mock.patch('apps.lead.messaging.requests.post', return_value=reply())
    def test_whatsapp_request_is_the_branding_beam_one(self, post):
        messaging.send_whatsapp('+9779800000001', 'Test message')
        args, kwargs = post.call_args
        self.assertEqual(args[0], 'https://wa.test/send')
        self.assertEqual(kwargs['headers']['X-API-KEY'], 'wa-key')
        self.assertEqual(kwargs['json'], {'to': '+9779800000001', 'text': 'Test message', 'delay': 1500})

    def test_refusals_raise_with_the_providers_words(self):
        cases = [
            (reply(401, {'message': 'Invalid API key'}), 'Invalid API key'),
            (reply(200, {'success': False, 'message': 'Low balance'}), 'Low balance'),
            (reply(200, {'status': 'error', 'error': 'Bad number'}), 'Bad number'),
        ]
        for answer, words in cases:
            with mock.patch('apps.lead.messaging.requests.post', return_value=answer):
                with self.assertRaisesMessage(messaging.SendError, words):
                    messaging.send_sms('9800000001', 'x')

    def test_a_timeout_says_it_may_have_gone(self):
        with mock.patch('apps.lead.messaging.requests.post', side_effect=requests.Timeout()):
            with self.assertRaisesMessage(messaging.SendError, 'may still have been sent'):
                messaging.send_whatsapp('+9779800000001', 'x')


@override_settings(**PROVIDERS)
class MessagingApiTests(MoneyFlowBase):
    def setUp(self):
        super().setUp()
        for target in ['apps.live.events._group_send']:
            patcher = mock.patch(target)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.post = self.patch('apps.lead.messaging.requests.post', return_value=reply(data={'success': True, 'id': 7}))
        # One message: sent at once, as the task would.
        self.patch('apps.lead.tasks.send_message_task.delay', side_effect=messaging.deliver)
        self.batch_delay = self.patch('apps.lead.tasks.send_message_batch_task.delay')
        self.ram = self.lead()
        self.sita = self.lead()

    def patch(self, target, **kwargs):
        patcher = mock.patch(target, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def send_one(self, lead=None, **body):
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(
                f'/api/leads/{(lead or self.ram).id}/send-message/',
                {'channel': 'sms', 'text': 'Hi {{first_name}}, call {{my_name}}', **body}, format='json',
            )

    def bulk(self, **body):
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post('/api/leads/bulk-message/', {
                'channel': 'whatsapp', 'text': 'Hi {{first_name}}', 'leads': [self.ram.id, self.sita.id], **body,
            }, format='json')

    def user_with(self, *codenames):
        user = User.objects.create_user(email=f'u{User.objects.count()}@test.com', name='Gita', password='x')
        user.user_permissions.add(*Permission.objects.filter(content_type__app_label='lead', codename__in=codenames))
        return User.objects.get(pk=user.pk)

    # ---- channels

    def test_channels_say_what_is_set_up_and_allowed(self):
        data = self.client.get('/api/messages/channels/').data
        self.assertEqual(data['sms'], {'ready': True, 'can_send': True, 'max_length': 1000})
        self.assertEqual(data['whatsapp']['ready'], True)
        self.assertEqual(data['gap'], {'default_min': 20, 'default_max': 60, 'floor': 10, 'limit': 600})
        self.assertEqual(data['bulk_limit'], 200)
        self.client.force_authenticate(self.user_with('view_lead', 'send_whatsapp'))
        with override_settings(**NOT_SET_UP):
            data = self.client.get('/api/messages/channels/').data
        self.assertEqual((data['sms']['ready'], data['sms']['can_send']), (False, False))
        self.assertEqual((data['whatsapp']['ready'], data['whatsapp']['can_send']), (False, True))

    # ---- one message

    def test_one_sms_is_filled_sent_and_kept(self):
        response = self.send_one()
        self.assertEqual(response.status_code, 201, response.data)
        message = Message.objects.get(pk=response.data['id'])
        self.assertEqual(message.status, 'sent')
        self.assertEqual(message.to_phone, self.ram.phone)
        self.assertEqual(message.text, f'Hi Flow, call Admin')
        self.assertEqual(message.response, {'success': True, 'id': 7})
        self.assertEqual(self.post.call_args.kwargs['json']['to'], [self.ram.phone])
        history = self.client.get(f'/api/leads/{self.ram.id}/timeline/').data
        items = history['results'] if isinstance(history, dict) else history
        row = next(i for i in items if i['kind'] == 'message')
        self.assertEqual((row['title'], row['message'], row['channel']), ('SMS sent', message.id, 'sms'))

    def test_a_typed_number_and_the_checks(self):
        response = self.send_one(channel='whatsapp', to='+44 7700 900123')
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(self.post.call_args.kwargs['json']['to'], '+447700900123')
        self.assertIn('to', self.send_one(to='01-4412345').data)
        nobody = Lead.objects.create(full_name='No Phone', email='np@example.com')
        self.assertIn('to', self.send_one(lead=nobody).data)
        self.assertIn('text', self.send_one(text='Hi {{nickname}}').data)
        self.assertIn('text', self.send_one(text='   ').data)
        self.assertIn('text', self.send_one(text='x' * 1001).data)

    def test_a_refusal_is_kept_on_the_message(self):
        self.post.return_value = reply(402, {'message': 'Low balance'})
        response = self.send_one()
        message = Message.objects.get(pk=response.data['id'])
        self.assertEqual(message.status, 'failed')
        self.assertIn('Low balance', message.error)

    def test_rights_and_set_up(self):
        self.client.force_authenticate(self.user_with('view_lead', 'send_whatsapp'))
        self.assertEqual(self.send_one().status_code, 403)
        self.assertEqual(self.send_one(channel='whatsapp').status_code, 201)
        with override_settings(**NOT_SET_UP):
            response = self.send_one(channel='whatsapp')
        self.assertEqual(response.status_code, 400)
        self.assertIn('channel', response.data)

    # ---- bulk

    def test_dry_run_counts_and_estimates(self):
        nobody = Lead.objects.create(full_name='No Phone', email='np@example.com')
        response = self.bulk(channel='sms', leads=[self.ram.id, nobody.id, self.sita.id], dry_run=True, text='')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['sending'], 2)
        self.assertEqual(response.data['no_phone'], [{'id': nobody.id, 'name': 'No Phone'}])
        self.assertEqual(response.data['gap'], {'min': 20, 'max': 60})
        self.assertEqual(response.data['estimated_seconds'], 40)  # one pause, 40 s on average
        self.assertEqual(response.data['sms_parts'], 0)
        self.assertFalse(Message.objects.exists())

    def test_bulk_goes_one_by_one_with_a_pause_between(self):
        response = self.bulk(gap_min=25, gap_max=30)
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['queued'], 2)
        batch = MessageBatch.objects.get(pk=response.data['batch']['id'])
        self.assertEqual((batch.gap_min, batch.gap_max, batch.status), (25, 30, 'running'))
        self.batch_delay.assert_called_once_with(batch.id)
        self.assertFalse(self.post.called)  # nothing goes inside the request

        gap = messaging.run_batch(batch.id)
        self.assertTrue(25 <= gap <= 30)
        self.assertEqual(self.post.call_args.kwargs['json']['to'], f'+977{self.ram.phone}')
        self.assertEqual(self.post.call_args.kwargs['json']['text'], 'Hi Flow')
        self.assertIsNone(messaging.run_batch(batch.id))
        self.assertEqual(self.post.call_count, 2)
        batch.refresh_from_db()
        self.assertEqual(batch.status, 'done')
        progress = self.client.get(f'/api/message-batches/{batch.id}/').data
        self.assertEqual(progress['counts']['sent'], 2)
        self.assertEqual(progress['seconds_left'], 0)
        listed = self.client.get('/api/messages/', {'batch': batch.id}).data
        self.assertEqual(listed['count'], 2)

    def test_default_pause_is_20_to_60_and_the_task_comes_back(self):
        batch = MessageBatch.objects.get(pk=self.bulk().data['batch']['id'])
        self.assertEqual((batch.gap_min, batch.gap_max), (20, 60))
        from apps.lead.tasks import send_message_batch_task

        with mock.patch('apps.lead.tasks.send_message_batch_task.apply_async') as again:
            send_message_batch_task.run(batch.id)
        countdown = again.call_args.kwargs['countdown']
        self.assertTrue(20 <= countdown <= 60)

    def test_bad_pauses(self):
        self.assertIn('gap_max', self.bulk(gap_min=30, gap_max=10).data)
        self.assertIn('gap_min', self.bulk(gap_min=601).data)
        # Never under 10 seconds, on either channel.
        self.assertIn('gap_min', self.bulk(gap_min=5, gap_max=30).data)
        self.assertIn('gap_max', self.bulk(channel='sms', gap_min=10, gap_max=0).data)
        self.assertEqual(self.bulk(channel='sms', gap_min=10, gap_max=10).status_code, 201)

    def test_students_and_enrollments_mean_their_leads(self):
        enrollment = self.confirmed()
        response = self.bulk(leads=[], enrollments=[enrollment.id], students=[enrollment.student_id])
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['queued'], 1)

    def test_nobody_with_a_number(self):
        nobody = Lead.objects.create(full_name='No Phone', email='np@example.com')
        response = self.bulk(leads=[nobody.id])
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['skipped'][0]['reason'], 'No WhatsApp number')
        self.assertFalse(MessageBatch.objects.exists())

    def test_cancel_stops_what_is_not_sent(self):
        batch_id = self.bulk().data['batch']['id']
        messaging.run_batch(batch_id)
        self.client.force_authenticate(self.user_with('view_lead', 'send_whatsapp'))
        self.assertEqual(self.client.post(f'/api/message-batches/{batch_id}/cancel/').status_code, 403)
        self.client.force_authenticate(self.admin)
        response = self.client.post(f'/api/message-batches/{batch_id}/cancel/')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['cancelled'], 1)
        self.assertEqual(response.data['batch']['status'], 'cancelled')
        self.assertIsNone(messaging.run_batch(batch_id))
        self.assertEqual(self.post.call_count, 1)

    def test_a_stalled_batch_is_resumed(self):
        batch_id = self.bulk().data['batch']['id']
        stuck = Message.objects.filter(batch_id=batch_id).first()
        Message.objects.filter(pk=stuck.pk).update(status='sending')
        MessageBatch.objects.filter(pk=batch_id).update(next_send_at=timezone.now() - timedelta(minutes=10))
        self.batch_delay.reset_mock()
        self.assertEqual(messaging.resume_stalled(), [batch_id])
        self.batch_delay.assert_called_once_with(batch_id)
        stuck.refresh_from_db()
        self.assertEqual(stuck.status, 'failed')
        self.assertEqual(messaging.resume_stalled(), [])  # not late any more
