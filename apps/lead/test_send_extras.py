"""Bulk sends: extra addresses and numbers typed in, and the sends history
(email batches; SMS / WhatsApp batches keep who was skipped and their source).

Nothing reaches a provider or the Celery broker: requests.post and the tasks'
delay are replaced (apps.lead.test_automations.Base).
"""
from apps.global_config.models import EmailLog
from apps.lead import messaging
from apps.lead.models import EmailBatch, Lead, Message, MessageBatch
from apps.lead.test_automations import Base


class ExtraEmailTests(Base):
    def setUp(self):
        super().setUp()
        self.no_email = self.lead()
        Lead.objects.filter(pk=self.no_email.pk).update(email='')

    def bulk_email(self, **body):
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post('/api/leads/bulk-email/', {
                'subject': 'Hello {{first_name}}', 'body': '<p>From {{my_name}}, about {{course}}</p>',
                'leads': [self.ram.id, self.no_email.id], **body,
            }, format='json')

    def test_dry_run_lists_typed_addresses_good_bad_and_already_picked(self):
        response = self.bulk_email(
            dry_run=True, extra_emails=f'Boss@Office.test, not-an-email; {self.ram.email.upper()}\nhr@office.test',
        )
        self.assertEqual(response.status_code, 200, response.data)
        extra = response.data['extra_emails']
        self.assertEqual(extra['sending'], ['boss@office.test', 'hr@office.test'])
        self.assertEqual(extra['already_picked'], 1)
        self.assertEqual(extra['invalid'], ['not-an-email'])
        self.assertEqual(extra['blank'], ['First name', 'Course'])
        self.assertEqual(response.data['sending'], 3)  # Ram and the two typed in

    def test_a_bad_address_refuses_the_send(self):
        response = self.bulk_email(extra_emails='boss@office.test, nope')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['extra_emails'], ['Not a valid email address: nope.'])
        self.assertFalse(EmailLog.objects.exists())
        too_many = ', '.join(f'p{i}@office.test' for i in range(51))
        self.assertEqual(self.bulk_email(extra_emails=too_many).status_code, 400)

    def test_typed_addresses_get_it_with_the_lead_variables_blank_and_one_batch_keeps_it_all(self):
        response = self.bulk_email(extra_emails=['boss@office.test'])
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['sent'], 2)
        self.assertEqual(response.data['skipped'], [
            {'id': self.no_email.id, 'name': self.no_email.display_name, 'reason': 'No email address'},
        ])
        typed = EmailLog.objects.get(to_email='boss@office.test')
        self.assertIsNone(typed.lead_id)
        self.assertEqual(typed.subject, 'Hello')  # "Hello {{first_name}}" with no lead
        self.assertIn('From Admin', typed.body_text)
        self.assertEqual(EmailLog.objects.get(lead=self.ram).subject, f'Hello {self.ram.full_name.split()[0]}')

        batch = response.data['batch']
        self.assertEqual(batch['status'], 'sending')  # the emails wait in the (mocked) queue
        self.assertEqual(batch['counts'], {'total': 2, 'queued': 2, 'sent': 0, 'failed': 0, 'not_sent': 0, 'typed_in': 1})
        self.assertEqual(batch['extra_emails'], ['boss@office.test'])
        self.assertEqual(len(batch['skipped']), 1)

        # Later: one went, one failed. The history still has it all.
        EmailLog.objects.filter(lead=self.ram).update(status=EmailLog.Status.SENT)
        EmailLog.objects.filter(pk=typed.pk).update(status=EmailLog.Status.FAILED, error='Mailbox full')
        listed = self.client.get('/api/email-batches/').data['results']
        self.assertEqual([b['id'] for b in listed], [batch['id']])
        self.assertEqual(listed[0]['status'], 'done')
        self.assertEqual((listed[0]['counts']['sent'], listed[0]['counts']['failed']), (1, 1))
        failed = self.client.get(f'/api/email-batches/{batch["id"]}/emails/?status=failed').data['results']
        self.assertEqual([(e['to_email'], e['error'], e['typed_in']) for e in failed],
                         [('boss@office.test', 'Mailbox full', True)])
        self.assertEqual(self.client.get(f'/api/email-batches/{batch["id"]}/emails/').data['count'], 2)

    def test_typed_addresses_alone_are_enough(self):
        response = self.bulk_email(leads=[], extra_emails='boss@office.test')
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['sent'], 1)
        response = self.bulk_email(leads=[], extra_emails='')
        self.assertEqual(response.status_code, 400)

    def test_nobody_to_email_makes_no_batch(self):
        response = self.bulk_email(leads=[self.no_email.id])
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['sent'], 0)
        self.assertIsNone(response.data['batch'])
        self.assertFalse(EmailBatch.objects.exists())

    def test_the_history_needs_the_right_to_see_leads(self):
        user = self.user_with()
        self.client.force_authenticate(user)
        self.assertEqual(self.client.get('/api/email-batches/').status_code, 403)
        self.client.force_authenticate(self.user_with('view_lead'))
        self.assertEqual(self.client.get('/api/email-batches/').status_code, 200)


