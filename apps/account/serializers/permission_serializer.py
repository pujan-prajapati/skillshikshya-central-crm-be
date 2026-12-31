from django.contrib.auth.models import Permission
from rest_framework import serializers

from apps.account import rights


class PermissionSerializer(serializers.ModelSerializer):
    # The group heading on the role screen, e.g. "Calls".
    content_type_name = serializers.SerializerMethodField()
    section = serializers.SerializerMethodField()
    perm = serializers.SerializerMethodField()
    label = serializers.SerializerMethodField()
    description = serializers.SerializerMethodField()

    class Meta:
        model = Permission
        fields = [
            'id', 'name', 'codename', 'perm', 'content_type', 'content_type_name', 'section', 'label', 'description',
        ]

    def get_content_type_name(self, obj):
        return rights.title_of(obj)

    def get_section(self, obj):
        return rights.section_of(obj)

    def get_perm(self, obj):
        return rights.name_of(obj)

    def get_label(self, obj):
        return rights.label_of(obj)[0]

    def get_description(self, obj):
        return rights.label_of(obj)[1]
