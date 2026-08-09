from django.db import models
from django.utils import timezone

from ..utils import schedule_timezone
from .base import NAME_MAX_LENGTH


class DJScheduleSlot(models.Model):
    """One scheduled air slot: who is meant to be on the air between start and end.

    Rows are imported from the yearly schedule spreadsheet via the
    `import_dj_schedule` management command (see server/schedule/README.md for the
    canonical CSV format). Times are stored aware, interpreted in the server's
    local timezone on import.
    """

    start = models.DateTimeField(db_index=True)
    end = models.DateTimeField()
    dj_name = models.CharField("DJ name", max_length=NAME_MAX_LENGTH)
    notes = models.CharField(max_length=255, blank=True)

    def __str__(self):
        local = timezone.localtime(self.start, schedule_timezone())
        return f"{self.dj_name} @ {local:%Y-%m-%d %H:%M}"

    class Meta:
        verbose_name = "DJ schedule slot"
        db_table = "dj_schedule"
        ordering = ("start",)
        constraints = [
            models.CheckConstraint(condition=models.Q(end__gt=models.F("start")), name="dj_schedule_end_after_start"),
        ]
