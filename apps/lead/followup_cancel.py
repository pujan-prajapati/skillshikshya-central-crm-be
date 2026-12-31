"""Cancelling a follow-up, with the reason, who and when (requirement 23).

A cancelled follow-up is never deleted: it stays in the lead's history as
cancelled, with the reason, and stops sending reminders and missed alerts
(those jobs only look at pending follow-ups). Only pending and missed
follow-ups can be cancelled.

When a lead becomes a student its open follow-ups are cancelled the same way
(requirement 29), except the payment follow-ups of its enrollments, which the
team still needs for dues.
"""
from django.utils import timezone

from apps.lead.models import FollowUp, LeadChange
from apps.lead.services import ActionRefused

OPEN = (FollowUp.Status.PENDING, FollowUp.Status.MISSED)
BECAME_STUDENT = 'The lead became a student.'


def cancel(followup, *, user, reason):
    """Cancel one follow-up. Raises ActionRefused when there is no reason or it is not open."""
    reason = (reason or '').strip()
    if not reason:
        raise ActionRefused('Say why the follow-up is cancelled.')
    if followup.status not in OPEN:
        raise ActionRefused(f'This follow-up is already {followup.get_status_display().lower()}.')
    was = followup.get_status_display()
    followup.status = FollowUp.Status.CANCELLED
    followup.cancel_reason = reason
    followup.cancelled_by = user
    followup.cancelled_at = timezone.now()
    followup.updated_by = user
    followup.save(update_fields=['status', 'cancel_reason', 'cancelled_by', 'cancelled_at', 'updated_by', 'updated_at'])
    purpose = (followup.purpose or '').strip()
    LeadChange.objects.create(
        lead_id=followup.lead_id, field=LeadChange.Field.FOLLOWUP_STATUS,
        from_value=was, to_value=FollowUp.Status.CANCELLED.label,
        note=' · '.join(p for p in (f'Reason: {reason}', purpose) if p), changed_by=user,
    )
    return followup


def cancel_for_new_student(lead, *, user=None):
    """Cancel the lead's open follow-ups now that it is a student. Payment follow-ups stay."""
    open_ = FollowUp.objects.filter(lead=lead, status__in=OPEN, enrollment__isnull=True)
    done = [cancel(f, user=user, reason=BECAME_STUDENT) for f in open_.select_related('lead')]
    return len(done)
