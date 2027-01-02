"""Automations, saved message texts, delivery reports and SMS / WhatsApp payment reminders.

Nothing here reaches a provider or the Celery broker: requests.post and the
tasks' delay are replaced in every test.
"""
from datetime import datetime, timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import Permission
from django.core import mail
from django.test import SimpleTestCase, override_settings
from django.utils import timezone

from apps.account.models import User
from apps.global_config.models import EmailLog
from apps.lead import automations, message_reports, messaging
from apps.lead.followup_time import ANY_TIME, NEPAL
from apps.lead.models import (
    Automation, AutomationRun, EmailTemplate, FollowUp, Lead, LeadAction, LeadStatus, Message, MessageBatch,
    MessageEvent, MessageTemplate, ReminderConfig, ReminderLog,
)
from apps.lead.reminders import send_payment_reminders
from apps.lead.test_flow_money import MoneyFlowBase
from apps.lead.test_messaging import PROVIDERS, NOT_SET_UP, reply

SMS_SENT = {'cost': 0.6, 'pages': 1, 'message': 'SMS processed successfully.', 'batch_id': 'sbat_1', 'failed_numbers': []}
WA_SENT = {'providerMsgId': '3EB0AAA', 'raw': {'key': {'id': '3EB0AAA'}, 'status': 'PENDING'}}


class TextCheckTests(SimpleTestCase):
    def test_one_brace_variables_are_caught(self):
        self.assertIn('two braces', messaging.text_problem('Hi {first_name}, test', messaging.SMS))
        self.assertIsNone(messaging.text_problem('Hi {{first_name}}, test', messaging.SMS))
        self.assertIsNone(messaging.text_problem('Hi {{ first_name }}', messaging.WHATSAPP))
        self.assertEqual(messaging.text_problem('', messaging.SMS), 'Write the message.')
        self.assertIn('Unknown variable: {{nope}}', messaging.text_problem('{{nope}}', messaging.SMS))
        self.assertIn('1000', messaging.text_problem('a' * 1001, ''))  # both: the shorter limit

    def test_followup_times(self):
        now = datetime(2026, 12, 7, 15, 0, tzinfo=NEPAL)  # Monday 3 PM
        self.assertEqual(automations.followup_time({'days': 1}, now=now),
                         datetime(2026, 12, 8, 23, 59, 59, tzinfo=NEPAL))  # any time tomorrow
        self.assertEqual(automations.followup_time({'days': 0, 'time': '10:00'}, now=now),
                         datetime(2026, 12, 8, 10, 0, tzinfo=NEPAL))  # 10 AM already gone: tomorrow
        self.assertEqual(automations.followup_time({'hours': 2}, now=now), now + timedelta(hours=2))
        self.assertEqual(automations.followup_time({'days': 5}, now=now).date(), datetime(2026, 12, 13).date())  # Sat -> Sun


class DeliveryReportParsingTests(SimpleTestCase):
    def test_evolution_and_flat_shapes(self):
        evolution = {'event': 'messages.update', 'data': {
            'messageId': 'cuid-internal', 'keyId': '3EB0AAA', 'remoteJid': '9779800000001@s.whatsapp.net',
            'status': 'DELIVERY_ACK',
        }}
        [entry] = message_reports.entries(evolution)
        ids, state, number = message_reports.read_entry(entry)
        self.assertEqual((ids[0], state, number), ('3EB0AAA', 'delivery_ack', '9779800000001'))
        self.assertIn('cuid-internal', ids)

        baileys = [{'key': {'id': 'X1', 'remoteJid': '977@s.whatsapp.net'}, 'update': {'status': 4}}]
        self.assertEqual(message_reports.read_entry(next(message_reports.entries(baileys)))[1], 'read')
        flat = {'reports': [{'batch_id': 'sbat_1', 'number': '9800000001', 'status': 'DELIVRD'}]}
        self.assertEqual(message_reports.read_entry(next(message_reports.entries(flat))), (['sbat_1'], 'delivrd', '9800000001'))
        self.assertEqual(message_reports.delivery_for('delivrd'), 'delivered')
        self.assertEqual(message_reports.delivery_for('played'), 'read')
        self.assertIsNone(message_reports.delivery_for('server_ack'))


