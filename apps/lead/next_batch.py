"""Interested in next batch: which batch, when it starts, and a call a week before (requirement 21).

When a call or a completed follow-up ends with the "Interested in next batch"
action, the screen asks which batch (or only the start date, when the batch
isn't made yet). record() saves it against the batch and sets a follow-up for
the lead's counselor one week before the start, at 10 AM Nepal time (Sunday
instead of Saturday). When that day has already passed, the follow-up is for
today, any time.

A lead has one active interest; a new one replaces it and cancels the old
follow-up. If the batch's start date changes, the open follow-ups move with
it (moved()). Becoming a student marks it joined; Not interested or Dead
leads drop it. Its follow-up is a normal follow-up: it reminds, can be
moved, completed or cancelled like any other.
"""
from datetime import datetime, time, timedelta

from django.utils import timezone

from apps.lead.followup_time import ANY_TIME, NEPAL, reminder_for, skip_day_off
from apps.lead.models import FollowUp, LeadChange, NextBatchInterest

DAYS_BEFORE = 7
CALL_AT = time(10, 0)
ACTIVE = NextBatchInterest.Status.ACTIVE


def _day(value):
    return f'{value.day} {value:%b %Y}'


def call_time(start_date):
    """When to call: a week before the start at 10 AM, or today (any time) if that has passed."""
    when = skip_day_off(datetime.combine(start_date - timedelta(days=DAYS_BEFORE), CALL_AT, tzinfo=NEPAL))
    now = timezone.now()
    if when <= now:
        return datetime.combine(now.astimezone(NEPAL).date(), ANY_TIME, tzinfo=NEPAL)
    return when


def _label(interest):
    if interest.course_batch_id:
        return interest.course_batch.name
    return interest.course.name if interest.course_id else 'Next batch'


def _purpose(interest):
    return f'Interested in {_label(interest)}, starting {_day(interest.start_date)}. Call before it starts.'


def _close(lead, status, *, user, reason):
    """Close the lead's active interest(s); their open follow-ups are cancelled."""
    from apps.lead.followup_cancel import OPEN, cancel

    closed = []
    for interest in NextBatchInterest._base_manager.filter(lead=lead, status=ACTIVE).select_related('followup'):
        interest.status = status
        interest.closed_at = timezone.now()
        interest.save(update_fields=['status', 'closed_at'])
        if interest.followup_id and interest.followup.status in OPEN:
            cancel(interest.followup, user=user, reason=reason)
        closed.append(interest)
    return closed


def record(lead, *, user, course_batch=None, start_date=None, course=None):
    """Save the lead against the batch (or course and date) and set the call a week before."""
    start_date = start_date or (course_batch.start_date if course_batch else None)
    course = course_batch.course if course_batch else (course or lead.primary_course)
    old = _close(lead, NextBatchInterest.Status.REPLACED, user=user, reason='Changed to another batch.')
    interest = NextBatchInterest.objects.create(
        lead=lead, course_batch=course_batch, course=course, start_date=start_date, created_by=user,
    )
    when = call_time(start_date)
    counselor = lead.assigned_counselor if lead.assigned_counselor and lead.assigned_counselor.is_active else user
    interest.followup = FollowUp.objects.create(
        lead=lead, scheduled_at=when, reminder_at=reminder_for(when), purpose=_purpose(interest),
        assigned_to=counselor, created_by=user,
    )
    interest.save(update_fields=['followup'])
    LeadChange.objects.create(
        lead=lead, field=LeadChange.Field.NEXT_BATCH,
        from_value=_label(old[0])[:255] if old else '', to_value=_label(interest)[:255],
        note=f'Starts {_day(start_date)}', changed_by=user,
    )
    return interest


def joined(lead, *, user=None):
    """The lead became a student: its interest is done (its follow-up is cancelled with the others)."""
    return _close(lead, NextBatchInterest.Status.JOINED, user=user, reason='The lead became a student.')


def dropped(lead, *, user=None, reason='The lead is no longer interested.'):
    return _close(lead, NextBatchInterest.Status.DROPPED, user=user, reason=reason)


def moved(course_batch):
    """The batch's start date changed: the active interests take it, and their open
    follow-ups move to a week before the new date."""
    if course_batch.start_date is None:
        return 0
    count = 0
    interests = NextBatchInterest._base_manager.filter(course_batch=course_batch, status=ACTIVE).exclude(
        start_date=course_batch.start_date,
    ).select_related('followup', 'course_batch', 'course')
    for interest in interests:
        interest.start_date = course_batch.start_date
        interest.save(update_fields=['start_date'])
        followup = interest.followup
        if followup is not None and followup.status in (FollowUp.Status.PENDING, FollowUp.Status.MISSED):
            when = call_time(course_batch.start_date)
            followup.scheduled_at = when
            followup.reminder_at = reminder_for(when)
            followup.reminder_sent = False
            followup.purpose = _purpose(interest)
            followup.save(update_fields=['scheduled_at', 'reminder_at', 'reminder_sent', 'purpose', 'updated_at'])
        count += 1
    return count


def as_json(interest):
    """The active interest as the lead APIs show it, or None."""
    if interest is None:
        return None
    followup = interest.followup
    return {
        'id': interest.id,
        'course_batch': interest.course_batch_id,
        'course_batch_name': interest.course_batch.name if interest.course_batch_id else None,
        'course': interest.course_id,
        'course_name': interest.course.name if interest.course_id else None,
        'start_date': interest.start_date.isoformat(),
        'followup': followup.id if followup else None,
        'followup_at': followup.scheduled_at.isoformat() if followup else None,
        'followup_status': followup.status if followup else None,
    }


def active_for(lead):
    """The lead's active interest (uses the list's prefetch when there is one)."""
    prefetched = getattr(lead, 'active_next_batch', None)
    if prefetched is not None:
        return prefetched[0] if prefetched else None
    return NextBatchInterest._base_manager.filter(lead=lead, status=ACTIVE).select_related(
        'course_batch', 'course', 'followup',
    ).first()
