"""Settings page forms. Secrets are write-only: blank keeps what is in use now."""
import re

from rest_framework import serializers

from apps.global_config.integrations import valid_from_address
from apps.global_config.models import EmailSettings
from apps.lead.models import PaymentAccount

ACCOUNT_ID = re.compile(r'^[0-9a-fA-F]{32}$')
BUCKET_NAME = re.compile(r'^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$')


class StorageSettingsSerializer(serializers.Serializer):
    account_id = serializers.CharField(max_length=64)
    access_key_id = serializers.CharField(max_length=128)
    secret_access_key = serializers.CharField(
        max_length=256, required=False, allow_blank=True, write_only=True, trim_whitespace=True,
    )
    bucket_name = serializers.CharField(max_length=63)
    public_url = serializers.URLField(max_length=300, required=False, allow_blank=True)

    def validate_account_id(self, value):
        value = value.strip()
        if not value:
            return value
        if not ACCOUNT_ID.match(value):
            raise serializers.ValidationError('Enter the 32-character account ID from Cloudflare.')
        return value.lower()

    def validate_access_key_id(self, value):
        return value.strip()

    def validate_bucket_name(self, value):
        value = value.strip()
        if not value:
            return value
        if not BUCKET_NAME.match(value):
            raise serializers.ValidationError(
                'Use 3–63 lowercase letters, numbers and hyphens.'
            )
        return value

    def validate_public_url(self, value):
        return value.strip().rstrip('/')


class EmailSettingsSerializer(serializers.Serializer):
    host = serializers.CharField(max_length=255)
    port = serializers.IntegerField(min_value=1, max_value=65535)
    security = serializers.ChoiceField(choices=EmailSettings.Security.choices)
    username = serializers.CharField(max_length=255, required=False, allow_blank=True)
    password = serializers.CharField(
        max_length=256, required=False, allow_blank=True, write_only=True, trim_whitespace=False,
    )
    from_email = serializers.CharField(max_length=255)

    def validate_host(self, value):
        value = value.strip()
        if value and (' ' in value or '/' in value):
            raise serializers.ValidationError('Enter a server name like smtp.gmail.com.')
        return value

    def validate_username(self, value):
        return value.strip()

    def validate_from_email(self, value):
        value = value.strip()
        if value and not valid_from_address(value):
            raise serializers.ValidationError(
                'Enter an email address, like noreply@skillshikshya.com or Skill Shikshya <noreply@skillshikshya.com>.'
            )
        return value


class EmailTestSerializer(EmailSettingsSerializer):
    """Test email: the form as it is now (saved or not) plus who to send it to."""

    to = serializers.EmailField()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ('host', 'port', 'security', 'from_email'):
            self.fields[name].required = False
        for name in ('host', 'from_email'):
            self.fields[name].allow_blank = True


class StorageTestSerializer(StorageSettingsSerializer):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ('account_id', 'access_key_id', 'bucket_name'):
            self.fields[name].required = False
            self.fields[name].allow_blank = True


class OrganisationSettingsSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=255)
    address = serializers.CharField(max_length=255, required=False, allow_blank=True)
    phone = serializers.CharField(max_length=50, required=False, allow_blank=True)
    email = serializers.EmailField(required=False, allow_blank=True)
    website = serializers.CharField(max_length=255, required=False, allow_blank=True)
    pan_number = serializers.CharField(max_length=50, required=False, allow_blank=True)
    logo_url = serializers.URLField(max_length=500, required=False, allow_blank=True)
    receipt_note = serializers.CharField(max_length=2000, required=False, allow_blank=True)


class TidyCalSettingsSerializer(serializers.Serializer):
    """The TidyCal personal access token (blank keeps the one in use) and the team to show."""

    api_token = serializers.CharField(
        max_length=4000, required=False, allow_blank=True, write_only=True, trim_whitespace=True,
    )
    # Left out: keep the team. None: every booking of the account.
    team_id = serializers.IntegerField(required=False, allow_null=True, min_value=1)

    def validate_api_token(self, value):
        value = value.strip()
        if value.lower().startswith('bearer '):
            value = value[7:].strip()
        if value and (len(value) < 16 or any(c.isspace() for c in value)):
            raise serializers.ValidationError("This doesn't look like a TidyCal token.")
        return value


