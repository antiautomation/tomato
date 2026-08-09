import csv
import datetime

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from tomato.models import DJScheduleSlot
from tomato.utils import schedule_timezone


class Command(BaseCommand):
    help = "Import DJ schedule slots from the canonical CSV (see server/schedule/README.md)"

    def add_arguments(self, parser):
        parser.add_argument("csvfile")
        parser.add_argument("--clear", action="store_true", help="Delete all existing schedule slots first")

    def handle(self, *args, **options):
        tz = schedule_timezone()  # CSV times are BRC local, regardless of the server's TIMEZONE
        slots = []
        with open(options["csvfile"], newline="") as f:
            for line, row in enumerate(csv.DictReader(f), start=2):
                try:
                    start = datetime.datetime.fromisoformat(row["start"].strip())
                    end = datetime.datetime.fromisoformat(row["end"].strip())
                    dj = row["dj"].strip()
                except (KeyError, ValueError, AttributeError) as e:
                    raise CommandError(f"Line {line}: bad row {row!r} ({e})")
                if not dj:
                    continue
                if end <= start:
                    raise CommandError(f"Line {line}: end must be after start")
                slots.append(
                    DJScheduleSlot(
                        start=timezone.make_aware(start, tz),
                        end=timezone.make_aware(end, tz),
                        dj_name=dj,
                        notes=(row.get("notes") or "").strip(),
                    )
                )

        slots.sort(key=lambda s: s.start)
        for prev, cur in zip(slots, slots[1:]):
            if cur.start < prev.end:
                raise CommandError(f"Overlapping slots in file: {prev} and {cur}")

        with transaction.atomic():
            if options["clear"]:
                deleted = DJScheduleSlot.objects.count()
                DJScheduleSlot.objects.all().delete()
                if deleted:
                    self.stdout.write(f"Deleted {deleted} existing slot(s)")
            elif slots:
                overlapping = DJScheduleSlot.objects.filter(
                    start__lt=slots[-1].end, end__gt=slots[0].start
                ).first()
                if overlapping:
                    raise CommandError(
                        f"Existing slot {overlapping} overlaps the import range. Use --clear to replace."
                    )
            DJScheduleSlot.objects.bulk_create(slots)

        self.stdout.write(self.style.SUCCESS(f"Imported {len(slots)} schedule slot(s)"))
