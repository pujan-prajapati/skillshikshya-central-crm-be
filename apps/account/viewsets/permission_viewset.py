from rest_framework import mixins, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.account import rights
from apps.account.serializers.permission_serializer import PermissionSerializer
from apps.global_config.pagination import CustomPagination
from apps.global_config.permissions import ReadRights

# Who edits roles needs the list of rights to pick from.
ROLE_EDITORS = ('auth.add_group', 'auth.change_group')


class PermissionViewSet(ReadRights, mixins.ListModelMixin, viewsets.GenericViewSet):
    """The rights Settings › Roles offers (apps.account.rights).

    GET permissions/          every right, paged, each with its section, group title, label and description
    GET permissions/grouped/  the same, as the Roles screen shows them: sections › groups › rights
    """

    read_perm = ROLE_EDITORS
    queryset = rights.offered().order_by('content_type__app_label', 'content_type__model', 'id')
    serializer_class = PermissionSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = CustomPagination

    @action(detail=False, methods=['get'], pagination_class=None)
    def grouped(self, request):
        return Response({'sections': rights.grouped()})
