"""Automations (requirement 1): when a call or a follow-up ends with an action
or an outcome (status), do steps for the lead. Settings › Automations.

An automation is "When <action> is picked" or "When the call's outcome is
<status>", and a list of steps done in order (Automation.steps):

- followup: a follow-up in N days (any time that day, or at a time) or in N
  hours, for the lead's counselor or whoever logged the call. Skipped when
  the call or the follow-up already set the next follow-up itself;
- email: a saved email (Email templates), to the lead's address;
- sms / whatsapp: a text with {{variables}}, sent at once (apps.lead.messaging);
- status: the lead's status becomes this one. Nothing else changes a status:
  an automation never does unless it has this step (requirement 2).

It runs when a call is logged (POST leads/{id}/calls/), when a call is edited
to a new action or outcome, and when a follow-up is completed with an action
or a status. It acts for the workspace, so the person logging the call needs
no right to email or message; they are recorded as who did it. A call or a
follow-up runs each automation once (AutomationRun, unique per call and per
follow-up), even when edited again.

A step that can't be done (no number, channel not set up, saved email
deleted) is skipped, and one that breaks is marked failed; the others still
run and the call is saved either way. Each run, with what every step did,
shows in the lead's history.
"""
import logging
from datetime import datetime, time, timedelta

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from apps.lead.followup_time import ANY_TIME, NEPAL, reminder_for, skip_day_off
from apps.lead.models import Automation, AutomationRun, EmailTemplate, FollowUp, Lead, LeadStatus

logger = logging.getLogger(__name__)

DONE, SKIPPED, FAILED = 'done', 'skipped', 'failed'
STEP_TYPES = ('followup', 'email', 'sms', 'whatsapp', 'status')
STEP_LABELS = {
    'followup': 'Follow-up', 'email': 'Email', 'sms': 'SMS', 'whatsapp': 'WhatsApp', 'status': 'Status',
}
MAX_STEPS = 10
MAX_DAYS = 90
MAX_HOURS = 72
ASSIGN_TO = ('counselor', 'caller')


def matching(*, action=None, status=None):
    """The active automations for this action and outcome, in their order."""
    rule = Q()
    if action is not None:
        rule |= Q(trigger=Automation.Trigger.ACTION, action=action)
    if status is not None:
        rule |= Q(trigger=Automation.Trigger.STATUS, status=status)
    if not rule:
        return []
    return list(Automation.objects.filter(rule, is_active=True).order_by('position', 'id'))


def run(lead, *, user, action=None, status=None, call=None, followup=None, has_next_followup=False):
    """Run the automations for this action and outcome. Returns the runs made.

    Never raises: the call or follow-up that set it off is saved whatever happens here.
    """
    try:
        return _run(lead, user=user, action=action, status=status, call=call, followup=followup,
                    has_next_followup=has_next_followup)
    except Exception:  # noqa: BLE001 - an automation must never undo the call
        logger.exception('Automations for lead %s failed', getattr(lead, 'pk', None))
        return []


def _run(lead, *, user, action, status, call, followup, has_next_followup):
    automations = matching(action=action, status=status)
    if not automations:
        return []
    runs = []
    for automation in automations:
        lead = Lead.objects.get(pk=lead.pk)  # fresh: an earlier step may have changed it
        if automation.trigger == Automation.Trigger.ACTION:
            reason = f'Action: {action.name}'
        else:
            reason = f'Outcome: {status.name}'
        try:
            with transaction.atomic():
                record = AutomationRun.objects.create(
                    workspace_id=lead.workspace_id, automation=automation, automation_name=automation.name,
                    lead=lead, call=call, followup=followup, reason=reason[:200], created_by=user,
                )
        except IntegrityError:
            continue  # this call (or follow-up) already ran it
        context = {
            'user': user, 'automation': automation, 'has_next_followup': has_next_followup,
        }
        results = []
        for step in automation.steps or []:
            result = _do(step, Lead.objects.get(pk=lead.pk), context)
            results.append(result)
            if result.get('followup'):
                # One follow-up per run is enough: a later follow-up step isn't another one.
                context['has_next_followup'] = True
        record.steps = results
        record.save(update_fields=['steps'])
        runs.append(record)
    return runs


