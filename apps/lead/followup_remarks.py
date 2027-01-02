"""Remarks shown on a follow-up row (Follow-ups list, requirement 4).

The client asked for "remarks" in the empty middle of each follow-up row. A
follow-up can carry more than one note, so the API sends each of them and one
best pick (`remarks`), first of:

1. followup — the note written when the follow-up was completed;
2. call     — the note of the call that set this follow-up;
3. last_call — the lead's newest call note;
4. lead     — the lead's own notes.

`remarks_source` says which one it is, with who wrote it and when (not for
the lead's notes). with_remarks() adds the newest call note to a follow-up
queryset in the same query, so a list needs no query per row.
"""
from django.db.models import OuterRef, Q, Subquery

from apps.lead.models import LeadCall


def with_remarks(queryset):
    """Follow-ups with their lead's newest call note (and its caller and time)."""
    notes = LeadCall._base_manager.filter(lead=OuterRef('lead_id')).exclude(
        Q(notes__isnull=True) | Q(notes=''),
    ).order_by('-call_timestamp', '-id')
    return queryset.select_related('call', 'call__created_by').annotate(
        last_call_notes=Subquery(notes.values('notes')[:1]),
        last_call_notes_at=Subquery(notes.values('call_timestamp')[:1]),
        last_call_notes_by=Subquery(notes.values('caller')[:1]),
    )


def _clean(text):
    return (text or '').strip()


def remarks_of(followup):
    """{remarks, remarks_source, remarks_by, remarks_at, call_notes, last_call_notes, lead_notes}."""
    call = followup.call if followup.call_id else None
    if not hasattr(followup, 'last_call_notes'):
        newest = LeadCall._base_manager.filter(lead_id=followup.lead_id).exclude(
            Q(notes__isnull=True) | Q(notes=''),
        ).order_by('-call_timestamp', '-id').first()
        followup.last_call_notes = newest.notes if newest else None
        followup.last_call_notes_at = newest.call_timestamp if newest else None
        followup.last_call_notes_by = newest.caller if newest else None
    call_by = (call.created_by.name if call and call.created_by_id else None) or (call.caller if call else None)
    picks = [
        ('followup', _clean(followup.notes), followup.updated_by.name if followup.updated_by_id else None,
         followup.completed_at),
        ('call', _clean(call.notes) if call else '', call_by, call.call_timestamp if call else None),
        ('last_call', _clean(followup.last_call_notes), followup.last_call_notes_by, followup.last_call_notes_at),
        ('lead', _clean(followup.lead.notes), None, None),
    ]
    source, text, by, at = next((p for p in picks if p[1]), (None, '', None, None))
    return {
        'remarks': text,
        'remarks_source': source,
        'remarks_by': by,
        'remarks_at': at.isoformat() if at else None,
        'call_notes': picks[1][1] or None,
        'last_call_notes': picks[2][1] or None,
        'lead_notes': picks[3][1] or None,
    }


class RemarksMixin:
    """Adds the remarks fields (remarks_of) to a follow-up serializer's output."""

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data.update(remarks_of(instance))
        return data
