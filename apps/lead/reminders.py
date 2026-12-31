"""Daily payment reminders.

Every morning each unpaid due date is checked once. It gets the step it has
reached: an email a few days before, an email from the due day, an overdue
email, and in the end a call follow-up for the counselor. Each step goes out
once per due date (see ReminderLog). Reminders are off until they are turned
on, with their days, in Email templates › Automatic › Payment reminder
(ReminderConfig). The email is apps.lead.emails.payment_reminder, kept in
EmailLog like the other emails; staff can also send one by hand.

The same steps (but the call) can also go by SMS and WhatsApp, each turned on
there, for the steps picked (message_steps; none picked means all three), with
a text of the workspace's own or the built-in one (REMINDER_TEXT). The email
can be turned off to send only messages. Every channel is a step of its own:
an SMS sent doesn't stop the email, and one channel failing is tried again
the next day without resending the others. The messages of one morning go as
one bulk send per channel (apps.lead.messaging), one at a time with a pause
between two, so the number isn't flagged as a spammer; each reminder row
follows its message: sent, failed (tried again), or skipped when stopped.
"""
import logging
from collections import defaultdict
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef, Prefetch
from django.utils import timezone

from apps.global_config.models import EmailLog
from apps.lead.followup_time import skip_day_off
from apps.lead.models import (
    Enrollment, FollowUp, Message, MessageBatch, Payment, Placement, PaymentPlan, ReminderConfig, ReminderLog,
)
from apps.lead.services import due_rows

logger = logging.getLogger(__name__)

NEPAL_TZ = ZoneInfo('Asia/Kathmandu')
Step = ReminderLog.Step
Channel = ReminderLog.Channel
MESSAGE_CHANNELS = (Channel.SMS, Channel.WHATSAPP)

# The steps that can also go by SMS / WhatsApp (the call never does).
MESSAGE_STEPS = (Step.BEFORE_DUE, Step.DUE_TODAY, Step.LATE)
# The variables an SMS / WhatsApp reminder can use.
MESSAGE_VARIABLES = (
    'first_name', 'name', 'course', 'batch', 'balance', 'reminder', 'amount_due', 'due_on', 'fee_link',
)
# Built-in texts, used while the workspace hasn't written its own.
REMINDER_TEXT = {
    Channel.SMS: (
        'Dear {{first_name}}, {{reminder}}: {{amount_due}} for {{course}}, due {{due_on}}. '
        'Already paid? Please ignore this. - Skill Shikshya'
    ),
    Channel.WHATSAPP: (
        'Dear {{first_name}},\n\n{{reminder}}: *{{amount_due}}* for {{course}}, due {{due_on}}.\n\n'
        'See your fees and pay here: {{fee_link}}\n\n'
        'Already paid? Reply with your payment screenshot and we will update your account.\n\n'
        '- Skill Shikshya Accounts'
    ),
}
NO_NUMBER = {Channel.SMS: 'No mobile number.', Channel.WHATSAPP: 'No WhatsApp number.'}



def step_for(days_late, config):
    """The step a due date has reached, or None. days_late < 0 means not due yet."""
    if days_late >= config.call_days:
        return Step.CALL
    if days_late >= config.late_days:
        return Step.LATE
    if days_late >= 0:
        return Step.DUE_TODAY
    if -days_late <= config.days_before:
        return Step.BEFORE_DUE
    return None


def _enrollments():
    """Enrollments that can owe money and have due dates, ready for due_rows()."""
    from apps.course.money import _per_enrollment

    # Subqueries, not joins: joining the plans and the payments together
    # would count each payment once per plan.
    return (
        Enrollment.objects.filter(
            Exists(PaymentPlan.objects.filter(enrollment=OuterRef('pk'))),
            status__in=Enrollment.SEAT_STATUSES,
        )
        .select_related('lead', 'lead__assigned_counselor', 'student', 'course')
        .annotate(paid_total=_per_enrollment(Payment.objects.filter(status=Payment.Status.SUCCESSFUL)))
        .prefetch_related(
            'adjustments',
            Prefetch('payment_plans', queryset=PaymentPlan.objects.prefetch_related('installments')),
            Prefetch('placements', queryset=Placement.objects.order_by('-created_at', '-id')),
            Prefetch(
                'reminders',
                queryset=ReminderLog.objects.exclude(status=ReminderLog.Status.FAILED),
                to_attr='done_reminders',
            ),
        )
    )


def _is_paused(enrollment):
    if enrollment.current_batch_id:
        return False
    placements = list(enrollment.placements.all())
    return bool(placements) and placements[0].kind == Placement.Kind.PAUSE


