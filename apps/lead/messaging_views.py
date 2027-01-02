"""SMS and WhatsApp APIs. See apps/lead/messaging.py and docs/frontend-sms-whatsapp.md.

    GET  /api/messages/channels/            set up? allowed? limits and default pause
    POST /api/leads/{id}/send-message/      {channel, text, to?}: one message, sent at once
    POST /api/leads/bulk-message/           {channel, text, leads|students|enrollments, gap_min?, gap_max?, dry_run?}
    GET  /api/messages/                     sent messages (?lead=, ?batch=, ?channel=, ?status=, ?source=, ?delivery=)
    GET  /api/message-batches/              bulk sends with their progress (?mine=true, ?status=, ?channel=)
    GET  /api/message-batches/{id}/         one bulk send's progress
    POST /api/message-batches/{id}/cancel/  stop it: messages not sent yet are cancelled
    GET/POST/PATCH/DELETE /api/message-templates/   saved texts (?channel=sms|whatsapp, ?search=)

A send may name the saved text it started from (`template`): it is counted as used.

The two lead addresses are actions of LeadViewSet (apps/lead/views.py), so they
see the same leads; they call send_to_lead and bulk_send here.
"""
import django_filters
from django.db.models import F
from django.utils import timezone
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.filters import SearchFilter
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.global_config.pagination import CustomPagination
from apps.global_config.permissions import OPEN, IsStaffOrHasPermission, ReadRights, can
from apps.lead import messaging
from apps.lead.lead_mail import BULK_LIMIT, people_to_leads
from apps.lead.models import Message, MessageBatch, MessageTemplate

CHANNEL_NAME = messaging.CHANNEL_NAME


def _check_right(user, channel):
    if not can(user, messaging.PERMS[channel]):
        raise PermissionDenied(f"You don't have the right to send {CHANNEL_NAME[channel]}.")


def _check_ready(channel):
    if not messaging.ready(channel):
        raise ValidationError({'channel': [messaging.NOT_SET_UP[channel]]})


# Input --------------------------------------------------------------------------


class MessageTextSerializer(serializers.Serializer):
    channel = serializers.ChoiceField(choices=messaging.CHANNELS)
    text = serializers.CharField(allow_blank=True, trim_whitespace=False, required=False, default='')
    # The saved text it started from, if any: counted as used.
    template = serializers.PrimaryKeyRelatedField(
        queryset=MessageTemplate.objects.all(), required=False, allow_null=True,
    )

    def check_text(self, attrs, *, required):
        problem = messaging.text_problem(attrs.get('text') or '', attrs['channel'], required=required)
        if problem:
            raise ValidationError({'text': [problem]})
        return attrs


def count_use(template):
    if template is not None:
        MessageTemplate._base_manager.filter(pk=template.pk).update(
            use_count=F('use_count') + 1, last_used_at=timezone.now(),
        )


class SendMessageSerializer(MessageTextSerializer):
    # A number typed in instead of the lead's own.
    to = serializers.CharField(max_length=30, required=False, allow_blank=True, default='')

    def validate(self, attrs):
        return self.check_text(attrs, required=True)


