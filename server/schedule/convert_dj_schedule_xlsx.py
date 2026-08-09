#!/usr/bin/env python3
"""Convert a grid-format DJ schedule spreadsheet into the canonical schedule CSV.

Thin CLI wrapper around tomato.schedule_convert (also used by the server's
hourly Google Sheets sync) -- see that module for the expected sheet layout.
Runs standalone: no Django settings needed.
"""

import argparse
import csv
import datetime
import sys
from pathlib import Path

import openpyxl

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tomato.schedule_convert import extract_grid, slots_from_grid  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("xlsx")
    parser.add_argument("-o", "--output", default="dj-schedule.csv")
    parser.add_argument("--slot-hours", type=int, default=2)
    parser.add_argument("--anchor", default="00:00", help="Time of day the slot grid starts at (HH:MM)")
    parser.add_argument("--sheet", default=None, help="Worksheet name (default: first sheet)")
    args = parser.parse_args()

    anchor = datetime.datetime.strptime(args.anchor, "%H:%M")
    wb = openpyxl.load_workbook(args.xlsx, data_only=True)
    ws = wb[args.sheet] if args.sheet else wb.worksheets[0]
    dates, times, grid = extract_grid(ws)

    count = 0
    with open(args.output, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["start", "end", "dj", "notes"])
        for start, end, dj, notes in slots_from_grid(
            dates, times, grid, args.slot_hours, anchor.hour * 60 + anchor.minute
        ):
            writer.writerow([start.strftime("%Y-%m-%dT%H:%M"), end.strftime("%Y-%m-%dT%H:%M"), dj, notes])
            count += 1
    print(f"Wrote {count} slots ({len(dates)} dates) to {args.output}")


if __name__ == "__main__":
    main()
