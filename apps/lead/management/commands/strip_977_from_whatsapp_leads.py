"""Save WhatsApp leads' numbers without the 977 in front (requirement 24).

New WhatsApp (Orbit chat) leads are saved without it already
(apps/orbitchat/contacts._phone). This fixes the ones saved before, once:
the lead's phone and second phone, its students' phones and its open
follow-ups' numbers. Each lead gets a "Lead details edited" history row.

    python manage.py strip_977_from_whatsapp_leads --dry-run
    python manage.py strip_977_from_whatsapp_leads
    python manage.py strip_977_from_whatsapp_leads --all-sources   # every lead, not only WhatsApp

Calls already logged keep the number that was dialled.
"""
from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Q

from apps.lead.edit_history import LEAD_FIELDS, record_edits, snapshot
from apps.lead.models import FollowUp, Lead
from apps.lead.phones import local_number

PHONE_FIELDS = {k: LEAD_FIELDS[k] for k in ('phone', 'secondary_phone')}
WHATSAPP = Q(custom_data__orbitchat_channel='whatsapp') | Q(source__name__iexact='whatsapp')
STARTS_977 = Q(phone__regex=r'^\+?\s*977') | Q(secondary_phone__regex=r'^\+?\s*977')


def _fix(obj, fields):
    """Strip 977 from these fields of obj (not saved). Returns the names changed."""
    changed = []
    for name in fields:
        value = getattr(obj, name)
        local = local_number(value)
        if value and local != value:
            setattr(obj, name, local)
            changed.append(name)
    return changed


class Command(BaseCommand):
    help = 'Remove the leading 977 from the phone numbers of WhatsApp leads.'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Only list, change nothing.')
        parser.add_argument('--all-sources', action='store_true', help='Every lead, not only WhatsApp ones.')

    def handle(self, *args, dry_run=False, all_sources=False, **options):
        # No workspace is picked in a command, so every workspace's leads are seen.
        leads = Lead.objects.filter(STARTS_977)
        if not all_sources:
            leads = leads.filter(WHATSAPP)
        fixed = students = followups = 0
        for lead in leads.order_by('pk').iterator():
            before = snapshot(lead, PHONE_FIELDS)
            names = _fix(lead, PHONE_FIELDS)
            if not names:
                continue  # 977 but not 977 + 10 digits: left as it is
            fixed += 1
            self.stdout.write(f'{lead.reference_number}: {before["phone"]} → {lead.phone}')
            if dry_run:
                continue
            with transaction.atomic():
                lead.save(update_fields=[*names, 'lead_score'])
                record_edits(lead, before, snapshot(lead, PHONE_FIELDS), fields=PHONE_FIELDS, user=None)
                for student in lead.students.all():
                    if _fix(student, ('phone', 'secondary_phone')):
                        student.save(update_fields=['phone', 'secondary_phone'])
                        students += 1
                for followup in FollowUp._base_manager.filter(
                    lead=lead, status__in=(FollowUp.Status.PENDING, FollowUp.Status.MISSED),
                ).exclude(phone=''):
                    if _fix(followup, ('phone',)):
                        FollowUp._base_manager.filter(pk=followup.pk).update(phone=followup.phone)
                        followups += 1
        verb = 'Would fix' if dry_run else 'Fixed'
        self.stdout.write(self.style.SUCCESS(
            f'{verb} {fixed} leads' + ('' if dry_run else f', {students} students, {followups} follow-ups') + '.'
        ))