class BulkMessageSerializer(MessageTextSerializer):
    """Who gets it: lead ids, and/or student or enrollment ids (each means its
    lead), at most 200 people in all; and the pause between two messages."""

    leads = serializers.ListField(child=serializers.IntegerField(), required=False, default=list)
    students = serializers.ListField(child=serializers.IntegerField(), required=False, default=list)
    enrollments = serializers.ListField(child=serializers.IntegerField(), required=False, default=list)
    # Numbers typed in besides them ("9800000001, 9800000002", or a list).
    extra_numbers = serializers.JSONField(required=False, default='')
    gap_min = serializers.IntegerField(min_value=messaging.GAP_FLOOR, max_value=messaging.GAP_LIMIT, required=False)
    gap_max = serializers.IntegerField(min_value=messaging.GAP_FLOOR, max_value=messaging.GAP_LIMIT, required=False)
    dry_run = serializers.BooleanField(required=False, default=False)

    def validate(self, attrs):
        from apps.lead.serializers import typed_in

        typed_in(
            attrs, 'extra_numbers', lambda raw: messaging.read_numbers(attrs['channel'], raw), messaging.EXTRA_LIMIT,
            what='phone numbers', one='phone number', dry_run=attrs.get('dry_run'),
        )
        if not (attrs['leads'] or attrs['students'] or attrs['enrollments'] or attrs['extra_numbers']):
            raise ValidationError({'leads': ['Pick at least one person, or type a number.']})
        attrs['leads'], attrs['no_lead'] = people_to_leads(
            list(dict.fromkeys(attrs['leads'])), attrs['students'], attrs['enrollments'],
        )
        if len(attrs['leads']) > BULK_LIMIT:
            raise ValidationError({'leads': [f'Pick at most {BULK_LIMIT} people at a time.']})
        gap_min = attrs.get('gap_min', messaging.GAP_DEFAULT[0])
        gap_max = attrs.get('gap_max', max(messaging.GAP_DEFAULT[1], gap_min))
        if gap_max < gap_min:
            raise ValidationError({'gap_max': ['Must be at least the shortest pause.']})
        attrs['gap_min'], attrs['gap_max'] = gap_min, gap_max
        # A check runs while the message is still being written.
        return self.check_text(attrs, required=not attrs['dry_run'])


# Output -------------------------------------------------------------------------


