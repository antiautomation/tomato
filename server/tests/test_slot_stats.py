import datetime

import pytest

from django.utils import timezone

from constance import config
from constance.test import override_config

from tomato.models import ClientLogEntry, DJScheduleSlot
from tomato.slot_stats import dj_rollup, slot_anchor, slots_payload


def local(year, month, day, hour, minute=0):
    return timezone.make_aware(datetime.datetime(year, month, day, hour, minute))


def log(when, entry_type):
    return ClientLogEntry.objects.create(created_at=when, type=entry_type)


@pytest.mark.django_db
def test_slot_anchor_parses_and_falls_back():
    assert slot_anchor() == 0
    with override_config(DASHBOARD_SLOT_START_TIME="01:00"):
        assert slot_anchor() == 60
    with override_config(DASHBOARD_SLOT_START_TIME="not a time"):
        assert slot_anchor() == 0


@pytest.mark.django_db
def test_slots_bucket_by_anchor():
    date = datetime.date(2026, 8, 20)
    log(local(2026, 8, 20, 0, 30), ClientLogEntry.Type.PLAYED_STOPSET)
    log(local(2026, 8, 20, 1, 30), ClientLogEntry.Type.PLAYED_STOPSET)
    log(local(2026, 8, 20, 2, 30), ClientLogEntry.Type.PLAYED_STOPSET)

    now = local(2026, 8, 21, 0)
    payload = slots_payload(date, now=now)
    assert [s["played_stopsets"] for s in payload["slots"][:2]] == [2, 1]

    # With a 01:00 anchor, the 00:30 entry belongs to the previous day; the
    # other two land together in the day's first slot (01:00-03:00)
    with override_config(DASHBOARD_SLOT_START_TIME="01:00"):
        payload = slots_payload(date, now=now)
        assert payload["slots"][0]["label"].startswith("01:00")
        assert [s["played_stopsets"] for s in payload["slots"][:2]] == [2, 0]


@pytest.mark.django_db
def test_slots_match_schedule_and_current():
    date = datetime.date(2026, 8, 20)
    DJScheduleSlot.objects.create(start=local(2026, 8, 20, 0), end=local(2026, 8, 20, 2), dj_name="Klee")
    DJScheduleSlot.objects.create(
        start=local(2026, 8, 20, 2), end=local(2026, 8, 20, 4), dj_name="Boyscout", notes="w/ Guest (02:30)"
    )

    payload = slots_payload(date, now=local(2026, 8, 20, 2, 15))
    assert payload["slots"][0]["dj"] == "Klee"
    assert payload["slots"][1]["dj"] == "Boyscout"
    assert payload["slots"][1]["notes"] == "w/ Guest (02:30)"
    assert payload["slots"][1]["current"] and not payload["slots"][0]["current"]
    assert payload["on_air"] == {"dj": "Boyscout", "until": payload["slots"][1]["end"]}


@pytest.mark.django_db
def test_dj_rollup_attribution():
    DJScheduleSlot.objects.create(start=local(2026, 8, 20, 0), end=local(2026, 8, 20, 2), dj_name="Klee")
    DJScheduleSlot.objects.create(start=local(2026, 8, 20, 2), end=local(2026, 8, 20, 4), dj_name="Boyscout")

    for hour, minute in ((0, 15), (0, 45), (1, 30)):
        log(local(2026, 8, 20, hour, minute), ClientLogEntry.Type.PLAYED_STOPSET)
    log(local(2026, 8, 20, 2, 30), ClientLogEntry.Type.SKIPPED_STOPSET)
    log(local(2026, 8, 20, 3, 0), ClientLogEntry.Type.OVERDUE)
    # Outside any slot: ignored
    log(local(2026, 8, 20, 5, 0), ClientLogEntry.Type.PLAYED_STOPSET)

    rollup = {d["dj"]: d for d in dj_rollup(now=local(2026, 8, 21, 0))}
    assert rollup["Klee"]["played"] == 3 and rollup["Klee"]["skipped"] == 0
    assert rollup["Boyscout"]["played"] == 0
    assert rollup["Boyscout"]["skipped"] == 1 and rollup["Boyscout"]["overdue"] == 1
    # WAIT_INTERVAL default 20min -> compliance is computable, and Boyscout sorts worst-first
    assert config.WAIT_INTERVAL
    djs = [d["dj"] for d in dj_rollup(now=local(2026, 8, 21, 0))]
    assert djs.index("Boyscout") < djs.index("Klee")


@pytest.mark.django_db
def test_schedule_times_ignore_server_timezone(settings):
    import zoneinfo

    settings.TIME_ZONE = "US/Eastern"
    brc = zoneinfo.ZoneInfo("America/Los_Angeles")
    # 00:30 BRC time (03:30 Eastern) must land in the BRC day's first slot
    log(datetime.datetime(2026, 8, 20, 0, 30, tzinfo=brc), ClientLogEntry.Type.PLAYED_STOPSET)

    payload = slots_payload(datetime.date(2026, 8, 20), now=datetime.datetime(2026, 8, 21, 0, tzinfo=brc))
    assert payload["slots"][0]["label"].startswith("00:00")
    assert payload["slots"][0]["played_stopsets"] == 1


@pytest.mark.django_db
def test_current_slot_summary():
    from tomato.slot_stats import current_slot_summary

    DJScheduleSlot.objects.create(start=local(2026, 8, 20, 2), end=local(2026, 8, 20, 4), dj_name="Boyscout")
    DJScheduleSlot.objects.create(start=local(2026, 8, 20, 4), end=local(2026, 8, 20, 6), dj_name="Fireclown")
    log(local(2026, 8, 20, 2, 20), ClientLogEntry.Type.PLAYED_STOPSET)
    log(local(2026, 8, 20, 2, 40), ClientLogEntry.Type.OVERDUE)

    summary = current_slot_summary(now=local(2026, 8, 20, 3))
    assert summary["on_air"]["dj"] == "Boyscout"
    assert summary["next_up"]["dj"] == "Fireclown"
    assert summary["slot"]["played_stopsets"] == 1
    assert summary["slot"]["overdue"] == 1

    # No schedule slot covering now: on_air is None but slot stats still report
    summary = current_slot_summary(now=local(2026, 8, 20, 7))
    assert summary["on_air"] is None and summary["next_up"] is None
    assert "T06:00" in summary["slot"]["start"]


@pytest.mark.django_db
def test_future_slots_not_judged():
    date = datetime.date(2026, 8, 20)
    payload = slots_payload(date, now=local(2026, 8, 20, 1))
    assert payload["slots"][0]["ok"] is not None or payload["slots"][0]["expected_stopsets"] is None
    assert all(s["ok"] is None for s in payload["slots"] if s["future"])
