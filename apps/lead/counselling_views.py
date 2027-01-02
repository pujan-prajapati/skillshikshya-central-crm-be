"""Physical counselling APIs (requirements 28 and 5). See apps/lead/counselling.py.

    GET  /api/leads/{id}/physical-counselling/            the lead's sessions, newest first
    POST /api/leads/{id}/physical-counselling/            {remarks, session_at?}: Visited office on
    POST /api/leads/{id}/physical-counselling/{sid}/next/ {status?, action?, followup_at?, purpose?}
    GET  /api/physical-counselling/                        the sidebar list: leads with a session
"""
import django_filters
from django.db.models import Count, Exists, OuterRef, Subquery
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.filters import OrderingFilter
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.global_config.pagination import CustomPagination
from apps.global_config.permissions import ReadRights, needs
from apps.global_config.search import SearchFilter
from apps.lead import business_day, counselling
from apps.lead.models import CounsellingSession, Lead, LeadAction, LeadStatus


class CounsellingSessionSerializer(serializers.ModelSerializer):
    counselled_by_name = serializers.CharField(source='counselled_by.name', read_only=True, default=None)
    status_after_name = serializers.CharField(source='status_after.name', read_only=True, default=None)
    action_after_name = serializers.CharField(source='action_after.name', read_only=True, default=None)
    followup_at = serializers.DateTimeField(source='followup.scheduled_at', read_only=True, default=None)
    session_at = serializers.DateTimeField(required=False)

    class Meta:
        model = CounsellingSession
        fields = [
            'id', 'lead', 'remarks', 'session_at', 'counselled_by', 'counselled_by_name',
            'status_after', 'status_after_name', 'action_after', 'action_after_name',
            'followup', 'followup_at', 'created_at',
        ]
        read_only_fields = [
            'lead', 'counselled_by', 'status_after', 'action_after', 'followup', 'created_at',
        ]


class NextStepSerializer(serializers.Serializer):
    """The "What's next?" popup after the remarks: any of status, action, follow-up."""

    status = serializers.PrimaryKeyRelatedField(
        queryset=LeadStatus.objects.filter(is_active=True), required=False, allow_null=True, default=None,
    )
    action = serializers.PrimaryKeyRelatedField(
        queryset=LeadAction.objects.all(), required=False, allow_null=True, default=None,
    )
    followup_at = serializers.DateTimeField(required=False, allow_null=True, default=None)
    purpose = serializers.CharField(required=False, allow_blank=True, default='')


class CounsellingSessionViewSet(
    ReadRights, mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet,
):
    read_perm = 'lead.view_lead'
    serializer_class = CounsellingSessionSerializer
    pagination_class = None

    def get_queryset(self):
        return CounsellingSession.objects.filter(lead_id=self.kwargs['lead_pk']).select_related(
            'counselled_by', 'status_after', 'action_after', 'followup',
        )

    def get_permissions(self):
        if self.action in ('create', 'next'):
            # The same right as turning Visited office on today.
            return [IsAuthenticated(), needs('lead.change_lead')()]
        return [IsAuthenticated()]

    def create(self, request, lead_pk=None):
        from apps.lead.views import lead_or_404

        body = self.get_serializer(data=request.data)
        body.is_valid(raise_exception=True)
        session = counselling.save(
            lead_or_404(lead_pk), user=request.user, remarks=body.validated_data['remarks'],
            session_at=body.validated_data.get('session_at'),
        )
        return Response(self.get_serializer(session).data, status=201)

    @action(detail=True, methods=['post'])
    def next(self, request, lead_pk=None, pk=None):
        from apps.lead.views import check_action_right

        body = NextStepSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        check_action_right(body.validated_data['action'], request.user)
        session = counselling.next_step(self.get_object(), user=request.user, **body.validated_data)
        return Response(self.get_serializer(session).data)


class PhysicalCounsellingFilter(django_filters.FilterSet):
    # A session on or between these days (working days, like the Leads dates).
    from_date = django_filters.DateFilter(method='filter_session_day')
    to_date = django_filters.DateFilter(method='filter_session_day')
    # Who counselled (any of the lead's sessions).
    counselled_by = django_filters.NumberFilter(method='filter_counselled_by')

    class Meta:
        model = Lead
        fields = ['assigned_counselor', 'primary_course', 'status', 'action']

    def filter_session_day(self, queryset, name, value):
        if name == 'from_date':
            cond = {'session_at__gte': business_day.start_of(value)}
        else:
            cond = {'session_at__lt': business_day.end_of(value)}
        return queryset.filter(Exists(CounsellingSession._base_manager.filter(lead=OuterRef('pk'), **cond)))

    def filter_counselled_by(self, queryset, name, value):
        return queryset.filter(Exists(CounsellingSession._base_manager.filter(lead=OuterRef('pk'), counselled_by=value)))


class PhysicalCounsellingListSerializer(serializers.ModelSerializer):
    lead = serializers.IntegerField(source='id', read_only=True)
    lead_name = serializers.CharField(source='display_name', read_only=True)
    course_name = serializers.CharField(source='primary_course.name', read_only=True, default=None)
    counselor_name = serializers.CharField(source='assigned_counselor.name', read_only=True, default=None)
    status_name = serializers.CharField(source='status.name', read_only=True, default=None)
    status_color = serializers.CharField(source='status.color', read_only=True, default=None)
    action_name = serializers.CharField(source='action.name', read_only=True, default=None)
    sessions_count = serializers.IntegerField(read_only=True)
    last_session = serializers.IntegerField(read_only=True)
    last_session_at = serializers.DateTimeField(read_only=True)
    last_remarks = serializers.CharField(read_only=True)
    last_counselled_by_name = serializers.CharField(read_only=True)

    class Meta:
        model = Lead
        fields = [
            'lead', 'lead_name', 'phone', 'primary_course', 'course_name', 'assigned_counselor', 'counselor_name',
            'status', 'status_name', 'status_color', 'action', 'action_name', 'is_converted', 'visited_office',
            'sessions_count', 'last_session', 'last_session_at', 'last_remarks', 'last_counselled_by_name',
        ]


class PhysicalCounsellingViewSet(ReadRights, viewsets.ReadOnlyModelViewSet):
    """The Physical counselling page: every lead with a session, newest session first."""

    read_perm = 'lead.view_lead'
    serializer_class = PhysicalCounsellingListSerializer
    pagination_class = CustomPagination
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_class = PhysicalCounsellingFilter
    search_fields = ['full_name', 'phone', 'secondary_phone', 'email']
    ordering_fields = ['last_session_at', 'sessions_count']
    ordering = ['-last_session_at', '-id']

    def get_queryset(self):
        sessions = CounsellingSession._base_manager.filter(lead=OuterRef('pk'))
        newest = sessions.order_by('-session_at', '-id')
        return Lead.objects.filter(is_deleted=False).filter(Exists(sessions)).select_related(
            'primary_course', 'assigned_counselor', 'status', 'action',
        ).annotate(
            sessions_count=Subquery(
                sessions.order_by().values('lead').annotate(n=Count('id')).values('n')[:1]
            ),
            last_session=Subquery(newest.values('id')[:1]),
            last_session_at=Subquery(newest.values('session_at')[:1]),
            last_remarks=Subquery(newest.values('remarks')[:1]),
            last_counselled_by_name=Subquery(newest.values('counselled_by__name')[:1]),
        )