def message_steps(config):
    """The steps that go by SMS / WhatsApp too: those picked, all three when none is."""
    picked = [step for step in (config.message_steps or []) if step in MESSAGE_STEPS]
    return picked or list(MESSAGE_STEPS)


def text_for(channel, config):
    """The SMS / WhatsApp reminder text as written: the workspace's, else the built-in one."""
    written = config.sms_text if channel == Channel.SMS else config.whatsapp_text
    return written.strip() or REMINDER_TEXT[channel]


def channels_for(step, config):
    """The channels a step goes on: the call is a follow-up; the others an
    email (unless turned off) and SMS / WhatsApp when on, picked and set up."""
    from apps.lead import messaging

    if step == Step.CALL:
        return [Channel.FOLLOW_UP]
    channels = [Channel.EMAIL] if config.email_on else []
    if step in message_steps(config):
        if config.sms_on and messaging.ready(messaging.SMS):
            channels.append(Channel.SMS)
        if config.whatsapp_on and messaging.ready(messaging.WHATSAPP):
            channels.append(Channel.WHATSAPP)
    return channels


def plan_reminders(enrollment, *, today, config):
    """What this enrollment should get today: a list of {due_on, amount, days_late, step,
    channels}, channels being those this step hasn't gone on yet."""
    if _is_paused(enrollment):
        return []
    done = {(r.due_on, r.step, r.channel) for r in enrollment.done_reminders}
    left_by_day = defaultdict(Decimal)
    for row in due_rows(enrollment, today=today, paid=enrollment.paid_total):
        if row['left'] > 0 and row['due_on'] is not None:
            left_by_day[row['due_on']] += row['left']

    due = []
    for day, amount in sorted(left_by_day.items()):
        days_late = (today - day).days
        step = step_for(days_late, config)
        if not step:
            continue
        channels = [channel for channel in channels_for(step, config) if (day, step, channel) not in done]
        if channels:
            due.append({'due_on': day, 'amount': amount, 'days_late': days_late, 'step': step, 'channels': channels})
    return due


def _reserve(enrollment, item, *, channel, sent_to):
    """Write the log row first, so two runs can't send the same step twice."""
    try:
        with transaction.atomic():
            return ReminderLog.objects.create(
                enrollment=enrollment,
                due_on=item['due_on'],
                amount=item['amount'],
                step=item['step'],
                channel=channel,
                sent_to=sent_to,
            )
    except IntegrityError:
        return None


def _finish(logs, status, *, error='', followup=None):
    ReminderLog.objects.filter(pk__in=[log.pk for log in logs]).update(
        status=status, error=error, followup=followup,
    )


def _recipient(enrollment):
    student = enrollment.student
    return (student.email if student and student.email else None) or enrollment.lead.email


def _days(n):
    return f'{n} {"day" if n == 1 else "days"}'


def _line(item):
    """One due date as text, e.g. 'NPR 10,000 due on 15 Dec 2026 (7 days late)'."""
    amount = f'NPR {item["amount"]:,.0f}'
    day = item['due_on'].strftime('%-d %b %Y')
    if item['days_late'] > 0:
        return f'{amount} due on {day} ({_days(item["days_late"])} late)'
    if item['days_late'] == 0:
        return f'{amount} due today, {day}'
    return f'{amount} due on {day}'


def _send_email(enrollment, items):
    from apps.lead.emails import payment_reminder

    to = _recipient(enrollment)
    logs = [
        log for log in (
            _reserve(enrollment, item, channel=ReminderLog.Channel.EMAIL, sent_to=to or '')
            for item in items
        ) if log
    ]
    if not logs:
        return
    if not to:
        _finish(logs, ReminderLog.Status.SKIPPED, error='No email address.')
        return
    email = payment_reminder(enrollment, items)
    if email.status == EmailLog.Status.SENT:
        _finish(logs, ReminderLog.Status.SENT)
    else:
        # A failed step is tried again tomorrow.
        logger.warning('Payment reminder to %s failed: %s', to, email.error)
        _finish(logs, ReminderLog.Status.FAILED, error=(email.error or 'Not sent.')[:1000])


def _make_call(enrollment, items):
    counselor = enrollment.lead.assigned_counselor
    logs = [
        log for log in (
            _reserve(
                enrollment, item, channel=ReminderLog.Channel.FOLLOW_UP,
                sent_to=counselor.name if counselor else '',
            )
            for item in items
        ) if log
    ]
    if not logs:
        return
    # Due now, or on Sunday when the job runs on a Saturday.
    when = skip_day_off(timezone.now())
    followup = FollowUp.objects.create(
        lead=enrollment.lead,
        enrollment=enrollment,
        assigned_to=counselor,
        scheduled_at=when,
        reminder_at=when,  # the follow-up reminder job tells the counselor
        purpose=f'Payment late ({enrollment.course.name}): '
                + '; '.join(_line(item) for item in items),
    )
    _finish(logs, ReminderLog.Status.SENT, followup=followup)


