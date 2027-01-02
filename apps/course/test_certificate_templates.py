"""Certificate templates made on the CRM, and choosing which Google Chat
notices a certificate posts when it is given (save, send, save and send,
save for future)."""
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import Group, Permission

from apps.account.models import User
from apps.course import certificate_templates
from apps.course.closing import nepal_today
from apps.course.models import Certificate, CertificateTemplate, CourseBatch
from apps.course.test_flow_batches import FlowBase
from apps.global_config.models import CertificateSettings

WEBHOOK = 'https://chat.googleapis.com/v1/spaces/AAA/messages?key=k&token=t'
SAVED, SENT = 'Certificate saved', 'Certificate issued and emailed'
EMAILED, RESENT = 'Certificate emailed', 'Certificate re-sent'
BEFORE_END, FUTURE_DATE = '⚠️ Given before the batch ends', '⚠️ Future completion date'
ALL = ['save', 'send', 'save_and_send', 'save_for_future']


class Base(FlowBase):
    def setUp(self):
        super().setUp()
        self.batch = self._batch('Python 14', seats=5, ends=30)
        self.student = self._enroll(self.batch)
        self._ok(self._confirm(self.student))
        row = CertificateSettings.load() or CertificateSettings()
        row.chat_webhook = WEBHOOK
        row.save()

    def give(self, **extra):
        body = {'course_batch': self.batch.id, 'enrollments': [self.student.id], **extra}
        return self.client.post('/api/certificates/give/', body, format='json')

    def cards(self, step):
        """The Chat cards a step posts (titles), the worker's post faked."""
        with mock.patch('apps.course.tasks.post_certificate_card.delay') as delay:
            with self.captureOnCommitCallbacks(execute=True):
                response = step()
        return response, [call.args[0]['text'] for call in delay.call_args_list]

    def end_batch(self, batch=None):
        batch = batch or self.batch
        CourseBatch.objects.filter(pk=batch.pk).update(end_date=nepal_today() - timedelta(days=1))

    def person(self, *codenames):
        """A user whose role has these rights (and may give certificates)."""
        group = Group.objects.create(name='Role ' + '-'.join(codenames))
        group.permissions.add(*Permission.objects.filter(
            codename__in=['view_enrollment', 'change_enrollment', *codenames],
        ))
        user = User.objects.create_user(email=f"{'-'.join(codenames) or 'giver'}@test.com", name='Giver', password='x')
        user.groups.add(group)
        return User.objects.get(pk=user.pk)


