"""Parse a grid-format DJ schedule worksheet into slots.

Pure functions, no Django imports: shared by the offline converter CLI
(server/schedule/convert_dj_schedule_xlsx.py) and the hourly sync task.

Expected sheet layout (the 2025/2026 "DJ-Manager-Schedule" shape):
  - a header row whose cells are datetimes (one column per broadcast date)
  - below it, rows whose first cell is a time-of-day at 30-minute granularity,
    with DJ names in the date columns
  - anything after the time grid (staff tables, notes) is ignored

Cells starting with "w/" are guest annotations, folded into the slot's notes.
"""

import datetime
import re
from collections import Counter


def parse_time(value):
    """Time cells are usually datetime.time, but not always ('NOON  12:00:00')."""
    if isinstance(value, datetime.time):
        return value
    if isinstance(value, str):
        match = re.search(r"\b(\d{1,2}):(\d{2})(?::\d{2})?\b", value)
        if match:
            hour, minute = int(match.group(1)), int(match.group(2))
            if hour < 24 and minute < 60:
                return datetime.time(hour, minute)
    return None


def extract_grid(ws):
    rows = list(ws.iter_rows(values_only=True))
    date_row_idx, dates = None, {}
    for i, row in enumerate(rows):
        found = {col: v for col, v in enumerate(row) if isinstance(v, datetime.datetime)}
        if len(found) >= 3:  # first row with several date cells is the header
            date_row_idx, dates = i, found
            break
    if date_row_idx is None:
        raise ValueError("No date header row found -- is this a grid-format schedule?")

    grid = {}  # (date_col, time) -> name
    times = []
    for row in rows[date_row_idx + 1:]:
        if isinstance(row[0], datetime.datetime):  # a second date header ends the grid
            break
        t = parse_time(row[0])
        if t is None:
            if times:  # non-time row after the grid started: grid is over
                break
            continue
        times.append(t)
        for col in dates:
            name = row[col]
            if isinstance(name, str) and name.strip():
                grid[(col, t)] = name.strip()
    return dates, times, grid


def slots_from_grid(dates, times, grid, slot_hours=2, anchor_minutes=0):
    slot_len = slot_hours * 60
    for col, date in sorted(dates.items(), key=lambda kv: kv[1]):
        day = date.date()
        by_slot = {}
        for t in times:
            minutes = t.hour * 60 + t.minute
            slot_index = (minutes - anchor_minutes) % (24 * 60) // slot_len
            name = grid.get((col, t))
            if name:
                by_slot.setdefault(slot_index, []).append((t, name))
        for slot_index, entries in sorted(by_slot.items()):
            start_minutes = (anchor_minutes + slot_index * slot_len) % (24 * 60)
            start = datetime.datetime.combine(day, datetime.time(start_minutes // 60, start_minutes % 60))
            # A grid time before the anchor belongs to a slot that started the previous day
            if entries[0][0].hour * 60 + entries[0][0].minute < anchor_minutes:
                start -= datetime.timedelta(days=1)
            end = start + datetime.timedelta(minutes=slot_len)

            main = [n for _, n in entries if not n.lower().startswith("w/")]
            if not main:
                continue
            dj = Counter(main).most_common(1)[0][0]
            notes = "; ".join(f"{n} ({t:%H:%M})" for t, n in entries if n != dj)
            yield start, end, dj, notes