class MessageSerializer(serializers.ModelSerializer):
    channel_display = serializers.CharField(source='get_channel_display', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    source_display = serializers.CharField(source='get_source_display', read_only=True)
    delivery_display = serializers.CharField(source='get_delivery_display', read_only=True)
    lead_name = serializers.CharField(source='lead.display_name', read_only=True, default=None)
    created_by_name = serializers.CharField(source='created_by.name', read_only=True, default=None)

    class Meta:
        model = Message
        fields = [
            'id', 'channel', 'channel_display', 'status', 'status_display', 'source', 'source_display',
            'to_phone', 'text', 'error', 'response', 'provider_id', 'parts', 'cost',
            'delivery', 'delivery_display', 'delivered_at', 'read_at',
            'lead', 'lead_name', 'batch', 'created_by', 'created_by_name', 'created_at', 'sent_at',
        ]
        read_only_fields = fields


class MessageBatchSerializer(serializers.ModelSerializer):
    channel_display = serializers.CharField(source='get_channel_display', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    source_display = serializers.CharField(source='get_source_display', read_only=True)
    created_by_name = serializers.CharField(source='created_by.name', read_only=True, default=None)
    counts = serializers.SerializerMethodField()
    seconds_left = serializers.SerializerMethodField()
    can_cancel = serializers.SerializerMethodField()

    class Meta:
        model = MessageBatch
        fields = [
            'id', 'channel', 'channel_display', 'status', 'status_display', 'source', 'source_display',
            'text', 'gap_min', 'gap_max', 'next_send_at', 'counts', 'seconds_left', 'can_cancel', 'skipped',
            'created_by', 'created_by_name', 'created_at', 'finished_at',
        ]
        read_only_fields = fields

    def get_counts(self, batch):
        keys = ('total', 'queued', 'sending', 'sent', 'failed', 'cancelled', 'delivered', 'read')
        return {key: getattr(batch, key, 0) for key in keys}

    def get_seconds_left(self, batch):
        """About how long until the last message goes; 0 when done."""
        if batch.status != MessageBatch.Status.RUNNING:
            return 0
        return messaging.estimate_seconds(getattr(batch, 'queued', 0) + 1, batch.gap_min, batch.gap_max)

    def get_can_cancel(self, batch):
        user = self.context['request'].user if 'request' in self.context else None
        return batch.status == MessageBatch.Status.RUNNING and _may_cancel(user, batch)


def _may_cancel(user, batch):
    """Who started the send, staff, or a role with "Stop anyone's send"."""
    return bool(user and (batch.created_by_id == user.pk or can(user, 'lead.change_messagebatch')))


def _batch_payload(batch, request):
    batch = messaging.with_counts(MessageBatch._base_manager.select_related('created_by')).get(pk=batch.pk)
    return MessageBatchSerializer(batch, context={'request': request}).data


# The two lead actions -----------------------------------------------------------


def send_to_lead(request, lead):
    body = SendMessageSerializer(data=request.data)
    body.is_valid(raise_exception=True)
    data = body.validated_data
    channel = data['channel']
    _check_right(request.user, channel)
    _check_ready(channel)
    to = ''
    if data['to'].strip():
        to = messaging.number_for(channel, data['to'])
        if not to:
            raise ValidationError({'to': [
                'Enter a Nepal mobile number (98…).' if channel == messaging.SMS
                else 'Enter a Nepal mobile number (98…), or another country\'s with + in front.',
            ]})
    elif not messaging.lead_number(lead, channel):
        raise ValidationError({'to': [f'{messaging.NO_NUMBER[channel]} on this lead. Type one.']})
    message = messaging.send_one(lead, request.user, channel=channel, text=data['text'], to=to)
    count_use(data.get('template'))
    return Response(MessageSerializer(message).data, status=status.HTTP_201_CREATED)


def bulk_send(request, leads_queryset):
    body = BulkMessageSerializer(data=request.data)
    body.is_valid(raise_exception=True)
    data = body.validated_data
    channel = data['channel']
    _check_right(request.user, channel)
    order = {pk: i for i, pk in enumerate(data['leads'])}
    leads = sorted(
        leads_queryset.filter(pk__in=data['leads'])
        .select_related('branch', 'assigned_counselor', 'primary_course').prefetch_related('contacts'),
        key=lambda lead: order[lead.pk],
    )
    gap = {'min': data['gap_min'], 'max': data['gap_max']}
    if data['dry_run']:
        check = messaging.check_bulk(
            leads, request.user, channel=channel, text=data['text'], extra_numbers=data['extra_numbers'],
        )
        check['extra_numbers']['invalid'] = data['extra_numbers_invalid']
        return Response({
            **check, 'no_lead': data['no_lead'], 'gap': gap,
            'estimated_seconds': messaging.estimate_seconds(check['sending'], data['gap_min'], data['gap_max']),
        })
    _check_ready(channel)
    batch, skipped = messaging.start_batch(
        leads, request.user, channel=channel, text=data['text'],
        gap_min=data['gap_min'], gap_max=data['gap_max'], extra_numbers=data['extra_numbers'],
        also_skipped=[{'id': row['id'], 'name': row['name'], 'reason': 'No lead', 'student': True}
                      for row in data['no_lead']],
    )
    if batch is None:
        return Response({
            'detail': f'Nobody picked has a number for {CHANNEL_NAME[channel]}.', 'skipped': skipped,
        }, status=status.HTTP_400_BAD_REQUEST)
    count_use(data.get('template'))
    payload = _batch_payload(batch, request)
    return Response({
        'batch': payload, 'queued': payload['counts']['total'], 'skipped': skipped,
        'estimated_seconds': messaging.estimate_seconds(payload['counts']['total'], batch.gap_min, batch.gap_max),
    }, status=status.HTTP_201_CREATED)


# Lists --------------------------------------------------------------------------


class MessageFilter(django_filters.FilterSet):
    class Meta:
        model = Message
        fields = ['lead', 'batch', 'channel', 'status', 'source', 'delivery', 'created_by']


class MessageViewSet(ReadRights, viewsets.ReadOnlyModelViewSet):
    read_perm = 'lead.view_lead'
    read_perms = {'channels': OPEN}
    permission_classes = [IsAuthenticated]
    queryset = Message.objects.select_related('lead', 'created_by')
    serializer_class = MessageSerializer
    pagination_class = CustomPagination
    filter_backends = [DjangoFilterBackend]
    filterset_class = MessageFilter

    @action(detail=False, methods=['get'])
    def channels(self, request):
        return Response(messaging.channels_info(request.user))


class MessageBatchFilter(django_filters.FilterSet):
    mine = django_filters.BooleanFilter(method='filter_mine')

    class Meta:
        model = MessageBatch
        fields = ['channel', 'status', 'source', 'created_by']

    def filter_mine(self, queryset, name, value):
        return queryset.filter(created_by=self.request.user) if value else queryset


class MessageBatchViewSet(ReadRights, viewsets.ReadOnlyModelViewSet):
    read_perm = 'lead.view_lead'
    permission_classes = [IsAuthenticated]
    serializer_class = MessageBatchSerializer
    pagination_class = CustomPagination
    filter_backends = [DjangoFilterBackend]
    filterset_class = MessageBatchFilter

    def get_queryset(self):
        # Counting drops the model's ordering: newest first again.
        return messaging.with_counts(MessageBatch.objects.select_related('created_by')).order_by('-created_at', '-id')

    @action(detail=True, methods=['post'])
    def cancel(self, request, pk=None):
        batch = self.get_object()
        if not _may_cancel(request.user, batch):
            raise PermissionDenied('Only who started this send, or someone allowed to stop anyone’s send, can stop it.')
        cancelled = messaging.cancel_batch(batch, request.user)
        return Response({'cancelled': cancelled, 'batch': _batch_payload(batch, request)})


# Saved texts --------------------------------------------------------------------


class MessageTemplateSerializer(serializers.ModelSerializer):
    channel_display = serializers.CharField(source='get_channel_display', read_only=True)
    created_by_name = serializers.CharField(source='created_by.name', read_only=True, default=None)
    updated_by_name = serializers.CharField(source='updated_by.name', read_only=True, default=None)
    sms_parts = serializers.SerializerMethodField()

    class Meta:
        model = MessageTemplate
        fields = [
            'id', 'name', 'channel', 'channel_display', 'text', 'sms_parts', 'use_count', 'last_used_at',
            'created_by_name', 'updated_by_name', 'created_at', 'updated_at',
        ]
        read_only_fields = ['use_count', 'last_used_at', 'created_at', 'updated_at']

    def get_sms_parts(self, template):
        """SMS the text takes as written (variables make it longer or shorter)."""
        return messaging.sms_parts(template.text) if template.channel != messaging.WHATSAPP else None

    def validate_name(self, value):
        value = ' '.join(value.split())
        taken = MessageTemplate.objects.filter(name__iexact=value)
        if self.instance is not None:
            taken = taken.exclude(pk=self.instance.pk)
        if taken.exists():
            raise ValidationError('A saved text with this name already exists.')
        return value

    def validate(self, attrs):
        channel = attrs.get('channel', self.instance.channel if self.instance else '')
        text = attrs.get('text', self.instance.text if self.instance else '')
        problem = messaging.text_problem(text, channel)
        if problem:
            raise ValidationError({'text': [problem]})
        return attrs


class MessageTemplateViewSet(ReadRights, viewsets.ModelViewSet):
    """Saved SMS / WhatsApp texts. Anyone signed in can pick one; saving,
    changing and deleting need the message template rights. Most used first.
    ?channel=sms gives the SMS ones and those for both; ?search= finds a name or text."""

    read_perm = OPEN
    serializer_class = MessageTemplateSerializer
    pagination_class = None
    filter_backends = [SearchFilter]
    search_fields = ['name', 'text']

    def get_queryset(self):
        queryset = MessageTemplate.objects.select_related('created_by', 'updated_by')
        channel = self.request.query_params.get('channel')
        if channel in messaging.CHANNELS:
            queryset = queryset.filter(channel__in=[channel, ''])
        return queryset

    def get_permissions(self):
        if self.action in ['create', 'update', 'partial_update', 'destroy']:
            return [IsAuthenticated(), IsStaffOrHasPermission()]
        return [IsAuthenticated()]

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user, updated_by=self.request.user)

    def perform_update(self, serializer):
        serializer.save(updated_by=self.request.user)
