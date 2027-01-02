"""Physical (in-person) counselling at the office (requirements 28 and 5).

When Visited office is turned on, the screen asks for the session's remarks.
save() keeps them as a CounsellingSession, turns Visited office on (in the
lead's edit history like the switch) and writes a "Physical counselling" row
in the history. The lead is then in the Physical counselling list (any lead
with at least one session, newest session first), which sits above Online
counseling in the sidebar.

After the remarks the screen asks what comes next: next() sets the lead's
status and/or action (the same way a call's outcome and action do) and,
optionally, a follow-up, and keeps them on the session.
"""
from django.utils import timezone

from apps.lead import actions
from apps.lead.edit_history import LEAD_FIELDS, record_edits, snapshot
from apps.lead.followup_time import reminder_for
from apps.lead.models import CounsellingSession, FollowUp, Lead, LeadChange
from apps.lead.services import ActionRefused

VISITED = {'visited_office': LEAD_FIELDS['visited_office']}


def save(lead, *, user, remarks, session_at=None):
    remarks = (remarks or '').strip()
    if not remarks:
        raise ActionRefused('Add the remarks of the counselling session.')
    lead = Lead.objects.get(pk=lead.pk)
    if not lead.visited_office:
        before = snapshot(lead, VISITED)
        lead.visited_office = True
        lead.updated_by = user
        lead.save(update_fields=['visited_office', 'updated_by', 'updated_at', 'lead_score'])
        record_edits(lead, before, snapshot(lead, VISITED), fields=VISITED, user=user)
    session = CounsellingSession.objects.create(
        lead=lead, remarks=remarks, session_at=session_at or timezone.now(), counselled_by=user,
    )
    LeadChange.objects.create(
        lead=lead, field=LeadChange.Field.COUNSELLING, to_value='Added', note=remarks, changed_by=user,
    )
    lead.mark_responded()
    return session


def next_step(session, *, user, status=None, action=None, followup_at=None, purpose=''):
    """What comes after the session: the lead's status, action and/or a follow-up."""
    if status is None and action is None and followup_at is None:
        raise ActionRefused('Pick the next status, action or follow-up.')
    lead = Lead.objects.get(pk=session.lead_id)
    fields = []
    if status is not None:
        session.status_after = status
        fields.append('status_after')
        if status.pk != lead.status_id:
            lead.status = status
            lead._changed_by = user
            lead.save(update_fields=['status', 'lead_score'])
    if action is not None:
        session.action_after = action
        fields.append('action_after')
        actions.apply(lead, action, user=user)
    if followup_at is not None:
        counselor = lead.assigned_counselor if lead.assigned_counselor and lead.assigned_counselor.is_active else user
        session.followup = FollowUp.objects.create(
            lead=lead, scheduled_at=followup_at, reminder_at=reminder_for(followup_at),
            purpose=(purpose or '').strip() or 'After physical counselling', assigned_to=counselor, created_by=user,
        )
        fields.append('followup')
    session.save(update_fields=fields)
    return session
