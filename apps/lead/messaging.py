"""SMS (Easy Service) and WhatsApp (Branding Beam) to leads.

The text is plain, with the same {{variables}} as emails (apps.lead.lead_mail),
filled for each lead. Every message is a Message row: queued, then sent by a
Celery task (apps.lead.tasks), so the request never waits on the provider.

One message (a lead's sheet) goes at once. A bulk send (many leads, students or
enrollments) is a MessageBatch: its messages go one at a time, with a random
pause between two of them, gap_min to gap_max seconds (20 to 60 unless the
sender picks others), so the sending number isn't flagged as a spammer. The
task sends one message, then schedules itself again after the pause; a pause
is at most GAP_LIMIT seconds, never a long countdown. If the worker restarts
mid-send, resume_stalled (every 5 minutes) carries on.

The provider settings are saved by an admin on Settings › SMS and WhatsApp
(apps.global_config.models.MessagingSettings); each value left blank there comes
from .env (see skillshikshyacrm/settings.py). They are read on every send, so a
change applies at once, with no restart. A channel without its endpoint or key
is "not set up": the screens hide it and nothing is sent on it.

Each message keeps where it came from (source): sent by hand, a bulk send, an
automation (apps.lead.automations) or a payment reminder (apps.lead.reminders).
It also keeps the provider's id for it, so a delivery report the provider sends
later can find it (apps.lead.message_reports), and for SMS how many SMS it took
and their cost.
"""
import logging
import random
import re
from datetime import timedelta

import requests
from django.conf import settings
from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone

from apps.global_config.integrations import sms_config, whatsapp_config
from apps.lead.lead_mail import BULK_LIMIT, BY_KEY, blank_for_typed, fill, used_keys, values_for, values_for_nobody
from apps.lead.models import Message, MessageBatch, ReminderLog

logger = logging.getLogger(__name__)

SMS = Message.Channel.SMS
WHATSAPP = Message.Channel.WHATSAPP
CHANNELS = [SMS, WHATSAPP]
CHANNEL_NAME = {SMS: 'SMS', WHATSAPP: 'WhatsApp', '': 'SMS and WhatsApp'}
Source = Message.Source

# The right each channel needs, on top of seeing the lead.
PERMS = {SMS: 'lead.send_sms', WHATSAPP: 'lead.send_whatsapp'}
# Longest text the sender may write (before variables are filled).
MAX_LENGTH = {SMS: 1000, WHATSAPP: 4000}
NOT_SET_UP = {SMS: "SMS isn't set up on the server.", WHATSAPP: "WhatsApp isn't set up on the server."}

# Seconds between two messages of a bulk send, unless the sender picks others.
# Never under GAP_FLOOR, on either channel, so the number isn't banned as a spammer.
GAP_DEFAULT = (20, 60)
GAP_FLOOR = 10
GAP_LIMIT = 600

# Seconds to connect, and to wait for the provider's answer.
TIMEOUT = (5, 30)
# A batch whose next message is this late has lost its task (worker restart).
STALLED = timedelta(minutes=5)


class SendError(Exception):
    """The provider refused the message, or couldn't be reached."""

    def __init__(self, message, response=None):
        super().__init__(message)
        self.response = response


def ready(channel):
    """True when the server has what it needs to send on this channel."""
    return (sms_config() if channel == SMS else whatsapp_config()).ready


# Numbers ------------------------------------------------------------------------


def _nepal_mobile(raw):
    """The 10-digit Nepal mobile number in `raw` ("+977 980-0000001",
    "9779800000001", "9800000001"), or ''."""
    digits = re.sub(r'\D', '', raw or '')
    if len(digits) == 13 and digits.startswith('977'):
        digits = digits[3:]
    return digits if len(digits) == 10 and digits.startswith('9') else ''


def sms_number(raw):
    """What Easy Service takes: the 10-digit Nepal mobile number, or ''."""
    return _nepal_mobile(raw)