@override_settings(**PROVIDERS, MESSAGE_WEBHOOK_TOKEN='secret-token')
class Base(MoneyFlowBase):
    def setUp(self):
        super().setUp()
        self.patch('apps.live.events._group_send')
        self.post = self.patch('apps.lead.messaging.requests.post', return_value=reply(data=SMS_SENT))
        self.patch('apps.lead.tasks.send_message_task.delay', side_effect=messaging.deliver)
        self.batch_delay = self.patch('apps.lead.tasks.send_message_batch_task.delay')
        # Emails an automation queues: kept, never handed to the broker.
        self.email_delay = self.patch('apps.global_config.tasks.send_email_task.delay')
        # The admin is the counselor: only the counselor logs calls on a lead.
        self.counselor = self.admin
        self.ram = self.lead()
        Lead.objects.filter(pk=self.ram.pk).update(assigned_counselor=self.counselor)
        self.ram.refresh_from_db()

    def patch(self, target, **kwargs):
        patcher = mock.patch(target, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def user_with(self, *codenames):
        user = User.objects.create_user(email=f'u{User.objects.count()}@test.com', name='Gita', password='x')
        user.user_permissions.add(*Permission.objects.filter(content_type__app_label='lead', codename__in=codenames))
        return User.objects.get(pk=user.pk)


class AutomationTests(Base):
    def setUp(self):
        super().setUp()
        self.switched_off = LeadStatus.objects.create(name='Switched off')
        self.busy = LeadStatus.objects.create(name='Busy')
        self.interested = LeadAction.objects.create(name='Seems keen')
        self.template = EmailTemplate.objects.create(name='Intro', subject='Hi {{first_name}}', body='<p>Hello</p>')

    def make(self, **body):
        data = {'name': 'Switched off', 'trigger': 'status', 'status': self.switched_off.id, 'steps': [
            {'type': 'whatsapp', 'text': 'Hi {{first_name}}, we tried to call you.'},
            {'type': 'followup', 'days': 1, 'purpose': 'Call again'},
        ], **body}
        return self.client.post('/api/automations/', data, format='json')

    def call(self, lead=None, **body):
        lead = lead or self.ram
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(f'/api/leads/{lead.id}/calls/', {
                'direction': 'whatsapp', 'phone_number': lead.phone, 'duration_seconds': 0, 'caller': 'Admin',
                'call_timestamp': timezone.now().isoformat(), **body,
            }, format='json')

    def test_create_checks_the_steps(self):
        self.assertEqual(self.make().status_code, 201)
        bad = self.make(steps=[
            {'type': 'followup'}, {'type': 'sms', 'text': 'Hi {first_name}'}, {'type': 'email', 'template': 999},
            {'type': 'status', 'status': 999}, {'type': 'fly'}, {'type': 'followup', 'days': 1, 'time': '25:00'},
        ])
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(set(bad.data['steps']), {'0', '1', '2', '3', '4', '5'})
        self.assertEqual(self.make(steps=[]).status_code, 400)
        self.assertEqual(self.make(status=None).data['status'], ['Pick the outcome.'])
        action_rule = self.make(trigger='action', action=self.interested.id, status=self.switched_off.id)
        self.assertEqual((action_rule.data['action'], action_rule.data['status']), (self.interested.id, None))

    def test_a_call_outcome_runs_it_once(self):
        self.post.return_value = reply(data=WA_SENT)
        self.make()
        response = self.call(status=self.switched_off.id)
        self.assertEqual(response.status_code, 201, response.data)
        run = AutomationRun.objects.get()
        self.assertEqual(run.reason, 'Outcome: Switched off')
        self.assertEqual([s['result'] for s in run.steps], ['done', 'done'])
        message = Message.objects.get()
        self.assertEqual((message.source, message.status, message.text, message.provider_id),
                         ('automation', 'sent', 'Hi Flow, we tried to call you.', '3EB0AAA'))
        followup = FollowUp.objects.get(lead=self.ram)
        self.assertEqual((followup.purpose, followup.assigned_to), ('Call again', self.counselor))
        self.assertEqual(followup.scheduled_at.astimezone(NEPAL).timetz().replace(tzinfo=None), ANY_TIME)
        # The status stays what the call said: the automation has no status step.
        self.assertEqual(Lead.objects.get(pk=self.ram.pk).status, self.switched_off)
        # Editing the call again doesn't run it twice.
        call_id = response.data['id']
        self.client.patch(f'/api/leads/{self.ram.id}/calls/{call_id}/', {'status': self.switched_off.id}, format='json')
        self.assertEqual(AutomationRun.objects.count(), 1)

        history = self.client.get(f'/api/leads/{self.ram.id}/timeline/').data
        items = history['results'] if isinstance(history, dict) else history
        row = next(i for i in items if i['kind'] == 'automation')
        self.assertEqual((row['title'], row['automation_run']), ('Automation: Switched off', run.pk))
        self.assertIn('WhatsApp: To +977', row['detail'])

    def test_other_outcomes_inactive_rules_and_actions(self):
        self.make()
        self.make(name='Off', is_active=False, status=self.busy.id)
        self.call(status=self.busy.id)
        self.assertFalse(AutomationRun.objects.exists())
        self.make(name='Keen', trigger='action', action=self.interested.id, steps=[
            {'type': 'email', 'template': self.template.id},
            {'type': 'status', 'status': self.switched_off.id},
        ])
        self.call(action=self.interested.id)
        run = AutomationRun.objects.get()
        self.assertEqual([s['result'] for s in run.steps], ['done', 'done'])
        self.assertEqual(run.reason, 'Action: Seems keen')
        self.assertEqual(Lead.objects.get(pk=self.ram.pk).status, self.switched_off)
        email = EmailLog.objects.get(kind=EmailLog.Kind.LEAD_EMAIL)
        self.assertEqual((email.subject, email.to_email, email.lead_id), ('Hi Flow', self.ram.email, self.ram.pk))
        self.email_delay.assert_called_once_with(email.pk)

    def test_skips_and_failures_dont_stop_the_call(self):
        Lead.objects.filter(pk=self.ram.pk).update(phone='01-4412345', email=None)
        self.make(steps=[
            {'type': 'sms', 'text': 'Hi'}, {'type': 'email', 'template': self.template.id},
            {'type': 'followup', 'hours': 2},
        ])
        with mock.patch('apps.lead.automations.FollowUp.objects.create', side_effect=RuntimeError('boom')):
            response = self.call(status=self.switched_off.id)
        self.assertEqual(response.status_code, 201)
        steps = AutomationRun.objects.get().steps
        self.assertEqual([s['result'] for s in steps], ['skipped', 'skipped', 'failed'])
        self.assertEqual(steps[0]['detail'], 'No Nepal mobile number.')
        self.assertEqual(steps[1]['detail'], 'No email address.')

    def test_the_calls_own_next_followup_wins(self):
        self.make()
        self.call(status=self.switched_off.id, next_followup_at=(timezone.now() + timedelta(days=3)).isoformat())
        steps = AutomationRun.objects.get().steps
        self.assertEqual(steps[1], {'type': 'followup', 'result': 'skipped', 'detail': 'The next follow-up was already set.'})
        self.assertEqual(FollowUp.objects.filter(lead=self.ram).count(), 1)

    def test_not_set_up_is_skipped(self):
        self.make()
        with override_settings(**NOT_SET_UP):
            self.call(status=self.switched_off.id)
        self.assertEqual(AutomationRun.objects.get().steps[0]['detail'], "WhatsApp isn't set up on the server.")
        self.assertFalse(Message.objects.exists())

    def test_completing_a_followup_runs_it(self):
        self.make()
        followup = FollowUp.objects.create(lead=self.ram, scheduled_at=timezone.now(), assigned_to=self.admin)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                f'/api/leads/{self.ram.id}/followups/{followup.id}/complete/',
                {'next': 'done', 'status': self.switched_off.id}, format='json',
            )
        self.assertEqual(response.status_code, 200, response.data)
        run = AutomationRun.objects.get()
        self.assertEqual(run.followup, followup)
        self.assertEqual(FollowUp.objects.filter(lead=self.ram, status='pending').count(), 1)

    def test_rights_reorder_and_options(self):
        first = self.make().data['id']
        second = self.make(name='Two').data['id']
        reader = self.user_with('view_lead')
        self.client.force_authenticate(reader)
        self.assertEqual(self.client.get('/api/automations/').status_code, 200)
        self.assertEqual(self.make().status_code, 403)
        self.assertEqual(self.client.post('/api/automations/reorder/', {'ids': [second, first]}, format='json').status_code, 403)
        self.client.force_authenticate(self.user_with('add_automation', 'change_automation'))
        self.assertEqual(self.make(name='Three').status_code, 201)
        ordered = self.client.post('/api/automations/reorder/', {'ids': [second, first]}, format='json').data
        self.assertEqual([row['id'] for row in ordered][:2], [second, first])
        options = self.client.get('/api/automations/options/').data
        self.assertEqual([t['value'] for t in options['step_types']], ['followup', 'email', 'sms', 'whatsapp', 'status'])
        self.assertTrue(options['channels']['sms']['ready'])

    def test_the_roles_screen_offers_the_new_rights(self):
        codenames = {row['codename'] for row in self.all_pages('/api/permissions/')}
        self.assertTrue({'send_sms', 'send_whatsapp', 'add_automation', 'change_messagetemplate'} <= codenames)
        self.assertNotIn('add_message', codenames)

    def all_pages(self, url):
        rows, page = [], 1
        while True:
            data = self.client.get(url, {'page': page, 'page_size': 100}).data
            rows += data['results']
            if not data.get('next'):
                return rows
            page += 1


