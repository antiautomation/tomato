"""Hourly DJ schedule sync from a Google Sheet (or any xlsx URL).

Configured via the DJ_SCHEDULE_SYNC_URL constance setting: paste the normal
Google Sheets *edit* URL and the export URL is derived automatically. The sheet
must be link-shared ("anyone with the link can view") since the server fetches
it unauthenticated. An empty setting disables the sync entirely.

The fetched sheet replaces the DJScheduleSlot table only when its contents
actually changed; any fetch or parse failure leaves the existing schedule
untouched.
"""

import datetime
import io
import logging
import re
import urllib.request

from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from constance import config

from .models import DJScheduleSlot
from .schedule_convert import extract_grid, slots_from_grid
from .utils import schedule_timezone

logger = logging.getLogger(__name__)

LAST_SYNC_CACHE_KEY = "dj-schedule-last-sync"
GOOGLE_SHEET_URL_RE = re.compile(r"^https://docs\.google\.com/spreadsheets/d/([\w-]+)")
FETCH_TIMEOUT = 30
MAX_SHEET_BYTES = 20 * 1024 * 1024


def export_url(url):
    """Accept a pasted Google Sheets edit URL (or any direct xlsx URL) and return the fetchable URL."""
    url = url.strip()
    match = GOOGLE_SHEET_URL_RE.match(url)
    if match:
        return f"https://docs.google.com/spreadsheets/d/{match.group(1)}/export?format=xlsx"
    return url


def fetch_and_parse(url, sheet_name=None, shift_days=0):
    """Download the spreadsheet and return sorted, timezone-aware slot tuples."""
    import openpyxl  # deferred: keeps web workers from paying the import when they never sync

    with urllib.request.urlopen(export_url(url), timeout=FETCH_TIMEOUT) as response:
        data = response.read(MAX_SHEET_BYTES)
    workbook = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
    worksheet = workbook[sheet_name] if sheet_name else workbook.worksheets[0]
    dates, times, grid = extract_grid(worksheet)

    tz = schedule_timezone()  # sheet times are BRC local, regardless of the server's TIMEZONE
    shift = datetime.timedelta(days=shift_days)
    slots = [
        (timezone.make_aware(start, tz) + shift, timezone.make_aware(end, tz) + shift, dj, notes)
        for start, end, dj, notes in slots_from_grid(dates, times, grid)
    ]
    slots.sort()
    return slots


def apply_slots(slots):
    """Replace the schedule if it changed. Returns True when the database was updated."""
    existing = list(DJScheduleSlot.objects.order_by("start").values_list("start", "end", "dj_name", "notes"))
    if existing == slots:
        return False
    with transaction.atomic():
        DJScheduleSlot.objects.all().delete()
        DJScheduleSlot.objects.bulk_create(
            DJScheduleSlot(start=start, end=end, dj_name=dj, notes=notes) for start, end, dj, notes in slots
        )
    return True


def sync():
    url = (config.DJ_SCHEDULE_SYNC_URL or "").strip()
    if not url:
        return

    try:
        slots = fetch_and_parse(
            url,
            (config.DJ_SCHEDULE_SYNC_SHEET or "").strip() or None,
            shift_days=config.DJ_SCHEDULE_SYNC_SHIFT_DAYS,
        )
    except Exception:
        logger.exception("DJ schedule sync failed; keeping the existing schedule")
        return
    if not slots:
        logger.warning("DJ schedule sync found no slots in the sheet; keeping the existing schedule")
        return

    changed = apply_slots(slots)
    cache.set(LAST_SYNC_CACHE_KEY, timezone.now(), None)
    logger.info(f"DJ schedule sync: {len(slots)} slots ({'updated' if changed else 'unchanged'})")


def last_synced_at():
    return cache.get(LAST_SYNC_CACHE_KEY)