def whatsapp_number(raw):
    """What Branding Beam takes: +977 and the 10 digits for a Nepal mobile; a
    number typed with + and its country code as it is; else ''."""
    local = _nepal_mobile(raw)
    if local:
        return f'+977{local}'
    text = (raw or '').strip()
    digits = re.sub(r'\D', '', text)
    if text.startswith('+') and 8 <= len(digits) <= 15:
        return f'+{digits}'
    return ''


def number_for(channel, raw):
    return sms_number(raw) if channel == SMS else whatsapp_number(raw)


def lead_number(lead, channel):
    """The lead's number to message: its phone, else its second phone, else the
    first contact person's (B2B) that works on this channel. '' when none does."""
    candidates = [lead.phone, lead.secondary_phone] + [c.phone for c in lead.contacts.all()]
    for raw in candidates:
        number = number_for(channel, raw)
        if number:
            return number
    return ''


NO_NUMBER = {SMS: 'No Nepal mobile number', WHATSAPP: 'No WhatsApp number'}


# Text ---------------------------------------------------------------------------


# "{first_name}": one brace each side, which is sent as it is. Two are needed.
ONE_BRACE = re.compile(r'(?<!\{)\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}(?!\})')


def max_length(channel):
    """The longest text for a channel; '' (both) takes the shorter."""
    return MAX_LENGTH[channel] if channel else min(MAX_LENGTH.values())


def text_problem(text, channel, *, allowed=None, required=True):
    """What is wrong with a message text, or None. `channel` '' means it is for
    both. `allowed` are the variable keys it may use (default: a lead's)."""
    text = text or ''
    if required and not text.strip():
        return 'Write the message.'
    if len(text) > max_length(channel):
        return f'At most {max_length(channel)} characters for {CHANNEL_NAME[channel]}.'
    keys = BY_KEY if allowed is None else allowed
    unknown = [key for key in used_keys(text) if key not in keys]
    if unknown:
        return 'Unknown variable: ' + ', '.join('{{' + key + '}}' for key in unknown) + '.'
    single = list(dict.fromkeys(ONE_BRACE.findall(text)))
    if single:
        return 'Write variables with two braces each side: ' + ', '.join('{{' + key + '}}' for key in single) + '.'
    return None


def message_text(text, lead, me):
    """The text for this lead: its variables filled in."""
    return fill(text, values_for(lead, me, used_keys(text)), html=False).strip()