class MessageTemplateTests(Base):
    def test_save_pick_and_count(self):
        response = self.client.post('/api/message-templates/', {
            'name': 'Fee reminder', 'channel': 'sms', 'text': 'Hi {{first_name}}, please pay.',
        }, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['sms_parts'], 1)
        both = self.client.post('/api/message-templates/', {'name': 'Hello', 'text': 'Hello {{first_name}}'}, format='json')
        self.client.post('/api/message-templates/', {'name': 'WA', 'channel': 'whatsapp', 'text': 'x'}, format='json')
        names = [row['name'] for row in self.client.get('/api/message-templates/', {'channel': 'sms'}).data]
        self.assertEqual(sorted(names), ['Fee reminder', 'Hello'])
        self.assertEqual(self.client.post('/api/message-templates/', {
            'name': 'fee  REMINDER', 'text': 'x'}, format='json').data['name'], ['A saved text with this name already exists.'])
        self.assertIn('two braces', self.client.post('/api/message-templates/', {
            'name': 'Bad', 'text': 'Hi {first_name}'}, format='json').data['text'][0])

        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(f'/api/leads/{self.ram.id}/send-message/', {
                'channel': 'sms', 'text': 'Hello {{first_name}}', 'template': both.data['id'],
            }, format='json')
        saved = MessageTemplate.objects.get(pk=both.data['id'])
        self.assertEqual(saved.use_count, 1)
        self.assertIsNotNone(saved.last_used_at)

    def test_only_with_the_rights_to_save(self):
        self.client.force_authenticate(self.user_with('send_sms'))
        self.assertEqual(self.client.get('/api/message-templates/').status_code, 200)
        self.assertEqual(self.client.post('/api/message-templates/', {'name': 'A', 'text': 'x'}, format='json').status_code, 403)