class ChatNoticeTests(Base):
    def test_left_out_every_notice_is_on(self):
        self.end_batch()
        response, titles = self.cards(lambda: self.give(send=False))
        given = self._ok(response, 201)['given'][0]
        self.assertEqual(given['chat_triggers'], ALL)
        self.assertEqual(titles, [SAVED])

    def test_save_and_send_off_posts_nothing_but_still_emails(self):
        self.end_batch()
        response, titles = self.cards(lambda: self.give(chat_triggers=['save', 'send']))
        given = self._ok(response, 201)['given'][0]
        self.assertEqual(titles, [])
        self.assertEqual(given['email_attempts'], 1)  # the email is not a Chat notice

    def test_save_off(self):
        self.end_batch()
        _, titles = self.cards(lambda: self.give(send=False, chat_triggers=['save_and_send']))
        self.assertEqual(titles, [])

    def test_send_later_follows_the_send_notice(self):
        self.end_batch()
        given = self._ok(self.give(send=False, chat_triggers=['save']), 201)['given'][0]
        _, titles = self.cards(lambda: self.client.post(f"/api/certificates/{given['id']}/send/"))
        self.assertEqual(titles, [])
        self.assertEqual(Certificate.objects.get().email_attempts, 1)

        # Turned on afterwards: the re-send posts.
        self._ok(self.client.patch(
            f"/api/certificates/{given['id']}/chat-notices/", {'chat_triggers': ['send']}, format='json',
        ))
        _, titles = self.cards(lambda: self.client.post(f"/api/certificates/{given['id']}/send/"))
        self.assertEqual(titles, [RESENT])

    def test_none_chosen_posts_nothing(self):
        _, titles = self.cards(lambda: self.give(chat_triggers=[]))
        self.assertEqual(titles, [])
        self.assertEqual(Certificate.objects.get().chat_triggers, [])

    def test_unknown_notice_is_refused(self):
        response = self.give(chat_triggers=['save', 'cancel'])
        self.assertEqual(response.status_code, 400)
        self.assertIn('chat_triggers', response.data)

    def test_order_is_kept_and_repeats_dropped(self):
        given = self._ok(self.give(chat_triggers=['save_for_future', 'save', 'save']), 201)['given'][0]
        self.assertEqual(given['chat_triggers'], ['save', 'save_for_future'])

    # ------------------------------------------------------------ save for future

    def test_given_while_the_batch_runs_warns(self):
        response, titles = self.cards(lambda: self.give(send=False))
        self._ok(response, 201)
        self.assertEqual(titles, [BEFORE_END, SAVED])

    def test_running_batch_without_end_date_warns(self):
        CourseBatch.objects.filter(pk=self.batch.pk).update(end_date=None)
        _, titles = self.cards(lambda: self.give(send=False))
        self.assertEqual(titles, [BEFORE_END, SAVED])

    def test_save_for_future_off(self):
        _, titles = self.cards(lambda: self.give(send=False, chat_triggers=['save']))
        self.assertEqual(titles, [SAVED])

    def test_a_future_date_gives_the_future_date_card_once(self):
        later = str(nepal_today() + timedelta(days=3))
        _, titles = self.cards(lambda: self.give(send=False, completed_on=later, early_reason='Visa'))
        self.assertEqual(titles, [FUTURE_DATE, SAVED])
        Certificate.objects.all().delete()
        _, titles = self.cards(
            lambda: self.give(send=False, completed_on=later, early_reason='Visa', chat_triggers=['save']),
        )
        self.assertEqual(titles, [SAVED])

    def test_closing_the_batch_is_not_save_for_future(self):
        response, titles = self.cards(lambda: self._close(self.batch, close_anyway=True, send=False))
        self._ok(response)
        self.assertEqual(titles, [SAVED])

    def test_closing_the_batch_takes_a_choice(self):
        response, titles = self.cards(
            lambda: self._close(self.batch, close_anyway=True, send=False, chat_triggers=['send']),
        )
        self._ok(response)
        self.assertEqual(titles, [])
        self.assertEqual(Certificate.objects.get().chat_triggers, ['send'])

    # ------------------------------------------------------------ who may choose

    def test_choosing_needs_the_right(self):
        self._as(self.person())
        self._refused(self.give(chat_triggers=['save']), "can't choose the Google Chat notices")
        given = self._ok(self.give(send=False), 201)['given'][0]  # not choosing is fine
        self.assertEqual(given['chat_triggers'], ALL)
        response = self.client.patch(
            f"/api/certificates/{given['id']}/chat-notices/", {'chat_triggers': []}, format='json',
        )
        self.assertEqual(response.status_code, 403)

    def test_the_right_lets_a_giver_choose(self):
        self._as(self.person('choose_chat_notices'))
        given = self._ok(self.give(send=False, chat_triggers=['save']), 201)['given'][0]
        self.assertEqual(given['chat_triggers'], ['save'])

    def test_closing_with_a_choice_needs_the_right(self):
        self._as(self.person('change_coursebatch'))
        self._refused(
            self._close(self.batch, close_anyway=True, chat_triggers=['save']), "can't choose the Google Chat notices",
        )
        self.assertFalse(CourseBatch.objects.filter(pk=self.batch.pk, status='closed').exists())

    def test_options_for_the_form(self):
        data = self._ok(self.client.get('/api/certificates/chat-notices/'))
        self.assertEqual([o['value'] for o in data['options']], ALL)
        self.assertEqual(data['default'], ALL)
        self.assertTrue(data['can_choose'])
        self.assertTrue(data['chat_space_set'])
        self._as(self.person())
        self.assertFalse(self._ok(self.client.get('/api/certificates/chat-notices/'))['can_choose'])