class FonepaySettingsSerializer(serializers.Serializer):
    """Fonepay merchant details. A blank secret key keeps the one saved."""

    enabled = serializers.BooleanField()
    live = serializers.BooleanField()
    merchant_code = serializers.CharField(max_length=50)
    secret_key = serializers.CharField(
        max_length=500, required=False, allow_blank=True, write_only=True, trim_whitespace=True,
    )
    # The account online payments are recorded in.
    account = serializers.PrimaryKeyRelatedField(queryset=PaymentAccount.objects.filter(is_active=True))

    def validate_merchant_code(self, value):
        value = value.strip()
        if not value or any(c.isspace() or c == ',' for c in value):
            raise serializers.ValidationError('Enter the merchant code from Fonepay.')
        return value


# SMS and WhatsApp ------------------------------------------------------------
# Each key left out keeps what is saved. A blank endpoint or sender ID (or a null
# delay) is saved as blank, so the server's .env value is used. A blank API key
# keeps the saved one; api_key_clear: true removes it (then .env's is used).

SENDER_ID = re.compile(r'^[A-Za-z0-9 _.\-]+$')
DELAY_LIMIT_MS = 60000


def _endpoint():
    return serializers.URLField(max_length=300, required=False, allow_blank=True)


def _api_key():
    return serializers.CharField(max_length=512, required=False, allow_blank=True, write_only=True)


class _KeyForm(serializers.Serializer):
    def validate_endpoint(self, value):
        value = value.strip()
        if value and not value.lower().startswith('https://'):
            raise serializers.ValidationError('Use an https:// link.')
        return value

    def validate_api_key(self, value):
        value = value.strip()
        if any(ch.isspace() for ch in value):
            raise serializers.ValidationError("An API key can't have spaces in it.")
        return value

    def validate(self, attrs):
        if attrs.get('api_key') and attrs.get('api_key_clear'):
            raise serializers.ValidationError({'api_key_clear': ['Enter a new key or remove the saved one, not both.']})
        return attrs


class SmsSettingsSerializer(_KeyForm):
    endpoint = _endpoint()
    api_key = _api_key()
    api_key_clear = serializers.BooleanField(required=False, default=False)
    nt_sender_id = serializers.CharField(max_length=30, required=False, allow_blank=True)
    ncell_sender_id = serializers.CharField(max_length=30, required=False, allow_blank=True)

    def _sender_id(self, value):
        value = value.strip()
        if value and not SENDER_ID.match(value):
            raise serializers.ValidationError('Use letters, numbers, spaces, dots, hyphens and underscores.')
        return value

    def validate_nt_sender_id(self, value):
        return self._sender_id(value)

    def validate_ncell_sender_id(self, value):
        return self._sender_id(value)


class WhatsAppSettingsSerializer(_KeyForm):
    endpoint = _endpoint()
    api_key = _api_key()
    api_key_clear = serializers.BooleanField(required=False, default=False)
    delay_ms = serializers.IntegerField(min_value=0, max_value=DELAY_LIMIT_MS, required=False, allow_null=True)


class MessagingSettingsSerializer(serializers.Serializer):
    sms = SmsSettingsSerializer(required=False)
    whatsapp = WhatsAppSettingsSerializer(required=False)

    def validate(self, attrs):
        if not attrs.get('sms') and not attrs.get('whatsapp'):
            raise serializers.ValidationError('Send the sms or whatsapp settings to save.')
        return attrs


class MessagingTestSerializer(serializers.Serializer):
    """Send one real message with the form as typed (not saved) to `to`."""

    channel = serializers.ChoiceField(choices=['sms', 'whatsapp'])
    to = serializers.CharField(max_length=30)
    text = serializers.CharField(max_length=1000, required=False, allow_blank=True)
    sms = SmsSettingsSerializer(required=False)
    whatsapp = WhatsAppSettingsSerializer(required=False)
