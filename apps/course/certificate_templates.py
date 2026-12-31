"""Certificate templates made on the CRM (CertificateTemplate).

A template is HTML with {{tokens}}, filled per certificate. The tokens are the
website admin's (skillshikshya-admin src/utils/function/certificate-print.ts),
so a template made there works here pasted as it is, plus a few of the CRM's
own. Values are HTML-escaped; a token this list doesn't know is left as it is.

The PDF of a template is made with a URL fetcher that only reads public web
addresses, data: URIs and the built-in certificate assets, so a template can't
pull a file off the server or an internal address into the PDF.
"""
import ipaddress
import re
import socket
from datetime import date
from pathlib import Path
from urllib.parse import unquote, urlparse

from django.utils.html import escape

TOKEN = re.compile(r'\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}')

# token: what it gives. Shown on the template form (GET /api/certificate-templates/tokens/).
TOKENS = {
    'full_name': "The student's name",
    'student_name': "The student's name (same as full_name)",
    'email': "The student's email",
    'phone': "The student's phone",
    'student_id': "The student's ID",
    'certificate_number': 'The certificate number, e.g. FSM260001',
    'certificate_id': 'The certificate number (same as certificate_number, as on the website admin)',
    'course_name': 'The course',
    'course_batch_name': 'The course (as the website admin prints it)',
    'batch_name': 'The batch',
    'course_batch_id': "The batch's ID",
    'enrollment_date': 'The day the batch started, e.g. 1 Jan 2026',
    'start_date': 'The day the batch started (same as enrollment_date)',
    'completion_date': 'The completion date on the certificate, e.g. 30 Mar 2026',
    'issued_on': 'The day the certificate was given',
    'remarks': "Always empty: the CRM has no remarks (kept so the website admin's templates work)",
    'course_text': "The course's certificate text (Courses › certificate text), with its bold parts",
    'verify_link': 'The page where anyone can check the certificate',
    'org_name': "The organisation's name (Settings › Organisation)",
    'logo_url': "The organisation's logo link",
    'signer_name': 'Who signs (Settings › Certificate)',
    'signer_title': "The signer's title",
    'signature_url': 'The signature image link',
    'stamp_url': 'The stamp image link',
}

ASSETS = Path(__file__).resolve().parent / 'certificate_assets'


def _date(value):
    """The website admin's date format: 1 Jan 2026."""
    return f'{value.day} {value:%b %Y}' if value else ''


def values(cert):
    """Each token's value for this certificate (not yet escaped)."""
    from django.utils import timezone

    from apps.course.certificates import about_html, verify_link
    from apps.global_config.email_design import design
    from apps.global_config.mailer import organisation
    from apps.global_config.models import CertificateSettings
    from apps.lead.emails import recipient

    enrollment = cert.enrollment
    student = enrollment.student if enrollment.student_id else None
    sign = CertificateSettings.load()
    org = organisation()
    course = cert.course_batch.course if cert.course_batch_id else None
    issued = timezone.localtime(cert.issued_at).date() if cert.issued_at else None
    return {
        'full_name': cert.student_name,
        'student_name': cert.student_name,
        'email': recipient(enrollment) or '',
        'phone': (student.phone if student and student.phone else enrollment.lead.phone) or '',
        'student_id': (student.student_id if student else '') or '',
        'certificate_number': cert.number,
        'certificate_id': cert.number,
        'course_name': cert.course_name,
        'course_batch_name': cert.course_name,
        'batch_name': cert.batch_name,
        'course_batch_id': str(cert.course_batch_id or ''),
        'enrollment_date': _date(cert.start_date),
        'start_date': _date(cert.start_date),
        'completion_date': _date(cert.completed_on),
        'issued_on': _date(issued),
        'remarks': '',  # early_reason is an internal note, never printed
        'course_text': about_html(course.certificate_text if course else ''),
        'verify_link': verify_link(cert.number),
        'org_name': org.name or 'Skill Shikshya',
        'logo_url': org.logo_url or design().logo_url or '',
        'signer_name': sign.signer_name if sign else '',
        'signer_title': sign.signer_title if sign else '',
        'signature_url': sign.signature_url if sign else '',
        'stamp_url': sign.stamp_url if sign else '',
    }