class TemplateTests(Base):
    HTML = '<html><body><h1>{{full_name}}</h1><p>{{course_batch_name}} · {{ certificate_number }}</p>{{nope}}</body></html>'

    def make(self, **extra):
        body = {'name': 'Classic', 'html': self.HTML, **extra}
        return self.client.post('/api/certificate-templates/', body, format='json')

    def test_admin_makes_one_and_it_lists(self):
        made = self._ok(self.make(courses=[self.python.id]), 201)
        self.assertEqual(made['course_names'], ['Python'])
        self.assertEqual(made['unknown_tokens'], ['nope'])
        self.assertEqual(made['created_by_name'], 'Admin')
        rows = self._ok(self.client.get('/api/certificate-templates/'))['results']
        self.assertEqual([r['name'] for r in rows], ['Classic'])

    def test_names_are_unique_and_html_is_needed(self):
        self._ok(self.make(), 201)
        self.assertEqual(self.make(name=' classic ').status_code, 400)
        self.assertEqual(self.make(name='Other', html='  ').status_code, 400)

    def test_rights(self):
        self._as(self.person())
        self.assertEqual(self.make().status_code, 403)
        self._ok(self.client.get('/api/certificate-templates/'))  # anyone signed in can pick one
        self._as(self.person('add_certificatetemplate'))
        self._ok(self.make(), 201)

    def test_one_default(self):
        first = self._ok(self.make(is_default=True), 201)
        second = self._ok(self.make(name='Modern', is_default=True), 201)
        self.assertFalse(CertificateTemplate.objects.get(pk=first['id']).is_default)
        self.assertTrue(CertificateTemplate.objects.get(pk=second['id']).is_default)
        response = self.client.patch(
            f"/api/certificate-templates/{second['id']}/", {'is_active': False}, format='json',
        )
        self.assertEqual(response.status_code, 400)

    def test_give_with_a_template_fills_it_escaped(self):
        made = self._ok(self.make(), 201)
        given = self._ok(self.give(send=False, template=made['id']), 201)['given'][0]
        self.assertEqual((given['template'], given['template_name']), (made['id'], 'Classic'))
        Certificate.objects.update(student_name='Ram <b>Bahadur</b>')
        cert = Certificate.objects.get()
        html = certificate_templates.render(cert)
        self.assertIn('<h1>Ram &lt;b&gt;Bahadur&lt;/b&gt;</h1>', html)
        self.assertIn(f'Python · {cert.number}', html)
        self.assertIn('{{nope}}', html)  # unknown tokens are left alone
        public = self._ok(self.client.get(f'/api/public/certificates/{cert.number}/', {'html': 1}))
        self.assertEqual(public['html'], html)
        pdf = self.client.get(f'/api/certificates/{cert.id}/pdf/')
        self.assertEqual(pdf.status_code, 200)
        self.assertTrue(pdf.content.startswith(b'%PDF'))

    def test_the_course_template_then_the_default_then_built_in(self):
        given = self._ok(self.give(send=False), 201)['given'][0]
        self.assertIsNone(given['template'])  # none made: the built-in design
        Certificate.objects.all().delete()
        default = self._ok(self.make(name='Default', is_default=True), 201)
        self.assertEqual(self._ok(self.give(send=False), 201)['given'][0]['template'], default['id'])
        Certificate.objects.all().delete()
        linked = self._ok(self.make(name='Python one', courses=[self.python.id]), 201)
        self.assertEqual(self._ok(self.give(send=False), 201)['given'][0]['template'], linked['id'])

    def test_a_turned_off_template_cant_be_given(self):
        made = self._ok(self.make(is_active=False), 201)
        self._refused(self.give(template=made['id']), 'turned off')
        self._refused(self.give(template=999999), 'not found')

    def test_a_used_template_cant_be_deleted(self):
        made = self._ok(self.make(), 201)
        self._ok(self.give(send=False, template=made['id']), 201)
        self._refused(self.client.delete(f"/api/certificate-templates/{made['id']}/"), 'Turn it off')
        unused = self._ok(self.make(name='Unused'), 201)
        self.assertEqual(self.client.delete(f"/api/certificate-templates/{unused['id']}/").status_code, 204)

    def test_tokens_and_preview(self):
        tokens = self._ok(self.client.get('/api/certificate-templates/tokens/'))
        self.assertIn('{{full_name}}', [t['token'] for t in tokens])
        preview = self._ok(self.client.post('/api/certificate-templates/preview/', {'html': self.HTML}, format='json'))
        self.assertIn('<h1>Aarati Sharma</h1>', preview['html'])
        self.assertEqual(preview['unknown_tokens'], ['nope'])
        pdf = self.client.post('/api/certificate-templates/preview/?as=pdf', {'html': self.HTML}, format='json')
        self.assertTrue(pdf.content.startswith(b'%PDF'))
        self._as(self.person())
        response = self.client.post('/api/certificate-templates/preview/', {'html': self.HTML}, format='json')
        self.assertEqual(response.status_code, 403)

    def test_a_template_cant_read_server_files_or_internal_addresses(self):
        for url in ('file:///etc/passwd', 'http://127.0.0.1:8000/admin/', 'http://169.254.169.254/latest/',
                    'http://localhost/', 'ftp://example.com/x'):
            with self.assertRaises(ValueError, msg=url):
                certificate_templates.check_url(url)
        certificate_templates.check_url((certificate_templates.ASSETS / 'leaf.jpg').as_uri())
        certificate_templates.check_url('data:text/plain,hi')
        with self.assertRaises(ValueError):  # no climbing out of the assets folder
            certificate_templates.check_url((certificate_templates.ASSETS / '..' / 'models.py').as_uri())

    def test_a_template_pdf_skips_what_it_may_not_load(self):
        html = '<p>Hi</p><img src="file:///etc/passwd"><a rel="attachment" href="file:///etc/hostname">x</a>'
        with self.assertLogs('weasyprint', level='WARNING'):
            pdf = certificate_templates.pdf(html)
        self.assertTrue(pdf.startswith(b'%PDF'))
        self.assertNotIn(b'hostname', pdf)