def _do(step, lead, context):
    kind = step.get('type') if isinstance(step, dict) else None
    handler = HANDLERS.get(kind)
    if handler is None:
        return {'type': kind or '', 'result': SKIPPED, 'detail': 'Unknown step.'}
    try:
        with transaction.atomic():
            return {'type': kind, **handler(step, lead, context)}
    except Exception as exc:  # noqa: BLE001 - kept on the run, the next steps still go
        logger.exception('Automation %s step %s failed for lead %s', context['automation'].pk, kind, lead.pk)
        return {'type': kind, 'result': FAILED, 'detail': f'Failed: {exc.__class__.__name__}.'}


# Steps ----------------------------------------------------------------------------


def followup_time(step, *, now=None):
    """When a follow-up step's follow-up is due."""
    now = now or timezone.now()
    if step.get('hours'):
        when = now + timedelta(hours=int(step['hours']))
    else:
        day = now.astimezone(NEPAL).date() + timedelta(days=int(step.get('days') or 0))
        at = step.get('time')
        if at:
            hours, minutes = (int(part) for part in at.split(':'))
            when = datetime.combine(day, time(hours, minutes), tzinfo=NEPAL)
            if when <= now:  # today at a time already gone: tomorrow then
                when += timedelta(days=1)
        else:
            when = datetime.combine(day, ANY_TIME, tzinfo=NEPAL)
    return skip_day_off(when)


def _person(step, lead, user):
    counselor = lead.assigned_counselor if lead.assigned_counselor and lead.assigned_counselor.is_active else None
    caller = user if user and user.is_active else None
    if step.get('assign_to') == 'caller':
        return caller or counselor
    return counselor or caller


def _followup(step, lead, context):
    if context['has_next_followup']:
        return {'result': SKIPPED, 'detail': 'The next follow-up was already set.'}
    if lead.is_converted:
        return {'result': SKIPPED, 'detail': 'The lead is a student now.'}
    when = followup_time(step)
    created = FollowUp.objects.create(
        lead=lead, assigned_to=_person(step, lead, context['user']), scheduled_at=when,
        reminder_at=reminder_for(when), purpose=(step.get('purpose') or '').strip() or context['automation'].name,
        created_by=context['user'],
    )
    from apps.lead.followup_time import describe_due

    return {'result': DONE, 'detail': describe_due(when), 'followup': created.pk}


def _email(step, lead, context):
    from apps.lead import lead_mail

    template = EmailTemplate.objects.filter(pk=step.get('template')).first()
    if template is None:
        return {'result': SKIPPED, 'detail': 'The saved email was deleted.'}
    to = lead_mail.bulk_address(lead)
    if not to:
        return {'result': SKIPPED, 'detail': 'No email address.'}
    log = lead_mail.send_to_lead(
        lead, context['user'], subject=template.subject, body=template.body, template=template, to=to,
    )
    return {'result': DONE, 'detail': f'"{template.name}" to {to}', 'email': log.pk}


def _message(step, lead, context):
    from apps.lead import messaging

    channel = step['type']
    if not messaging.ready(channel):
        return {'result': SKIPPED, 'detail': messaging.NOT_SET_UP[channel]}
    number = messaging.lead_number(lead, channel)
    if not number:
        return {'result': SKIPPED, 'detail': f'{messaging.NO_NUMBER[channel]}.'}
    message = messaging.send_one(
        lead, context['user'], channel=channel, text=step.get('text') or '', source=messaging.Source.AUTOMATION,
    )
    return {'result': DONE, 'detail': f'To {number}', 'message': message.pk}


def _status(step, lead, context):
    status = LeadStatus.objects.filter(pk=step.get('status'), is_active=True).first()
    if status is None:
        return {'result': SKIPPED, 'detail': 'That status was deleted or turned off.'}
    if lead.status_id == status.pk:
        return {'result': SKIPPED, 'detail': f'Already {status.name}.'}
    lead.status = status
    lead._changed_by = context['user']
    lead.save(update_fields=['status', 'lead_score'])
    return {'result': DONE, 'detail': status.name}


HANDLERS = {
    'followup': _followup, 'email': _email, 'sms': _message, 'whatsapp': _message, 'status': _status,
}


def describe(run_record):
    """One line for the history: what each step did."""
    parts = []
    for step in run_record.steps or []:
        label = STEP_LABELS.get(step.get('type'), 'Step')
        result = step.get('result')
        word = {DONE: '', SKIPPED: ' skipped', FAILED: ' failed'}.get(result, '')
        detail = step.get('detail') or ''
        parts.append(f'{label}{word}' + (f': {detail}' if detail else ''))
    return ' · '.join(parts)
