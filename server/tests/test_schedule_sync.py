import datetime

import pytest

from django.utils import timezone

from tomato.models import DJScheduleSlot
from tomato.schedule_sync import apply_slots, export_url


def test_export_url_from_edit_url():
    sheet_id = "1nRK8IGoSnIYJMfJ3kH7xC-AqHNF7v91zh1GUsTNUen4"
    assert (
        export_url(f"https://docs.google.com/spreadsheets/d/{sheet_id}/edit?gid=0#gid=0")
        == f"https://docs.google.com/spreadsheets/d/{sheet_id}/export?format=xlsx"
    )


def test_export_url_passthrough():
    assert export_url(" https://example.com/schedule.xlsx ") == "https://example.com/schedule.xlsx"


def _slot(hour, dj, notes=""):
    start = timezone.make_aware(datetime.datetime(2026, 8, 27, hour))
    return (start, start + datetime.timedelta(hours=2), dj, notes)


@pytest.mark.django_db
def test_apply_slots_replaces_and_detects_no_change():
    assert apply_slots([_slot(0, "Klee"), _slot(2, "Boyscout")]) is True
    assert DJScheduleSlot.objects.count() == 2

    # Identical content: no write
    assert apply_slots([_slot(0, "Klee"), _slot(2, "Boyscout")]) is False

    # A last-minute swap replaces the table
    assert apply_slots([_slot(0, "Klee"), _slot(2, "Fireclown", "covering for Boyscout")]) is True
    slots = list(DJScheduleSlot.objects.order_by("start"))
    assert [s.dj_name for s in slots] == ["Klee", "Fireclown"]
    assert slots[1].notes == "covering for Boyscout"