class TemplatePageTests(Base):
    """A full-page design fills one sheet: no default margins cutting it."""

    SHEET = '<html><head><style>.c { width: 210mm; height: 297mm; background: #eee; }</style></head><body><div class="c">{{full_name}}</div></body></html>'

    def pages(self, html):
        return [(round(p.width), round(p.height)) for p in certificate_templates.document(html).pages]

    def test_an_a4_portrait_sheet_is_one_page_without_margins(self):
        self.assertEqual(self.pages(certificate_templates.with_page(self.SHEET, 'a4_portrait')), [(794, 1123)])
        self.assertIn('margin: 0;', certificate_templates.with_page(self.SHEET))

    def test_landscape(self):
        html = self.SHEET.replace('width: 210mm; height: 297mm', 'width: 297mm; height: 210mm')
        self.assertEqual(self.pages(certificate_templates.with_page(html, 'a4_landscape')), [(1123, 794)])

    def test_the_templates_own_page_rule_wins(self):
        html = self.SHEET.replace('<style>', '<style>@page { size: 100mm 100mm; margin: 0 }')
        self.assertEqual(self.pages(certificate_templates.with_page(html, 'a4_portrait')), [(378, 378)])

    def test_the_rule_goes_first_even_without_a_head(self):
        self.assertTrue(certificate_templates.with_page('<p>x</p>').startswith('<style>@page { size: A4 portrait'))
        self.assertIn('<html lang="en"><style>@page', certificate_templates.with_page('<html lang="en"><body/></html>'))

    def test_the_certificate_uses_its_templates_page(self):
        made = self._ok(self.client.post('/api/certificate-templates/', {
            'name': 'Wide', 'html': self.SHEET, 'page_size': 'a4_landscape',
        }, format='json'), 201)
        self.assertEqual(made['page_size'], 'a4_landscape')
        self._ok(self.give(send=False, template=made['id']), 201)
        html = certificate_templates.render(Certificate.objects.get())
        self.assertIn('size: A4 landscape; margin: 0', html)
        preview = self._ok(self.client.post('/api/certificate-templates/preview/', {
            'html': self.SHEET, 'page_size': 'a4_landscape',
        }, format='json'))
        self.assertIn('size: A4 landscape', preview['html'])
