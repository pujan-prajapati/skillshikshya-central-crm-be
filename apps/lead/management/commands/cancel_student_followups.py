"""Cancel the open follow-ups of leads that are already students (requirement 29).

New conversions do this by themselves (services.mark_converted). This command
cleans up the students converted before that, once. Payment follow-ups stay.

    python manage.py cancel_student_followups --dry-run
    python manage.py cancel_student_followups
"""
from django.core.management.base import BaseCommand
from django.db import transaction

from apps.lead.followup_cancel import OPEN, cancel_for_new_student
from apps.lead.models import FollowUp, Lead


class Command(BaseCommand):
    help = "Cancel open follow-ups (not payment ones) of leads that are already students."

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Only count, change nothing.')

    def handle(self, *args, dry_run=False, **options):
        open_ = FollowUp.objects.filter(lead__is_converted=True, status__in=OPEN, enrollment__isnull=True)
        # No workspace is picked in a command, so every workspace's leads are seen.
        leads = Lead.objects.filter(pk__in=open_.values('lead_id'))
        self.stdout.write(f'{open_.count()} open follow-ups on {leads.count()} students.')
        if dry_run:
            self.stdout.write('Dry run: nothing changed.')
            return
        done = 0
        for lead in leads.iterator():
            with transaction.atomic():
                done += cancel_for_new_student(lead)
        self.stdout.write(self.style.SUCCESS(f'Cancelled {done} follow-ups.'))