class ExtraNumberTests(Base):
    def setUp(self):
        super().setUp()
        self.sita = self.lead()
        self.no_phone = self.lead()
        Lead.objects.filter(pk=self.no_phone.pk).update(phone='')

    def bulk(self, **body):
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post('/api/leads/bulk-message/', {
                'channel': 'whatsapp', 'text': 'Hi {{first_name}}', 'leads': [self.ram.id, self.sita.id], **body,
            }, format='json')

    def test_dry_run_lists_typed_numbers(self):
        response = self.bulk(
            dry_run=True, leads=[self.ram.id, self.no_phone.id],
            extra_numbers=f'9800000001, 12345, {self.ram.phone}, +44 7700 900123',
        )
        self.assertEqual(response.status_code, 200, response.data)
        extra = response.data['extra_numbers']
        self.assertEqual(extra['sending'], ['+9779800000001', '+447700900123'])  # WhatsApp takes other countries
        self.assertEqual(extra['already_picked'], 1)
        self.assertEqual(extra['invalid'], ['12345'])
        self.assertEqual(extra['blank'], ['First name'])
        self.assertEqual(response.data['sending'], 3)

    def test_sms_takes_only_nepal_mobiles(self):
        response = self.bulk(channel='sms', extra_numbers='9800000001, +44 7700 900123')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['extra_numbers'], ['Not a valid phone number: +44 7700 900123.'])

    def test_typed_numbers_join_the_batch_and_the_batch_keeps_who_was_skipped(self):
        response = self.bulk(leads=[self.ram.id, self.no_phone.id], extra_numbers='9800000001')
        self.assertEqual(response.status_code, 201, response.data)
        batch = MessageBatch.objects.get()
        self.assertEqual(batch.source, MessageBatch.Source.BULK)
        self.assertEqual(batch.skipped, [
            {'id': self.no_phone.id, 'name': self.no_phone.display_name, 'reason': messaging.NO_NUMBER['whatsapp']},
        ])
        typed = Message.objects.get(to_phone='+9779800000001')
        self.assertIsNone(typed.lead_id)
        self.assertEqual(typed.text, 'Hi')  # "Hi {{first_name}}" with no lead
        self.assertEqual(response.data['queued'], 2)

        payload = self.client.get(f'/api/message-batches/{batch.pk}/').data
        self.assertEqual((payload['source'], payload['source_display']), ('bulk', 'Bulk send'))
        self.assertEqual(len(payload['skipped']), 1)
        self.assertEqual(self.client.get('/api/message-batches/?source=reminder').data['count'], 0)

    def test_typed_numbers_alone_are_enough(self):
        response = self.bulk(leads=[], extra_numbers='9800000001')
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(Message.objects.get().to_phone, '+9779800000001')

    def test_reminder_batches_say_so(self):
        batch = messaging.open_batch(channel='sms', text='x', source=MessageBatch.Source.REMINDER)
        self.assertEqual(self.client.get(f'/api/message-batches/{batch.pk}/').data['source_display'], 'Payment reminder')