def _number(enrollment, channel):
    """Where the student's SMS / WhatsApp reminder goes: the student's phone,
    else their second phone, else the lead's number."""
    from apps.lead import messaging

    student = enrollment.student
    for raw in ((student.phone, student.secondary_phone) if student else ()):
        number = messaging.number_for(channel, raw)
        if number:
            return number
    return messaging.lead_number(enrollment.lead, channel)


def message_values(enrollment, items):
    from apps.lead.emails import reminder_values
    from apps.lead.fee_page import fee_link

    return {**reminder_values(enrollment, items), 'fee_link': fee_link(enrollment)}


def _send_messages(channel, rows, config):
    """Queue one SMS / WhatsApp per enrollment, all as one bulk send.
    rows: [(enrollment, items)]. Returns the batch, or None when nobody got one."""
    from apps.lead import messaging
    from apps.lead.lead_mail import fill

    text = text_for(channel, config)
    ready = []
    for enrollment, items in rows:
        number = _number(enrollment, channel)
        body = fill(text, message_values(enrollment, items), html=False).strip() if number else ''
        ready.append((enrollment, items, number, body))
    batch = None
    # All or nothing: a reminder row is never left waiting for a message that wasn't made.
    with transaction.atomic():
        for enrollment, items, number, body in ready:
            logs = [log for log in (_reserve(enrollment, item, channel=channel, sent_to=number) for item in items) if log]
            if not logs:
                continue
            if not number:
                _finish(logs, ReminderLog.Status.SKIPPED, error=NO_NUMBER[channel])
                continue
            if batch is None:
                batch = messaging.open_batch(channel=channel, text=text, source=MessageBatch.Source.REMINDER)
            message = Message.objects.create(
                workspace_id=enrollment.course.workspace_id, channel=channel, to_phone=number, text=body,
                lead=enrollment.lead, batch=batch, source=Message.Source.REMINDER,
            )
            ReminderLog._base_manager.filter(pk__in=[log.pk for log in logs]).update(message=message)
        if batch is not None:
            messaging.start_sending(batch)
    return batch


def send_payment_reminders(*, today=None, dry_run=False, config=None):
    """Run today's reminders. Returns what was (or, with dry_run, would be) sent."""
    config = config or ReminderConfig.load()
    today = today or timezone.now().astimezone(NEPAL_TZ).date()
    report = []
    messages = {channel: [] for channel in MESSAGE_CHANNELS}
    for enrollment in _enrollments():
        items = plan_reminders(enrollment, today=today, config=config)
        if not items:
            continue
        report += [{**item, 'enrollment': enrollment.id} for item in items]
        if dry_run:
            continue
        by_channel = defaultdict(list)
        for item in items:
            for channel in item['channels']:
                by_channel[channel].append(item)
        if by_channel[Channel.EMAIL]:
            _send_email(enrollment, by_channel[Channel.EMAIL])
        if by_channel[Channel.FOLLOW_UP]:
            _make_call(enrollment, by_channel[Channel.FOLLOW_UP])
        for channel in MESSAGE_CHANNELS:
            if by_channel[channel]:
                messages[channel].append((enrollment, by_channel[channel]))
    for channel, rows in messages.items():
        if rows:
            _send_messages(channel, rows, config)
    return report


def items_now(enrollment, *, today=None):
    """What a reminder sent by hand lists: every unpaid amount due by today, else the next one.

    An amount with no due date (no payment plan) is due now.
    """
    today = today or timezone.now().astimezone(NEPAL_TZ).date()
    left_by_day = defaultdict(Decimal)
    for row in due_rows(enrollment, today=today):
        if row['left'] > 0:
            left_by_day[row['due_on']] += row['left']
    items = [
        {'due_on': day, 'amount': amount, 'days_late': (today - day).days if day else 0}
        for day, amount in left_by_day.items()
    ]
    due = [item for item in items if item['days_late'] >= 0]
    if due:
        return sorted(due, key=lambda item: (item['due_on'] is not None, item['due_on']))
    upcoming = sorted(items, key=lambda item: item['due_on'])
    return upcoming[:1]


def send_now(enrollment, *, user):
    """Send the student a reminder now, by hand. Returns the EmailLog row, or None when nothing is due."""
    from apps.lead.emails import payment_reminder

    items = items_now(enrollment)
    if not items:
        return None
    return payment_reminder(enrollment, items, user=user)
