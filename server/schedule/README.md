# DJ schedule

The dashboard's air-slot statistics match client activity against a DJ schedule.
The schedule lives in the database (`DJScheduleSlot`) and gets there one of two
ways:

1. **Hourly Google Sheets sync** (preferred): set `DJ_SCHEDULE_SYNC_URL` in
   admin → Config → Dashboard to the sheet's normal `/edit` URL (it must be
   link-shared, "anyone with the link can view"). The `tasks` process re-fetches
   it at 10 past every hour — and once at startup — replacing the schedule only
   when the sheet actually changed. Failures keep the existing schedule. Set
   `DJ_SCHEDULE_SYNC_SHEET` if the schedule isn't the first tab.
2. **Manual import from a canonical CSV** — the stable interface between
   whatever format the yearly spreadsheet arrives in and the server.

## Canonical CSV format

One row per air slot. Header required. Times are naive ISO `YYYY-MM-DDTHH:MM`
in **BRC local time** (`SCHEDULE_TIMEZONE`, default `America/Los_Angeles`) —
they are interpreted in that timezone no matter what the server's `TIMEZONE` is
set to. Slots may be any length and need not be contiguous.

```csv
start,end,dj,notes
2025-08-22T00:00,2025-08-22T02:00,Klee,
2025-08-23T00:00,2025-08-23T02:00,Kanizzle,w/ Richard Hartnell (00:30); w/ DA (01:30)
```

- `dj` — the primary DJ for the slot (what statistics get attributed to).
- `notes` — free text: guests, co-hosts, half-hour alternations, etc.

## Importing

```bash
./manage.py import_dj_schedule schedule/dj-schedule-2025.csv --clear
```

`--clear` wipes existing slots first (the usual case: reimporting a corrected
sheet). Without it, rows are added on top of what's there; overlapping slots are
rejected.

## Converting next year's spreadsheet

`convert_dj_schedule_xlsx.py` converts a *grid-format* schedule (rows = times at
30-minute granularity, columns = dates, cells = DJ names — the 2025 layout) into
the canonical CSV:

```bash
python3 convert_dj_schedule_xlsx.py "the-spreadsheet.xlsx" --slot-hours 2 -o dj-schedule-2026.csv
```

It collapses consecutive half-hour cells into slots, takes the most frequent
name in a slot as the primary DJ, and folds `w/ ...` cells and mid-slot name
changes into `notes`. If next year's sheet is a different shape, write a new
converter (or convert by hand) — **only the canonical CSV format matters**;
`dj-schedule-2025.csv` in this directory is a full worked example.
