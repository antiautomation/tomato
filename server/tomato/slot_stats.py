"""Air-slot statistics for the dashboard.

Buckets client log activity into two-hour air slots (anchored at a configurable
start time), matches slots against the imported DJ schedule, and rolls stopset
compliance up per DJ so managers can see who is and isn't running stop sets.
All bucketing and display happens in SCHEDULE_TIMEZONE (BRC time), regardless
of the server's configured TIMEZONE -- that's how the schedule is written.
"""

import datetime
import re
from bisect import bisect_right
from collections import defaultdict

from django.db.models import Avg, Q
from django.utils import timezone

from constance import config

from .models import Asset, ClientLogEntry, DJScheduleSlot, Rotator, Stopset
from .utils import schedule_timezone

SLOT_LENGTH = datetime.timedelta(hours=2)
STOPSET_TYPES = (
    ClientLogEntry.Type.PLAYED_STOPSET,
    ClientLogEntry.Type.SKIPPED_STOPSET,
    ClientLogEntry.Type.OVERDUE,
)


def slot_anchor():
    """Minutes past local midnight the slot grid starts at, from config (default 0)."""
    match = re.match(r"^(\d{1,2}):(\d{2})$", (config.DASHBOARD_SLOT_START_TIME or "").strip())
    if match:
        hour, minute = int(match.group(1)), int(match.group(2))
        if hour < 24 and minute < 60:
            return hour * 60 + minute
    return 0


def _average_stopset_length():
    """Rough mean playtime of currently-airing stop sets, in seconds (0 if unknowable)."""
    now = timezone.now()
    airing_assets = (
        Q(assets__archived=False, assets__status=Asset.Status.READY, assets__enabled=True)
        & (Q(assets__begin__isnull=True) | Q(assets__begin__lte=now))
        & (Q(assets__end__isnull=True) | Q(assets__end__gte=now))
    )
    rotator_avg = {
        r["id"]: (r["avg_duration"] or datetime.timedelta(0)).total_seconds()
        for r in Rotator.objects.filter(enabled=True).annotate(
            avg_duration=Avg("assets__duration", filter=airing_assets)
        ).values("id", "avg_duration")
    }
    lengths = [
        length
        for stopset in Stopset.objects.filter(enabled=True).prefetch_related("stopsetrotator_set")
        if (length := sum(rotator_avg.get(sr.rotator_id, 0) for sr in stopset.stopsetrotator_set.all()))
    ]
    return sum(lengths) / len(lengths) if lengths else 0


def expected_stopsets(slot_seconds):
    """How many stop sets should play in a slot, given the configured cadence (None if no cadence)."""
    wait = config.WAIT_INTERVAL
    if not wait:
        return None
    cadence = wait if config.WAIT_INTERVAL_SUBTRACTS_FROM_STOPSET_PLAYTIME else wait + _average_stopset_length()
    return max(1, round(slot_seconds / cadence))


def _local_day_start(local_date):
    midnight = datetime.datetime.combine(local_date, datetime.time(0, 0))
    return timezone.make_aware(midnight, schedule_timezone()) + datetime.timedelta(minutes=slot_anchor())


def _schedule_for(start, end):
    return list(DJScheduleSlot.objects.filter(start__lt=end, end__gt=start))


def _best_schedule_match(schedule, start, end):
    """Schedule slot with the largest overlap of [start, end), or None."""
    best, best_overlap = None, datetime.timedelta(0)
    for slot in schedule:
        overlap = min(end, slot.end) - max(start, slot.start)
        if overlap > best_overlap:
            best, best_overlap = slot, overlap
    return best