def sms_parts(text):
    """How many SMS a text takes: 160 characters for one (153 each when split),
    or 70 (67 each) when it has characters outside plain English, like Nepali."""
    text = text or ''
    plain = all(ord(ch) < 128 for ch in text)
    single, each = (160, 153) if plain else (70, 67)
    if len(text) <= single:
        return 1
    return -(-len(text) // each)


# Providers ----------------------------------------------------------------------


def _said(data):
    """The provider's own words about a refusal."""
    if isinstance(data, dict):
        for key in ('message', 'error', 'detail', 'msg', 'errors'):
            if data.get(key):
                return str(data[key])[:500]
    return str(data)[:500]


def _refused(data):
    """A 200 answer that still says no."""
    if not isinstance(data, dict):
        return False
    if data.get('success') is False or data.get('status') is False:
        return True
    return str(data.get('status', '')).lower() in {'error', 'failed', 'fail', 'failure'}


def _post(url, key, payload):
    """POST the JSON to the provider and return its answer; SendError when it says no."""
    try:
        reply = requests.post(
            url, json=payload, timeout=TIMEOUT,
            headers={'X-API-KEY': key, 'Accept': 'application/json'},
        )
    except requests.Timeout as exc:
        # It may have gone out: say so, so nobody resends blindly.
        raise SendError("The provider didn't answer in time. It may still have been sent.") from exc
    except requests.RequestException as exc:
        raise SendError(f"Couldn't reach the provider: {exc.__class__.__name__}.") from exc
    try:
        data = reply.json()
    except ValueError:
        data = {'text': reply.text[:1000]}
    if not reply.ok:
        raise SendError(f'Refused ({reply.status_code}): {_said(data)}', data)
    if _refused(data):
        raise SendError(f'Refused: {_said(data)}', data)
    return data


def send_sms(to, text, cfg=None):
    """One SMS through Easy Service. `to` is a 10-digit Nepal mobile number.
    `cfg`: an SmsConfig to use instead of the one in use (the Settings page's test)."""
    cfg = cfg or sms_config()
    return _post(cfg.endpoint, cfg.api_key, {
        'to': [to],
        'text': text,
        'sender_id': {'NT': cfg.nt_sender_id, 'Ncell': cfg.ncell_sender_id},
        'message_type': 'plain',
    })


def send_whatsapp(to, text, cfg=None):
    """One WhatsApp message through Branding Beam. `to` is +977… (or another country's +number).
    `cfg`: a WhatsAppConfig to use instead of the one in use (the Settings page's test)."""
    cfg = cfg or whatsapp_config()
    return _post(cfg.endpoint, cfg.api_key, {
        'to': to,
        'text': text,
        'delay': cfg.delay_ms,
    })


SENDERS = {SMS: send_sms, WHATSAPP: send_whatsapp}


def reply_details(channel, data, to):
    """From the provider's answer to a sent message: {provider_id, parts, cost}.

    Easy Service answers {"batch_id", "pages", "cost", "failed_numbers"}: a
    number in failed_numbers was not sent (SendError). Branding Beam answers
    {"providerMsgId", "raw": {"key": {"id"}, "status": "PENDING"}}.
    """
    data = data if isinstance(data, dict) else {}
    if channel == SMS:
        failed = data.get('failed_numbers') or []
        if isinstance(failed, list) and any(sms_number(str(n)) == to for n in failed):
            raise SendError("The provider couldn't send to this number.", data)
        pages, cost = data.get('pages'), data.get('cost')
        return {
            'provider_id': str(data.get('batch_id') or '')[:100],
            'parts': pages if isinstance(pages, int) and not isinstance(pages, bool) and pages >= 0 else None,
            'cost': cost if isinstance(cost, (int, float)) and not isinstance(cost, bool) else None,
        }
    raw = data.get('raw') if isinstance(data.get('raw'), dict) else {}
    key = raw.get('key') if isinstance(raw.get('key'), dict) else {}
    return {'provider_id': str(data.get('providerMsgId') or key.get('id') or '')[:100], 'parts': None, 'cost': None}


def _jsonable(data):
    return data if isinstance(data, (dict, list)) else ({'text': str(data)[:1000]} if data is not None else None)


def deliver(message_id):
    """Send one queued message now, and keep the outcome on it. A message that
    isn't queued any more (sent, cancelled, taken by another worker) is left
    alone. Not retried: a provider that timed out may have sent it."""
    claimed = Message._base_manager.filter(pk=message_id, status=Message.Status.QUEUED).update(
        status=Message.Status.SENDING,
    )
    if not claimed:
        return None
    message = Message._base_manager.get(pk=message_id)
    if not ready(message.channel):
        message.status = Message.Status.FAILED
        message.error = NOT_SET_UP[message.channel]
        message.save(update_fields=['status', 'error'])
        return message
    try:
        data = SENDERS[message.channel](message.to_phone, message.text)
        details = reply_details(message.channel, data, message.to_phone)
    except SendError as exc:
        message.status = Message.Status.FAILED
        message.error = str(exc)
        message.response = _jsonable(exc.response)
        logger.warning('%s %s to %s not sent: %s', message.channel, message.pk, message.to_phone, exc)
    except Exception as exc:  # noqa: BLE001 - kept on the row instead of a stuck "sending"
        message.status = Message.Status.FAILED
        message.error = f'Not sent: {exc.__class__.__name__}.'
        logger.exception('%s %s to %s failed', message.channel, message.pk, message.to_phone)
    else:
        message.status = Message.Status.SENT
        message.sent_at = timezone.now()
        message.response = _jsonable(data)
        message.provider_id, message.parts, message.cost = details['provider_id'], details['parts'], details['cost']
    message.save(update_fields=['status', 'error', 'response', 'sent_at', 'provider_id', 'parts', 'cost'])
    note_reminders(message)
    return message


def note_reminders(message):
    """A payment reminder sent as this message says how it went: sent, or
    failed (tried again on the next run), or skipped when it was cancelled."""
    status = {
        Message.Status.SENT: ReminderLog.Status.SENT,
        Message.Status.FAILED: ReminderLog.Status.FAILED,
        Message.Status.CANCELLED: ReminderLog.Status.SKIPPED,
    }.get(message.status)
    if status is None or message.source != Source.REMINDER:
        return
    ReminderLog._base_manager.filter(message_id=message.pk).update(status=status, error=message.error[:1000])


# One message --------------------------------------------------------------------


@transaction.atomic
def send_one(lead, me, *, channel, text, to='', source=Source.MANUAL):
    """Queue one message to the lead, sent at once. `to` is a number typed in
    (already checked with number_for), else the lead's own number."""
    message = Message.objects.create(
        workspace_id=lead.workspace_id, channel=channel, to_phone=to or lead_number(lead, channel),
        text=message_text(text, lead, me), lead=lead, created_by=me, source=source,
    )
    from apps.lead.tasks import send_message_task

    message_id = message.pk
    transaction.on_commit(lambda: send_message_task.delay(message_id))
    return message


# Bulk ---------------------------------------------------------------------------


# Numbers typed in besides the people picked, at most this many.
EXTRA_LIMIT = 50
_SPLIT_NUMBERS = re.compile(r'[,;\n]+')


def read_numbers(channel, raw):
    """Numbers typed in, comma separated (or a list): (the good ones as sent,
    each once; the ones that aren't a number for this channel, as typed)."""
    parts = raw if isinstance(raw, (list, tuple)) else _SPLIT_NUMBERS.split(raw or '')
    good, bad = [], []
    for part in parts:
        part = str(part).strip()
        if not part:
            continue
        number = number_for(channel, part)
        if not number:
            bad.append(part)
        elif number not in good:
            good.append(number)
    return good, bad


def _typed_numbers(people, extra_numbers):
    """The typed-in numbers that aren't already a picked person's."""
    taken = {number for _lead, number in people}
    return [number for number in extra_numbers if number not in taken]


def check_bulk(leads, me, *, channel, text, extra_numbers=()):
    """What a bulk send would do: how many get it, who has no number, how many
    leads lack each variable used, and (SMS) the most SMS one message takes.
    Typed-in numbers count too; the lead's variables are blank in theirs."""
    keys = [k for k in used_keys(text) if k in BY_KEY]
    no_phone, missing, people = [], {}, []
    sending = parts = 0
    for lead in leads:
        number = lead_number(lead, channel)
        if not number:
            no_phone.append({'id': lead.id, 'name': lead.display_name})
            continue
        people.append((lead, number))
        sending += 1
        values = values_for(lead, me, keys)
        for key in keys:
            if not values.get(key):
                missing[key] = missing.get(key, 0) + 1
        if channel == SMS and text:
            parts = max(parts, sms_parts(fill(text, values, html=False).strip()))
    typed = _typed_numbers(people, extra_numbers)
    if typed and channel == SMS and text:
        parts = max(parts, sms_parts(fill(text, values_for_nobody(me, keys), html=False).strip()))
    return {
        'channel': channel,
        'ready': ready(channel),
        'sending': sending + len(typed),
        'no_phone': no_phone,
        'missing': [{'key': k, 'label': BY_KEY[k].label, 'leads': n} for k, n in missing.items()],
        'sms_parts': parts if channel == SMS else None,
        'extra_numbers': {
            'sending': typed,
            'already_picked': len(extra_numbers) - len(typed),
            'blank': blank_for_typed(text) if typed else [],
        },
    }


def estimate_seconds(count, gap_min, gap_max):
    """About how long `count` messages take: one pause (on average) between two."""
    return max(count - 1, 0) * (gap_min + gap_max) // 2


def start_batch(leads, me, *, channel, text, gap_min, gap_max, extra_numbers=(), also_skipped=()):
    """Queue one message per lead with a number, and one per typed-in number
    (extra_numbers, from read_numbers) that isn't a picked lead's, as one batch,
    and start sending. `also_skipped` ([{id, name, reason}]) is kept with the
    batch's own skipped. Returns (batch or None when nobody gets one, skipped)."""
    skipped, people = [], []
    for lead in leads:
        number = lead_number(lead, channel)
        if number:
            people.append((lead, number))
        else:
            skipped.append({'id': lead.id, 'name': lead.display_name, 'reason': NO_NUMBER[channel]})
    skipped += list(also_skipped)
    typed = _typed_numbers(people, extra_numbers)
    if not (people or typed):
        return None, skipped
    nobody = values_for_nobody(me, used_keys(text))
    with transaction.atomic():
        batch = open_batch(
            channel=channel, text=text, gap_min=gap_min, gap_max=gap_max, created_by=me, skipped=skipped,
        )
        Message.objects.bulk_create([
            Message(
                workspace_id=batch.workspace_id, channel=channel, to_phone=number,
                text=message_text(text, lead, me), lead=lead, batch=batch, created_by=me, source=Source.BULK,
            )
            for lead, number in people
        ] + [
            # A number typed in: no lead, so the lead's variables are blank.
            Message(
                workspace_id=batch.workspace_id, channel=channel, to_phone=number,
                text=fill(text, nobody, html=False).strip(), batch=batch, created_by=me, source=Source.BULK,
            )
            for number in typed
        ])
        start_sending(batch)
    return batch, skipped


def open_batch(*, channel, text, gap_min=GAP_DEFAULT[0], gap_max=GAP_DEFAULT[1], created_by=None,
               source=MessageBatch.Source.BULK, skipped=()):
    """A new bulk send, its messages still to be added; start_sending() then sends them."""
    return MessageBatch.objects.create(
        channel=channel, text=text, gap_min=gap_min, gap_max=gap_max,
        next_send_at=timezone.now(), created_by=created_by, source=source, skipped=list(skipped),
    )


def start_sending(batch):
    """Send the batch's first message once the transaction is saved; the task does the rest."""
    from apps.lead.tasks import send_message_batch_task

    batch_id = batch.pk
    transaction.on_commit(lambda: send_message_batch_task.delay(batch_id))


def _left(batch_id):
    return Message._base_manager.filter(batch_id=batch_id, status=Message.Status.QUEUED)


def run_batch(batch_id):
    """Send the batch's next message. Returns the seconds to wait before the
    next one, or None when the batch is finished or cancelled."""
    batch = MessageBatch._base_manager.filter(pk=batch_id).first()
    if batch is None or batch.status != MessageBatch.Status.RUNNING:
        return None
    next_id = _left(batch_id).order_by('id').values_list('pk', flat=True).first()
    if next_id is not None:
        deliver(next_id)
    running = MessageBatch._base_manager.filter(pk=batch_id, status=MessageBatch.Status.RUNNING)
    if not _left(batch_id).exists():
        running.update(status=MessageBatch.Status.DONE, finished_at=timezone.now(), next_send_at=None)
        return None
    gap = random.randint(batch.gap_min, batch.gap_max)
    if not running.update(next_send_at=timezone.now() + timedelta(seconds=gap)):
        return None  # cancelled meanwhile
    return gap


@transaction.atomic
def cancel_batch(batch, user):
    """Stop a running batch: the messages not sent yet are cancelled. Returns how many."""
    batch = MessageBatch._base_manager.select_for_update().get(pk=batch.pk)
    if batch.status != MessageBatch.Status.RUNNING:
        return 0
    left = _left(batch.pk)
    reminder_ids = list(left.filter(source=Source.REMINDER).values_list('pk', flat=True))
    error = f'Cancelled by {user.name}' if user else 'Cancelled'
    count = left.update(status=Message.Status.CANCELLED, error=error)
    ReminderLog._base_manager.filter(message_id__in=reminder_ids).update(
        status=ReminderLog.Status.SKIPPED, error=error,
    )
    batch.status = MessageBatch.Status.CANCELLED
    batch.finished_at = timezone.now()
    batch.next_send_at = None
    batch.save(update_fields=['status', 'finished_at', 'next_send_at'])
    return count


def resume_stalled():
    """Carry on the batches whose next message is overdue: their task was lost
    (the worker restarted). A message left "sending" by the restart is marked
    not sent, as nobody knows whether it went. Returns the batch ids resumed."""
    from apps.lead.tasks import send_message_batch_task

    late = timezone.now() - STALLED
    resumed = []
    for batch in MessageBatch._base_manager.filter(status=MessageBatch.Status.RUNNING, next_send_at__lt=late):
        # Only one resumer wins a batch.
        if not MessageBatch._base_manager.filter(
            pk=batch.pk, status=MessageBatch.Status.RUNNING, next_send_at=batch.next_send_at,
        ).update(next_send_at=timezone.now()):
            continue
        lost = Message._base_manager.filter(batch=batch, status=Message.Status.SENDING)
        lost_ids = list(lost.values_list('pk', flat=True))
        error = 'The server restarted while sending this. It may or may not have gone out.'
        lost.update(status=Message.Status.FAILED, error=error)
        # Not tried again: it may have gone out.
        ReminderLog._base_manager.filter(message_id__in=lost_ids).update(
            status=ReminderLog.Status.SKIPPED, error=error,
        )
        send_message_batch_task.delay(batch.pk)
        resumed.append(batch.pk)
    return resumed


def with_counts(queryset):
    """Batches with how many of their messages are in each state."""
    statuses = Message.Status
    return queryset.annotate(
        total=Count('messages'),
        queued=Count('messages', filter=Q(messages__status=statuses.QUEUED)),
        sending=Count('messages', filter=Q(messages__status=statuses.SENDING)),
        sent=Count('messages', filter=Q(messages__status=statuses.SENT)),
        failed=Count('messages', filter=Q(messages__status=statuses.FAILED)),
        cancelled=Count('messages', filter=Q(messages__status=statuses.CANCELLED)),
        delivered=Count('messages', filter=Q(messages__delivery__in=[
            Message.Delivery.DELIVERED, Message.Delivery.READ,
        ])),
        read=Count('messages', filter=Q(messages__delivery=Message.Delivery.READ)),
    )


def channels_info(user):
    """What the screens need to offer SMS and WhatsApp: set up, allowed, limits."""
    from apps.global_config.permissions import can

    return {
        SMS: {
            'ready': ready(SMS), 'can_send': can(user, PERMS[SMS]), 'max_length': MAX_LENGTH[SMS],
        },
        WHATSAPP: {
            'ready': ready(WHATSAPP), 'can_send': can(user, PERMS[WHATSAPP]), 'max_length': MAX_LENGTH[WHATSAPP],
        },
        'bulk_limit': BULK_LIMIT,
        # True when providers can send delivery reports here (apps.lead.message_reports).
        'delivery_reports': bool(settings.MESSAGE_WEBHOOK_TOKEN),
        'gap': {
            'default_min': GAP_DEFAULT[0], 'default_max': GAP_DEFAULT[1], 'floor': GAP_FLOOR, 'limit': GAP_LIMIT,
        },
    }
