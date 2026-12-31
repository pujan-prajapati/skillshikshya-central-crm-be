"""Bulk emails, for the sends history (SMS / WhatsApp sends are MessageBatch,
apps.lead.messaging_views).

GET email-batches/              every bulk email of the workspace, newest first (?mine=true, ?created_by=)
GET email-batches/{id}/         one, with its counts
GET email-batches/{id}/emails/  its emails: who, status, error (?status=queued|sent|failed|skipped)

Emails go out as soon as the mail server takes them, so a batch is "sending"
only while some still wait in the queue.
"""
import django_filters
from django.db.models import Count, Max, Q
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated

from apps.global_config.models import EmailLog
from apps.global_config.pagination import CustomPagination
from apps.global_config.permissions import ReadRights
from apps.lead.models import EmailBatch

Status = EmailLog.Status


def with_counts(queryset):
    def count(status=None):
        return Count('emails', filter=Q(emails__status=status) if status else None, distinct=True)

    return queryset.annotate(
        total=count(), queued=count(Status.QUEUED), sent=count(Status.SENT),
        failed=count(Status.FAILED), not_sent=count(Status.SKIPPED),
        typed_in=Count('emails', filter=Q(emails__lead__isnull=True), distinct=True),
        last_sent_at=Max('emails__sent_at'),
    )


class EmailBatchSerializer(serializers.ModelSerializer):
    created_by_name = serializers.CharField(source='created_by.name', read_only=True, default=None)
    template_name = serializers.CharField(source='template.name', read_only=True, default=None)
    status = serializers.SerializerMethodField()
    status_display = serializers.SerializerMethodField()
    counts = serializers.SerializerMethodField()
    finished_at = serializers.SerializerMethodField()

    class Meta:
        model = EmailBatch
        fields = [
            'id', 'subject', 'body', 'template', 'template_name', 'status', 'status_display', 'counts',
            'extra_emails', 'skipped', 'created_by', 'created_by_name', 'created_at', 'finished_at',
        ]
        read_only_fields = fields

    def get_status(self, batch):
        return 'sending' if getattr(batch, 'queued', 0) else 'done'

    def get_status_display(self, batch):
        return 'Sending' if getattr(batch, 'queued', 0) else 'Done'

    def get_counts(self, batch):
        keys = ('total', 'queued', 'sent', 'failed', 'not_sent', 'typed_in')
        return {key: getattr(batch, key, 0) for key in keys}

    def get_finished_at(self, batch):
        return None if getattr(batch, 'queued', 0) else getattr(batch, 'last_sent_at', None)


class BatchEmailSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    lead_name = serializers.CharField(source='lead.display_name', read_only=True, default=None)
    typed_in = serializers.SerializerMethodField()

    class Meta:
        model = EmailLog
        fields = [
            'id', 'to_email', 'lead', 'lead_name', 'typed_in', 'status', 'status_display', 'error',
            'subject', 'created_at', 'sent_at',
        ]
        read_only_fields = fields

    def get_typed_in(self, log):
        """An address typed in, not one of the people picked."""
        return log.lead_id is None


def email_batch_payload(batch, request):
    batch = with_counts(EmailBatch._base_manager.select_related('created_by', 'template')).get(pk=batch.pk)
    return EmailBatchSerializer(batch, context={'request': request}).data


class EmailBatchFilter(django_filters.FilterSet):
    mine = django_filters.BooleanFilter(method='filter_mine')

    class Meta:
        model = EmailBatch
        fields = ['created_by']

    def filter_mine(self, queryset, name, value):
        return queryset.filter(created_by=self.request.user) if value else queryset


class EmailBatchViewSet(ReadRights, viewsets.ReadOnlyModelViewSet):
    read_perm = 'lead.view_lead'
    permission_classes = [IsAuthenticated]
    serializer_class = EmailBatchSerializer
    pagination_class = CustomPagination
    filter_backends = [DjangoFilterBackend]
    filterset_class = EmailBatchFilter

    def get_queryset(self):
        # Counting drops the model's ordering: newest first again.
        return with_counts(EmailBatch.objects.select_related('created_by', 'template')).order_by('-created_at', '-id')

    @action(detail=True, methods=['get'])
    def emails(self, request, pk=None):
        batch = self.get_object()
        # Unscoped, like the counts: an email to a lead moved since to another workspace still shows.
        emails = EmailLog._base_manager.filter(batch=batch).select_related('lead').order_by('id')
        wanted = request.query_params.get('status')
        if wanted in Status.values:
            emails = emails.filter(status=wanted)
        page = self.paginate_queryset(emails)
        return self.get_paginated_response(BatchEmailSerializer(page, many=True).data)
