from django.db import transaction
from django.db.models import Max
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.global_config.permissions import OPEN, IsStaffOrHasPermission, ReadRights, can, needs
from apps.lead.b2b import SLUG as B2B_SLUG, ensure_b2b_setup
from apps.workspace import manage
from apps.workspace.models import Workspace
from apps.workspace.serializers import (
    ManagedWorkspaceSerializer,
    NewWorkspaceSerializer,
    WorkspaceSerializer,
)


# Who sees Settings › Workspaces (with each workspace's counts).
MANAGE = ('workspace.add_workspace', 'workspace.change_workspace', 'workspace.delete_workspace')


class WorkspaceViewSet(
    ReadRights,
    mixins.ListModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """Every workspace. Anyone signed in reads the list (Users › Edit picks from
    it); staff, or roles with workspace.add / change / delete_workspace, add,
    rename and reorder, and remove them (Settings › Workspaces)."""

    permission_classes = [IsAuthenticated, IsStaffOrHasPermission]
    read_perm = OPEN
    queryset = Workspace.objects.all()
    pagination_class = None

    def get_serializer_class(self):
        if self.action == 'create':
            return NewWorkspaceSerializer
        if self.action == 'list' and not can(self.request.user, MANAGE):
            return WorkspaceSerializer
        return ManagedWorkspaceSerializer

    @transaction.atomic
    def perform_create(self, serializer):
        from apps.account.models import User

        copy_from = serializer.validated_data.pop('copy_from', None)
        name = serializer.validated_data['name']
        last = Workspace.objects.aggregate(last=Max('position'))['last'] or 0
        workspace = serializer.save(slug=manage.unique_slug(name), position=last + 1)
        if copy_from is not None:
            manage.copy_setup(copy_from, workspace)
        if workspace.slug == B2B_SLUG:
            ensure_b2b_setup(workspace)
        # Everyone can open a new workspace; admins change that in Users › Edit.
        workspace.users.add(*User.objects.all())

    def perform_destroy(self, instance):
        try:
            manage.remove(instance)
        except ValueError as exc:
            raise ValidationError({'detail': str(exc)})

    def get_permissions(self):
        if self.action == 'reorder':
            return [IsAuthenticated(), needs('workspace.change_workspace')()]
        return super().get_permissions()

    @action(detail=False, methods=['post'])
    def reorder(self, request):
        """Put the workspaces in the order of `ids` (the switcher's order)."""
        ids = request.data.get('ids')
        known = set(Workspace.objects.values_list('id', flat=True))
        if not isinstance(ids, list) or set(ids) != known or len(ids) != len(known):
            raise ValidationError({'ids': ['Send every workspace id once.']})
        with transaction.atomic():
            for position, pk in enumerate(ids):
                Workspace.objects.filter(pk=pk).update(position=position)
        return Response(
            ManagedWorkspaceSerializer(Workspace.objects.all(), many=True).data, status=status.HTTP_200_OK,
        )