class DeliveryReportTests(Base):
    def send(self, channel='sms'):
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(f'/api/leads/{self.ram.id}/send-message/', {
                'channel': channel, 'text': 'Hello'}, format='json')
        return Message.objects.get(pk=response.data['id'])

    def report(self, channel, payload, token='secret-token', method='post'):
        url = f'/api/message-reports/{channel}/?token={token}'
        self.client.force_authenticate(None)
        if method == 'get':
            return self.client.get(url + '&' + '&'.join(f'{k}={v}' for k, v in payload.items()))
        return self.client.post(url, payload, format='json')

    def test_sms_answer_is_kept_and_failed_numbers_mean_not_sent(self):
        message = self.send()
        self.assertEqual((message.provider_id, message.parts, message.cost), ('sbat_1', 1, Decimal('0.60')))
        self.post.return_value = reply(data={**SMS_SENT, 'failed_numbers': [self.ram.phone]})
        failed = self.send()
        self.assertEqual((failed.status, failed.error), ('failed', "The provider couldn't send to this number."))

    def test_whatsapp_delivered_then_read_never_back(self):
        self.post.return_value = reply(data=WA_SENT)
        message = self.send('whatsapp')
        self.assertEqual(message.provider_id, '3EB0AAA')
        update = {'event': 'messages.update', 'data': {'messageId': 'x', 'keyId': '3EB0AAA', 'status': 'DELIVERY_ACK'}}
        self.assertEqual(self.report('whatsapp', update).data, {'ok': True, 'matched': 1})
        message.refresh_from_db()
        self.assertEqual(message.delivery, 'delivered')
        self.assertIsNotNone(message.delivered_at)
        self.report('whatsapp', {**update, 'data': {**update['data'], 'status': 'READ'}})
        self.report('whatsapp', update)  # late "delivered" doesn't undo "read"
        self.report('whatsapp', {**update, 'data': {**update['data'], 'status': 'ERROR'}})
        message.refresh_from_db()
        self.assertEqual(message.delivery, 'read')
        self.assertEqual(MessageEvent.objects.filter(message=message).count(), 4)

        self.client.force_authenticate(self.admin)
        history = self.client.get(f'/api/leads/{self.ram.id}/timeline/').data
        items = history['results'] if isinstance(history, dict) else history
        self.assertEqual(next(i for i in items if i['kind'] == 'message')['title'], 'WhatsApp read')
        self.assertEqual(self.client.get(f'/api/messages/{message.id}/').data['delivery'], 'read')

    def test_sms_report_by_get_and_unmatched_kept(self):
        message = self.send()
        self.assertEqual(self.report('sms', {'batch_id': 'sbat_1', 'status': 'DELIVRD'}, method='get').status_code, 200)
        message.refresh_from_db()
        self.assertEqual(message.delivery, 'delivered')
        self.assertEqual(self.report('sms', {'id': 'nobody', 'status': 'failed'}).data['matched'], 0)
        self.assertTrue(MessageEvent.objects.filter(provider_id='nobody', message=None).exists())

    def test_token(self):
        self.assertEqual(self.report('sms', {'id': 'a'}, token='wrong').status_code, 403)
        self.assertEqual(self.report('fax', {'id': 'a'}).status_code, 404)
        with override_settings(MESSAGE_WEBHOOK_TOKEN=''):
            self.assertEqual(self.report('sms', {'id': 'a'}).status_code, 404)
        self.assertFalse(MessageEvent.objects.exists())


