"""Delivery reports from the SMS and WhatsApp providers.

    POST (or GET) /api/message-reports/<sms|whatsapp>/?token=<MESSAGE_WEBHOOK_TOKEN>

The address, with the token, is given to the provider as its delivery report
(webhook) address. Without MESSAGE_WEBHOOK_TOKEN in .env the address answers
404, and a wrong token 403.

Neither provider has told us its report format yet, so:
- every report is kept as it came (MessageEvent, in Django admin), matched or not;
- the usual shapes are read; every id in a report is tried until one is a message's:
  - Evolution API, which Branding Beam's answers look like:
    {"event": "messages.update", "data": {"keyId" or "key": {"id"}, "status": "DELIVERY_ACK"}}
    (data may be a list; status may be a number: 3 delivered, 4 read, 5 played, 0 error);
  - a flat report: {"message_id" | "messageId" | "providerMsgId" | "batch_id" | "id": ..., "status" | "state": ...},
    alone, in a list, or under "data", "reports", "statuses" or "results";
  - GET with the same names in the query string, as many SMS gateways send.
A message is found by the id the provider gave when it was sent
(Message.provider_id) and, when the report has a number, that number.

The report only ever moves forward: no report → delivered → read. "Not
delivered" is taken only before a delivered or read report.
"""
import hmac
import re

from django.conf import settings
from django.http import Http404
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.response import Response

from apps.global_config.permissions import PublicReads
from apps.lead import messaging
from apps.lead.models import Message, MessageEvent

Delivery = Message.Delivery

ID_KEYS = (
    'keyId', 'providerMsgId', 'provider_id', 'batch_id', 'batchId', 'message_id', 'messageId',
    'msg_id', 'msgId', 'id',
)
STATE_KEYS = ('status', 'state', 'delivery_status', 'deliveryStatus', 'dlr_status', 'dlrStatus')
NUMBER_KEYS = ('to', 'number', 'phone', 'mobile', 'msisdn', 'recipient', 'remoteJid')
LIST_KEYS = ('data', 'reports', 'statuses', 'results', 'messages')

DELIVERED = {'delivered', 'delivery_ack', 'delivrd', 'dlvrd'}
READ = {'read', 'played', 'seen', 'read_ack'}
FAILED = {'failed', 'failure', 'undelivered', 'undeliv', 'undelivrd', 'rejected', 'rejectd', 'expired', 'error'}
# WhatsApp (Baileys) message states by number.
NUMBERED = {0: 'error', 1: 'pending', 2: 'server_ack', 3: 'delivery_ack', 4: 'read', 5: 'played'}
RANK = {Delivery.UNKNOWN: 0, Delivery.FAILED: 0, Delivery.DELIVERED: 1, Delivery.READ: 2}


def _looks_like_report(entry):
    return isinstance(entry, dict) and (
        isinstance(entry.get('key'), dict) or any(k in entry for k in ID_KEYS + STATE_KEYS)
    )


def entries(payload):
    """The single reports in a payload."""
    if isinstance(payload, list):
        for item in payload:
            yield from entries(item)
        return
    if not isinstance(payload, dict):
        return
    for name in LIST_KEYS:
        inner = payload.get(name)
        if isinstance(inner, list) or _looks_like_report(inner):
            yield from entries(inner)
            return
    if _looks_like_report(payload):
        yield payload


def _text(value):
    if isinstance(value, bool) or value is None or isinstance(value, (dict, list)):
        return ''
    return str(value).strip()


def read_entry(entry):
    """([ids it may be known by], state in lower case, number digits) of one report."""
    key = entry.get('key') if isinstance(entry.get('key'), dict) else {}
    ids = [_text(key.get('id'))] + [_text(entry.get(k)) for k in ID_KEYS]
    ids = [value[:100] for value in dict.fromkeys(ids) if value]
    raw_state = None
    update = entry.get('update') if isinstance(entry.get('update'), dict) else {}
    for source in (entry, update):
        for name in STATE_KEYS:
            if source.get(name) not in (None, ''):
                raw_state = source[name]
                break
        if raw_state is not None:
            break
    if isinstance(raw_state, int) and not isinstance(raw_state, bool):
        state = NUMBERED.get(raw_state, str(raw_state))
    else:
        state = _text(raw_state).lower()
    number = _text(key.get('remoteJid')) or next((_text(entry[k]) for k in NUMBER_KEYS if _text(entry.get(k))), '')
    return ids, state[:60], re.sub(r'\D', '', number.split('@')[0])


def delivery_for(state):
    if state in READ:
        return Delivery.READ
    if state in DELIVERED:
        return Delivery.DELIVERED
    if state in FAILED:
        return Delivery.FAILED
    return None  # sent, pending, queued...: nothing new


def find_message(channel, ids, number):
    """(message, the id it was found by); (None, first id) when none matches."""
    for provider_id in ids:
        found = Message._base_manager.filter(channel=channel, provider_id=provider_id).order_by('-id')
        if number and found.count() > 1:
            to = messaging.number_for(channel, number if channel == messaging.SMS else f'+{number}')
            found = found.filter(to_phone=to) if to else found
        message = found.first()
        if message is not None:
            return message, provider_id
    return None, (ids[0] if ids else '')


def apply(message, delivery, *, at=None):
    """Move the message's report forward. True when it changed."""
    at = at or timezone.now()
    if delivery == Delivery.FAILED:
        if message.delivery:
            return False
        message.delivery = Delivery.FAILED
        message.save(update_fields=['delivery'])
        return True
    if RANK[delivery] <= RANK[message.delivery]:
        return False
    message.delivery = delivery
    if message.delivered_at is None:
        message.delivered_at = at
    if delivery == Delivery.READ:
        message.read_at = at
    message.save(update_fields=['delivery', 'delivered_at', 'read_at'])
    return True


def take(channel, payload):
    """Keep and apply every report in the payload. Returns how many matched a message."""
    matched = 0
    found_any = False
    for entry in entries(payload):
        found_any = True
        ids, state, number = read_entry(entry)
        message, provider_id = find_message(channel, ids, number)
        MessageEvent.objects.create(
            channel=channel, provider_id=provider_id, state=state, message=message, payload=entry,
        )
        if message is None:
            continue
        matched += 1
        delivery = delivery_for(state)
        if delivery is not None:
            apply(message, delivery)
    if not found_any:
        MessageEvent.objects.create(channel=channel, payload=payload if isinstance(payload, (dict, list)) else None)
    return matched


def _check_token(request):
    expected = settings.MESSAGE_WEBHOOK_TOKEN
    if not expected:
        raise Http404
    given = request.query_params.get('token') or request.headers.get('X-Webhook-Token') or ''
    return hmac.compare_digest(given.encode(), expected.encode())


@api_view(['GET', 'POST'])
@authentication_classes([])
@permission_classes([PublicReads])
def report(request, channel):
    if channel not in messaging.CHANNELS:
        raise Http404
    if not _check_token(request):
        return Response({'detail': 'Wrong token.'}, status=status.HTTP_403_FORBIDDEN)
    if request.method == 'GET':
        payload = {k: v for k, v in request.query_params.items() if k != 'token'}
    else:
        payload = request.data
        if hasattr(payload, 'dict'):  # a form post
            payload = payload.dict()
    # Always 200 once the token is right, so the provider doesn't send it again and again.
    return Response({'ok': True, 'matched': take(channel, payload)})
