"""Settings › Automations API. See apps/lead/automations.py and docs/frontend-automations.md.

    GET    /api/automations/                 all of them, in order (?trigger=, ?action=, ?status=, ?is_active=)
    POST   /api/automations/                 {name, trigger, action | status, steps, is_active?}
    PATCH  /api/automations/{id}/            change it
    DELETE /api/automations/{id}/            delete it (its past runs stay in the history)
    POST   /api/automations/reorder/         {"ids": [...]}: the order they run in
    GET    /api/automations/options/         step types, limits and the {{variables}} a message can use
    GET    /api/automation-runs/             what ran (?lead=, ?automation=, ?call=, ?followup=)
"""
import re

import django_filters
from django.db import transaction
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.global_config.pagination import CustomPagination
from apps.global_config.permissions import OPEN, IsStaffOrHasPermission, ReadRights, needs
from apps.lead import automations, messaging
from apps.lead.models import Automation, AutomationRun, EmailTemplate, LeadStatus

TIME = re.compile(r'^([01]\d|2[0-3]):[0-5]\d$')


def _int(value, name, low, high):
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f'{name} must be a whole number.')
    if not low <= value <= high:
        raise ValidationError(f'{name} must be from {low} to {high}.')
    return value


def clean_step(step):
    """The step as saved, or ValidationError with what is wrong."""
    if not isinstance(step, dict):
        raise ValidationError('Each step must be an object.')
    kind = step.get('type')
    if kind not in automations.STEP_TYPES:
        raise ValidationError(f'Unknown step type: {kind!r}.')
    if kind == 'followup':
        has_days, has_hours = step.get('days') is not None, step.get('hours') is not None
        if has_days == has_hours:
            raise ValidationError('A follow-up step needs days or hours (one of them).')
        clean = {'type': kind}
        if has_hours:
            clean['hours'] = _int(step['hours'], 'Hours', 1, automations.MAX_HOURS)
        else:
            clean['days'] = _int(step['days'], 'Days', 0, automations.MAX_DAYS)
            at = step.get('time') or None
            if at is not None and not (isinstance(at, str) and TIME.match(at)):
                raise ValidationError('Time must be HH:MM, e.g. 10:00.')
            clean['time'] = at
        purpose = step.get('purpose') or ''
        if not isinstance(purpose, str) or len(purpose) > 500:
            raise ValidationError('The purpose is at most 500 characters.')
        assign_to = step.get('assign_to') or 'counselor'
        if assign_to not in automations.ASSIGN_TO:
            raise ValidationError('assign_to is "counselor" or "caller".')
        clean.update(purpose=purpose.strip(), assign_to=assign_to)
        return clean
    if kind == 'email':
        template = step.get('template')
        if isinstance(template, bool) or not isinstance(template, int) or not EmailTemplate.objects.filter(pk=template).exists():
            raise ValidationError('Pick a saved email.')
        return {'type': kind, 'template': template}
    if kind in messaging.CHANNELS:
        text = step.get('text')
        problem = messaging.text_problem(text if isinstance(text, str) else '', kind)
        if problem:
            raise ValidationError(problem)
        return {'type': kind, 'text': text}
    status = step.get('status')
    if isinstance(status, bool) or not isinstance(status, int) or not LeadStatus.objects.filter(pk=status, is_active=True).exists():
        raise ValidationError('Pick a status.')
    return {'type': kind, 'status': status}


class AutomationSerializer(serializers.ModelSerializer):
    trigger_display = serializers.CharField(source='get_trigger_display', read_only=True)
    action_name = serializers.CharField(source='action.name', read_only=True, default=None)
    status_name = serializers.CharField(source='status.name', read_only=True, default=None)
    created_by_name = serializers.CharField(source='created_by.name', read_only=True, default=None)
    updated_by_name = serializers.CharField(source='updated_by.name', read_only=True, default=None)

    class Meta:
        model = Automation
        fields = [
            'id', 'name', 'is_active', 'trigger', 'trigger_display', 'action', 'action_name',
            'status', 'status_name', 'steps', 'position',
            'created_by_name', 'updated_by_name', 'created_at', 'updated_at',
        ]
        read_only_fields = ['position', 'created_at', 'updated_at']

    def validate_name(self, value):
        value = ' '.join(value.split())
        if not value:
            raise ValidationError('Give it a name.')
        return value

    def validate_steps(self, value):
        if not isinstance(value, list) or not value:
            raise ValidationError('Add at least one step.')
        if len(value) > automations.MAX_STEPS:
            raise ValidationError(f'At most {automations.MAX_STEPS} steps.')
        cleaned, errors = [], {}
        for index, step in enumerate(value):
            try:
                cleaned.append(clean_step(step))
            except ValidationError as exc:
                errors[str(index)] = exc.detail
        if errors:
            raise ValidationError(errors)
        return cleaned

    def validate(self, attrs):
        current = self.instance
        trigger = attrs.get('trigger', current.trigger if current else None)
        action_ = attrs.get('action', current.action if current else None)
        status = attrs.get('status', current.status if current else None)
        if trigger == Automation.Trigger.ACTION:
            if action_ is None:
                raise ValidationError({'action': ['Pick the action.']})
            attrs['status'] = None
        elif trigger == Automation.Trigger.STATUS:
            if status is None:
                raise ValidationError({'status': ['Pick the outcome.']})
            attrs['action'] = None
        return attrs