class ReminderMessageTests(Base):
    def setUp(self):
        super().setUp()
        self.config = ReminderConfig.load()
        self.config.is_active = True
        self.config.sms_on = True
        self.config.whatsapp_on = True
        self.config.save()

    def run_reminders(self, days=0):
        with self.captureOnCommitCallbacks(execute=True):
            return send_payment_reminders(today=self.today + timedelta(days=days), config=self.config)

    def test_due_today_goes_by_email_sms_and_whatsapp_in_bulk_sends(self):
        enrollment = self.confirmed(paid='4000', due_dates=[{'due_on': self.day(0), 'amount': '26000'}])
        other = self.confirmed(lead=self.lead(), paid='4000', due_dates=[{'due_on': self.day(0), 'amount': '26000'}])
        report = self.run_reminders()
        self.assertEqual({tuple(r['channels']) for r in report}, {('email', 'sms', 'whatsapp')})
        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(MessageBatch.objects.count(), 2)  # one per channel
        sms = Message.objects.filter(channel='sms', lead=enrollment.lead).get()
        self.assertEqual(sms.source, 'reminder')
        self.assertEqual(sms.text, f'Dear Flow, Payment due today: NPR 26,000 for Python, due {self.today.strftime("%-d %b %Y")}. '
                                   'Already paid? Please ignore this. - Skill Shikshya')
        self.assertIn('/fees/', Message.objects.get(channel='whatsapp', lead=other.lead).text)
        logs = ReminderLog.objects.filter(enrollment=enrollment)
        self.assertEqual(sorted(logs.values_list('channel', flat=True)), ['email', 'sms', 'whatsapp'])
        self.assertEqual(logs.get(channel='sms').message, sms)
        self.assertEqual(logs.get(channel='sms').status, 'sending')
        # Nothing again the same day.
        self.assertEqual(self.run_reminders(), [])

        # The bulk send delivers: the reminder row follows its message.
        for batch in MessageBatch.objects.all():
            while messaging.run_batch(batch.pk) is not None:
                pass
        self.assertEqual(logs.get(channel='sms').status, 'sent')

    def test_a_failed_message_is_tried_again_without_resending_the_email(self):
        enrollment = self.confirmed(paid='4000', due_dates=[{'due_on': self.day(0), 'amount': '26000'}])
        self.config.whatsapp_on = False
        self.config.save()
        self.run_reminders()
        self.post.return_value = reply(402, {'message': 'Low balance'})
        batch = MessageBatch.objects.get()
        messaging.run_batch(batch.pk)
        log = ReminderLog.objects.get(enrollment=enrollment, channel='sms')
        self.assertEqual((log.status, log.error), ('failed', 'Refused (402): Low balance'))
        report = self.run_reminders(1)
        self.assertEqual([r['channels'] for r in report], [['sms']])
        self.assertEqual(len(mail.outbox), 1)

    def test_steps_texts_email_off_no_number_and_cancel(self):
        self.config.message_steps = ['late']
        self.config.email_on = False
        self.config.sms_text = 'Pay {{amount_due}} now, {{name}}'
        self.config.save()
        enrollment = self.confirmed(paid='4000', due_dates=[{'due_on': self.day(0), 'amount': '26000'}])
        self.assertEqual(self.run_reminders(), [])  # due today: no email, no message steps
        report = self.run_reminders(7)
        self.assertEqual(report[0]['channels'], ['sms', 'whatsapp'])
        self.assertEqual(Message.objects.get(channel='sms').text, 'Pay NPR 26,000 now, Flow Student 2')
        cancelled = messaging.cancel_batch(MessageBatch.objects.get(channel='sms'), self.admin)
        self.assertEqual(cancelled, 1)
        self.assertEqual(ReminderLog.objects.get(enrollment=enrollment, channel='sms').status, 'skipped')

        Lead.objects.filter(pk=enrollment.lead_id).update(phone='01-4412345')
        self.config.whatsapp_on = False
        self.config.save()
        other = self.confirmed(lead=Lead.objects.create(full_name='No Phone', phone='01-111', branch=self.ktm),
                               paid='4000', due_dates=[{'due_on': self.day(-7), 'amount': '26000'}])
        self.run_reminders()
        log = ReminderLog.objects.get(enrollment=other, channel='sms')
        self.assertEqual((log.status, log.error), ('skipped', 'No mobile number.'))

    def test_settings_page(self):
        url = '/api/emails/automatic/payment_reminder/'
        page = next(row for row in self.client.get('/api/emails/automatic/').data if row['kind'] == 'payment_reminder')
        reminder = page['reminder']
        self.assertEqual(reminder['message_steps'], ['before_due', 'due_today', 'late'])
        self.assertTrue(reminder['sms_ready'])
        self.assertIn('{{amount_due}}', reminder['sms_text'])
        self.assertIn('fee_link', [v['key'] for v in reminder['message_variables']])

        bad = self.client.put(url, {'sms_text': 'Hi {{my_name}}', 'whatsapp_text': 'Hi {first_name}'}, format='json')
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(set(bad.data), {'sms_text', 'whatsapp_text'})
        off = self.client.put(url, {'email_on': False, 'sms_on': False, 'whatsapp_on': False}, format='json')
        self.assertEqual(off.data, {'email_on': ['Keep at least one of email, SMS or WhatsApp on.']})

        saved = self.client.put(url, {'sms_text': 'Pay {{amount_due}}', 'message_steps': ['late']}, format='json')
        self.assertEqual(saved.status_code, 200, saved.data)
        self.assertEqual(saved.data['reminder']['sms_text'], 'Pay {{amount_due}}')
        self.assertEqual(ReminderConfig.load().message_steps, ['late'])
        self.client.post(url + 'reset/')
        self.assertEqual(ReminderConfig.load().sms_text, '')
