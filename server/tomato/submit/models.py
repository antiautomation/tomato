from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from tomato.models.asset import NAME_MAX_LENGTH, Asset, SubmissionAndAssetBase
from tomato.models.base import BeginEndMixin


class Submission(BeginEndMixin, SubmissionAndAssetBase):
    class SubmitStatus(models.IntegerChoices):
        PENDING = 0, "Pending review"
        APPROVED = 1, "Approved"
        REJECTED = 2, "Rejected"

    created_at = models.DateTimeField("created at", default=timezone.localtime, db_index=True)
    created_by = models.EmailField("created by", db_index=True, help_text="Email address of the submitter.")
    name = models.CharField(
        "name",
        max_length=NAME_MAX_LENGTH,
        unique=True,
        help_text="The name of this audio, exactly as it will appear in Tomato if it's approved.",
    )
    submit_status = models.SmallIntegerField(
        "review status",
        choices=SubmitStatus.choices,
        default=SubmitStatus.PENDING,
        db_index=True,
        help_text="Whether a moderator has approved this submission for playout.",
    )
    asset = models.ForeignKey(
        Asset,
        verbose_name="audio asset",
        null=True,
        blank=True,
        default=None,
        on_delete=models.SET_NULL,
        related_name="submissions",
        help_text="The audio asset that was created when this submission was approved.",
    )

    def full_clean(self, *args, **kwargs):
        if Asset.objects.exclude(id=self.asset_id).filter(name=self.name).exists():
            raise ValidationError(
                {"name": "An audio file already exists in our system with that name. Please choose another."}
            )
        super().full_clean(*args, **kwargs)

    @property
    def display_status(self):
        # What a submitter sees on the portal: processing state first, then moderation state
        if self.submit_status == self.SubmitStatus.PENDING and self.status != self.Status.READY:
            return "Processing"
        return self.get_submit_status_display()

    @property
    def display_status_css(self):
        return {
            self.SubmitStatus.PENDING: "info",
            self.SubmitStatus.APPROVED: "success",
            self.SubmitStatus.REJECTED: "error",
        }[self.submit_status]

    def __str__(self):
        return self.name

    class Meta:
        db_table = "submissions"
        verbose_name = "user submission"
        ordering = ("-created_at",)


Submission._meta.get_field("begin").help_text = (
    "Optionally, the earliest date and time you'd like this audio to start airing."
)
Submission._meta.get_field("end").help_text = "Optionally, the date and time after which this audio should stop airing."