class AutomationFilter(django_filters.FilterSet):
    class Meta:
        model = Automation
        fields = ['trigger', 'action', 'status', 'is_active']


class AutomationViewSet(ReadRights, viewsets.ModelViewSet):
    """Settings › Automations. Anyone signed in can read them (Log a call shows
    which actions run one); adding, changing and deleting need the automation rights."""

    read_perm = OPEN
    serializer_class = AutomationSerializer
    pagination_class = None
    filter_backends = [DjangoFilterBackend]
    filterset_class = AutomationFilter

    def get_queryset(self):
        return Automation.objects.select_related('action', 'status', 'created_by', 'updated_by').order_by('position', 'id')

    def get_permissions(self):
        if self.action == 'reorder':
            return [IsAuthenticated(), needs('lead.change_automation')()]
        if self.action in ['create', 'update', 'partial_update', 'destroy']:
            return [IsAuthenticated(), IsStaffOrHasPermission()]
        return [IsAuthenticated()]

    def perform_create(self, serializer):
        from django.db.models import Max

        last = Automation.objects.aggregate(last=Max('position'))['last']
        serializer.save(
            created_by=self.request.user, updated_by=self.request.user,
            position=(last + 1) if last is not None else 0,
        )

    def perform_update(self, serializer):
        serializer.save(updated_by=self.request.user)

    @action(detail=False, methods=['post'])
    @transaction.atomic
    def reorder(self, request):
        ids = request.data.get('ids')
        if not isinstance(ids, list) or not all(isinstance(pk, int) and not isinstance(pk, bool) for pk in ids):
            raise ValidationError({'ids': ['Send the automation ids in their new order.']})
        mine = set(Automation.objects.filter(pk__in=ids).values_list('pk', flat=True))
        for position, pk in enumerate(pk for pk in ids if pk in mine):
            Automation.objects.filter(pk=pk).update(position=position)
        return Response(self.get_serializer(self.get_queryset(), many=True).data)

    @action(detail=False, methods=['get'])
    def options(self, request):
        """What the editor needs: step types, limits, message limits and variables, and which channels work."""
        from apps.lead.lead_mail import variables_list

        return Response({
            'triggers': [{'value': value, 'label': label} for value, label in Automation.Trigger.choices],
            'step_types': [{'value': key, 'label': automations.STEP_LABELS[key]} for key in automations.STEP_TYPES],
            'max_steps': automations.MAX_STEPS,
            'followup': {'max_days': automations.MAX_DAYS, 'max_hours': automations.MAX_HOURS,
                         'assign_to': [{'value': 'counselor', 'label': "Lead's counselor"},
                                       {'value': 'caller', 'label': 'Who logged the call'}]},
            'channels': {
                channel: {'ready': messaging.ready(channel), 'max_length': messaging.MAX_LENGTH[channel]}
                for channel in messaging.CHANNELS
            },
            'variables': variables_list(),
        })


class AutomationRunSerializer(serializers.ModelSerializer):
    lead_name = serializers.CharField(source='lead.display_name', read_only=True, default=None)
    created_by_name = serializers.CharField(source='created_by.name', read_only=True, default=None)
    summary = serializers.SerializerMethodField()

    class Meta:
        model = AutomationRun
        fields = [
            'id', 'automation', 'automation_name', 'reason', 'lead', 'lead_name', 'call', 'followup',
            'steps', 'summary', 'created_by', 'created_by_name', 'created_at',
        ]
        read_only_fields = fields

    def get_summary(self, record):
        return automations.describe(record)


class AutomationRunFilter(django_filters.FilterSet):
    class Meta:
        model = AutomationRun
        fields = ['lead', 'automation', 'call', 'followup']


class AutomationRunViewSet(ReadRights, viewsets.ReadOnlyModelViewSet):
    read_perm = 'lead.view_lead'
    permission_classes = [IsAuthenticated]
    serializer_class = AutomationRunSerializer
    pagination_class = CustomPagination
    filter_backends = [DjangoFilterBackend]
    filterset_class = AutomationRunFilter

    def get_queryset(self):
        return AutomationRun.objects.select_related('lead', 'created_by')
