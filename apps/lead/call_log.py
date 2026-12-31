import csv
from contextvars import copy_context
from zoneinfo import ZoneInfo

from django.db.models.functions import Coalesce
from django.http import StreamingHttpResponse
from django.urls import reverse
from django.utils import timezone

from apps.callminutes.utils import format_duration


NEPAL = ZoneInfo('Asia/Kathmandu')
CSV_COLUMNS = (
    'Date & time (NPT)', 'Direction', 'Lead', 'Reference', 'Phone', 'Caller',
    'Logged by', 'Duration (MM:SS)', 'Seconds', 'Outcome', 'Notes', 'Recording',
)


def scope_call_branch(queryset, user):
    # The lead's branch takes precedence for legacy calls whose own branch is missing or stale.
    queryset = queryset.alias(call_branch_id=Coalesce('lead__branch_id', 'branch_id'))
    if user.branch_id and not (user.is_staff or user.is_superuser):
        queryset = queryset.filter(call_branch_id=user.branch_id)
    return queryset


def csv_cell(value):
    if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@')):
        return "'" + value
    return value


class CsvBuffer:
    def write(self, value):
        return value


def export_calls(queryset, request):
    # The queryset is evaluated after the response leaves the view. Preserve workspace scoping.
    context = copy_context()
    calls = queryset.iterator(chunk_size=1000)
    writer = csv.writer(CsvBuffer())

    def rows():
        yield '\ufeff'
        yield writer.writerow(CSV_COLUMNS)
        try:
            while (call := context.run(next, calls, None)) is not None:
                recording = call.recording_url
                if not recording and hasattr(call, 'recording'):
                    path = reverse('lead-call-recording', kwargs={'lead_pk': call.lead_id, 'pk': call.pk})
                    recording = request.build_absolute_uri(path)
                yield writer.writerow(map(csv_cell, (
                    timezone.localtime(call.call_timestamp, NEPAL).strftime('%Y-%m-%d %H:%M:%S'),
                    call.get_direction_display(), call.lead.display_name, call.lead.reference_number,
                    call.phone_number, call.caller, call.created_by.name if call.created_by_id else '',
                    format_duration(call.duration_seconds), call.duration_seconds, call.outcome,
                    call.notes, recording,
                )))
        finally:
            context.run(calls.close)

    today = timezone.localdate(timezone=NEPAL)
    response = StreamingHttpResponse(rows(), content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="calls-{today}.csv"'
    return response