def sample_values():
    """Made-up values for a preview, with the real organisation and signer."""
    from apps.course.certificates import about_html, verify_link
    from apps.global_config.email_design import design
    from apps.global_config.mailer import organisation
    from apps.global_config.models import CertificateSettings

    sign = CertificateSettings.load()
    org = organisation()
    today = date.today()
    start = date(today.year, 1, 5)
    return {
        'full_name': 'Aarati Sharma',
        'student_name': 'Aarati Sharma',
        'email': 'aarati@example.com',
        'phone': '9800000000',
        'student_id': 'SS-00042',
        'certificate_number': 'FSM260001',
        'certificate_id': 'FSM260001',
        'course_name': 'Full Stack MERN',
        'course_batch_name': 'Full Stack MERN',
        'batch_name': 'MERN 12',
        'course_batch_id': '12',
        'enrollment_date': _date(start),
        'start_date': _date(start),
        'completion_date': _date(today),
        'issued_on': _date(today),
        'remarks': '',
        'course_text': about_html('covering **React**, **Node.js** and **MongoDB**.'),
        'verify_link': verify_link('FSM260001'),
        'org_name': org.name or 'Skill Shikshya',
        'logo_url': org.logo_url or design().logo_url or '',
        'signer_name': sign.signer_name if sign else '',
        'signer_title': sign.signer_title if sign else '',
        'signature_url': sign.signature_url if sign else '',
        'stamp_url': sign.stamp_url if sign else '',
    }


def fill(html, given):
    """The template with each known token replaced by its value, escaped.
    course_text is already safe HTML (only its bold parts are tags)."""
    def swap(match):
        name = match.group(1)
        if name not in given:
            return match.group(0)
        value = given[name]
        return str(value) if name == 'course_text' else escape(value)

    return TOKEN.sub(swap, html or '')


def unknown_tokens(html):
    """Tokens in the HTML this list doesn't fill (shown as a warning, not refused)."""
    return sorted({m.group(1) for m in TOKEN.finditer(html or '')} - set(TOKENS))


# The sheet, with no margins, put before the template's own styles: WeasyPrint
# (and a browser printing it) would otherwise use A4 portrait with about 2 cm
# margins and cut a full-page design. A template's own @page still wins.
PAGES = {'a4_portrait': 'A4 portrait', 'a4_landscape': 'A4 landscape'}
HEAD = re.compile(r'<head\b[^>]*>', re.IGNORECASE)
HTML_TAG = re.compile(r'<html\b[^>]*>', re.IGNORECASE)


def with_page(html, page_size='a4_portrait'):
    style = (
        '<style>'
        f"@page {{ size: {PAGES.get(page_size, PAGES['a4_portrait'])}; margin: 0; }}"
        'html, body { margin: 0; padding: 0; }'
        'html { -webkit-print-color-adjust: exact; print-color-adjust: exact; }'
        '</style>'
    )
    for tag in (HEAD, HTML_TAG):
        found = tag.search(html)
        if found:
            return html[:found.end()] + style + html[found.end():]
    return style + html


def render(cert):
    template = cert.template
    return with_page(fill(template.html, values(cert)), template.page_size)


def pick(course_batch, chosen=None):
    """The template a new certificate gets: the one chosen, else the newest
    active one linked to the course, else the default. None: the built-in design."""
    from apps.course.models import CertificateTemplate

    if chosen is not None:
        return chosen
    course = course_batch.course
    live = CertificateTemplate._base_manager.filter(workspace_id=course.workspace_id, is_active=True)
    return (
        live.filter(courses=course).order_by('-updated_at', '-id').first()
        or live.filter(is_default=True).first()
    )


# ---------------------------------------------------------------- PDF


def _public_host(host):
    """Every address the host has is on the public internet."""
    try:
        infos = socket.getaddrinfo(host, None)
    except (socket.gaierror, UnicodeError):
        return False
    addresses = {info[4][0] for info in infos}
    return bool(addresses) and all(ipaddress.ip_address(a.split('%')[0]).is_global for a in addresses)


def check_url(url):
    """Raise ValueError unless a template may load this: public http(s), data: or the built-in assets."""
    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    if scheme == 'data':
        return
    if scheme == 'file':
        path = Path(unquote(parsed.path)).resolve()
        if ASSETS == path.parent or ASSETS in path.parents:
            return
    elif scheme in ('http', 'https') and parsed.hostname and _public_host(parsed.hostname):
        return
    raise ValueError(f'A certificate template may not load {url[:200]}')


def url_fetcher():
    """WeasyPrint's fetcher for templates: check_url on every address, no redirects
    (a public address could redirect to an internal one)."""
    try:
        from weasyprint.urls import URLFetcher  # WeasyPrint 67 and later
    except ImportError:
        URLFetcher = None
    if URLFetcher is not None:
        class SafeURLFetcher(URLFetcher):
            def fetch(self, url, headers=None):
                check_url(url)
                return super().fetch(url, headers)

        return SafeURLFetcher(allow_redirects=False)

    from weasyprint import default_url_fetcher  # older WeasyPrint

    def fetch(url, *args, **kwargs):
        check_url(url)
        return default_url_fetcher(url, *args, **kwargs)

    return fetch


def document(html):
    """The laid-out pages (WeasyPrint), loading only what check_url allows."""
    from weasyprint import HTML

    return HTML(string=html, url_fetcher=url_fetcher()).render()


def pdf(html):
    return document(html).write_pdf()
