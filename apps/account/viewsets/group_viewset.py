from django.contrib.auth.models import Group
from rest_framework import viewsets
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import SAFE_METHODS, IsAuthenticated
from apps.account.rights import missing_rights
from apps.account.serializers.group_serializer import GroupSerializer
from apps.global_config.pagination import CustomPagination
from apps.global_config.permissions import IsStaffOrHasPermission, ReadRights, OPEN


class GroupViewSet(ReadRights, viewsets.ModelViewSet):
    read_perm = OPEN
    queryset = Group.objects.prefetch_related('permissions').order_by('name')
    serializer_class = GroupSerializer
    pagination_class = CustomPagination

    def get_permissions(self):
        # Anyone signed in may read roles (the counselor list and the user
        # form need them). Staff, or users with auth.add / change / delete_group,
        # change them; GroupSerializer keeps those users to the rights they hold.
        if self.request.method in SAFE_METHODS:
            return [IsAuthenticated()]
        return [IsAuthenticated(), IsStaffOrHasPermission()]

    def perform_destroy(self, instance):
        missing = missing_rights(self.request.user, instance.permissions.all())
        if missing:
            raise PermissionDenied(
                f'You can’t delete the {instance.name} role: it has rights you don’t have ({missing}).'
            )
        instance.delete()