def slots_payload(local_date, now=None):
    """The dashboard's slot grid for one local day (which starts at the anchor time)."""
    now = now or timezone.now()
    day_start = _local_day_start(local_date)
    day_end = day_start + datetime.timedelta(days=1)

    counts = defaultdict(lambda: defaultdict(int))
    entries = ClientLogEntry.objects.filter(created_at__gte=day_start, created_at__lt=day_end)
    for created_at, entry_type in entries.values_list("created_at", "type"):
        counts[int((created_at - day_start) // SLOT_LENGTH)][entry_type] += 1

    schedule = _schedule_for(day_start, day_end)
    expected = expected_stopsets(SLOT_LENGTH.total_seconds())

    tz = schedule_timezone()
    slots = []
    for i in range(int(datetime.timedelta(days=1) / SLOT_LENGTH)):
        start, end = day_start + i * SLOT_LENGTH, day_start + (i + 1) * SLOT_LENGTH
        matched = _best_schedule_match(schedule, start, end)
        c = counts[i]
        played = c[ClientLogEntry.Type.PLAYED_STOPSET]
        slots.append(
            {
                "start": timezone.localtime(start, tz).isoformat(timespec="minutes"),
                "end": timezone.localtime(end, tz).isoformat(timespec="minutes"),
                "label": f"{timezone.localtime(start, tz):%H:%M}–{timezone.localtime(end, tz):%H:%M}",
                "dj": matched.dj_name if matched else None,
                "notes": matched.notes if matched else "",
                "current": start <= now < end,
                "future": start > now,
                "played_stopsets": played,
                "skipped_stopsets": c[ClientLogEntry.Type.SKIPPED_STOPSET],
                "overdue": c[ClientLogEntry.Type.OVERDUE],
                "played_assets": c[ClientLogEntry.Type.PLAYED_ASSET],
                "expected_stopsets": expected,
                # Compliance only judged on finished or in-progress slots
                "ok": None if start > now or expected is None else played >= round(expected * min(
                    1, (now - start) / SLOT_LENGTH)),
            }
        )
    return {
        "date": local_date.isoformat(),
        "prev_date": (local_date - datetime.timedelta(days=1)).isoformat(),
        "next_date": (local_date + datetime.timedelta(days=1)).isoformat(),
        "slots": slots,
        "on_air": next(({"dj": s["dj"], "until": s["end"]} for s in slots if s["current"] and s["dj"]), None),
    }


def current_slot_summary(now=None):
    """Compact on-air payload broadcast to desktop clients: who's on, who's next, this slot's numbers."""
    now = now or timezone.now()
    tz = schedule_timezone()
    current = DJScheduleSlot.objects.filter(start__lte=now, end__gt=now).first()
    next_slot = DJScheduleSlot.objects.filter(start__gt=now).order_by("start").first()

    day_start = _local_day_start(timezone.localdate(now, tz))
    if day_start > now:  # an anchor later than now's time of day means the slot day began yesterday
        day_start -= datetime.timedelta(days=1)
    index = int((now - day_start) // SLOT_LENGTH)
    slot_start = day_start + index * SLOT_LENGTH
    slot_end = slot_start + SLOT_LENGTH

    counts = defaultdict(int)
    entries = ClientLogEntry.objects.filter(created_at__gte=slot_start, created_at__lt=slot_end)
    for entry_type in entries.values_list("type", flat=True):
        counts[entry_type] += 1

    return {
        "on_air": {"dj": current.dj_name, "until": timezone.localtime(current.end, tz).isoformat(timespec="minutes")}
        if current
        else None,
        "next_up": {
            "dj": next_slot.dj_name,
            "at": timezone.localtime(next_slot.start, tz).isoformat(timespec="minutes"),
        }
        if next_slot
        else None,
        "slot": {
            "start": timezone.localtime(slot_start, tz).isoformat(timespec="minutes"),
            "end": timezone.localtime(slot_end, tz).isoformat(timespec="minutes"),
            "played_stopsets": counts[ClientLogEntry.Type.PLAYED_STOPSET],
            "skipped_stopsets": counts[ClientLogEntry.Type.SKIPPED_STOPSET],
            "overdue": counts[ClientLogEntry.Type.OVERDUE],
            "expected_stopsets": expected_stopsets(SLOT_LENGTH.total_seconds()),
        },
    }


def dj_rollup(now=None):
    """Per-DJ stopset compliance across the entire imported schedule, worst offenders first."""
    now = now or timezone.now()
    schedule = list(DJScheduleSlot.objects.order_by("start"))
    if not schedule:
        return []

    starts = [slot.start for slot in schedule]
    entries = ClientLogEntry.objects.filter(
        type__in=STOPSET_TYPES, created_at__gte=schedule[0].start, created_at__lt=schedule[-1].end
    )
    per_slot = defaultdict(lambda: defaultdict(int))
    for created_at, entry_type in entries.values_list("created_at", "type"):
        index = bisect_right(starts, created_at) - 1
        if index >= 0 and created_at < schedule[index].end:
            per_slot[index][entry_type] += 1

    djs = {}
    for index, slot in enumerate(schedule):
        if slot.start > now:  # only judge slots that have started
            continue
        c = per_slot[index]
        dj = djs.setdefault(
            slot.dj_name, {"dj": slot.dj_name, "slots": 0, "played": 0, "skipped": 0, "overdue": 0, "expected": 0}
        )
        slot_seconds = (min(slot.end, now) - slot.start).total_seconds()
        expected = expected_stopsets(slot_seconds)
        dj["slots"] += 1
        dj["played"] += c[ClientLogEntry.Type.PLAYED_STOPSET]
        dj["skipped"] += c[ClientLogEntry.Type.SKIPPED_STOPSET]
        dj["overdue"] += c[ClientLogEntry.Type.OVERDUE]
        dj["expected"] += expected or 0

    result = list(djs.values())
    for dj in result:
        dj["compliance"] = None if not dj["expected"] else round(100 * dj["played"] / dj["expected"])
    result.sort(key=lambda d: (d["compliance"] is None, d["compliance"], d["dj"]))
    return result
