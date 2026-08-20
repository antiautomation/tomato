from django.contrib import admin, messages
from django.urls import reverse
from django.utils.html import format_html
from django.utils.safestring import mark_safe

from constance import config

from ..admin import admin_site
from ..models import Asset, Rotator
from .models import Submission


class SubmissionAdmin(admin.ModelAdmin):
    list_display = ("name", "created_by", "created_at", "duration", "submit_status", "player", "asset_display")
    list_filter = ("submit_status", "created_at")
    search_fields = ("name", "created_by")
    date_hierarchy = "created_at"
    ordering = ("-created_at",)
    actions = ("approve", "reject")
    readonly_fields = (
        "created_at",
        "created_by",
        "duration",
        "status",
        "submit_status",
        "asset_display",
        "player",
    )
    fieldsets = (
        (None, {"fields": ("name", "player", "created_by", "created_at", "duration", "status")}),
        ("Air dates", {"fields": ("begin", "end")}),
        ("Moderation", {"fields": ("submit_status", "asset_display", "comment")}),
    )

    @admin.display(description="Player")
    def player(self, obj):
        if obj.status == obj.Status.READY:
            return format_html(
                '<audio src="{}" style="height: 45px; width: 450px; max-width: 100%" controlslist="noplaybackrate"'
                ' preload="none" controls />',
                obj.file.url,
            )
        else:
            return mark_safe("<em>Processing...</em>")

    @admin.display(description="Audio asset")
    def asset_display(self, obj):
        if obj.asset_id is None:
            return None
        return format_html(
            '<a href="{}">{}</a>', reverse("admin:tomato_asset_change", args=(obj.asset_id,)), obj.asset
        )

    def get_default_rotator(self):
        rotator_id = config.USER_SUBMIT_DEFAULT_ROTATOR
        return Rotator.objects.filter(id=rotator_id).first() if rotator_id else None

    @admin.action(description="Approve selected user submissions (creates audio assets)", permissions=("change",))
    def approve(self, request, queryset):
        rotator = self.get_default_rotator()
        approved = skipped = 0
        name_collisions = []

        for submission in queryset:
            already_approved = submission.submit_status == Submission.SubmitStatus.APPROVED or submission.asset_id
            if already_approved or submission.status != Submission.Status.READY:
                skipped += 1
                continue

            if Asset.objects.filter(name=submission.name).exists():
                name_collisions.append(submission.name)
                continue

            asset = Asset(
                name=submission.name,
                file=submission.file,
                original_filename=submission.original_filename,
                pre_process_md5sum=submission.pre_process_md5sum,
                md5sum=submission.md5sum,
                filesize=submission.filesize,
                duration=submission.duration,
                status=Asset.Status.READY,
                begin=submission.begin,
                end=submission.end,
                created_by=request.user,
            )
            asset.save()
            if rotator is not None:
                asset.rotators.add(rotator)

            submission.asset = asset
            submission.submit_status = Submission.SubmitStatus.APPROVED
            submission.save()
            approved += 1

        if approved:
            rotator_msg = f' and added to rotator "{rotator.name}"' if rotator is not None else ""
            self.message_user(
                request, f"Approved {approved} user submission(s) -- audio asset(s) created{rotator_msg}.",
                messages.SUCCESS,
            )
        if skipped:
            self.message_user(
                request,
                f"Skipped {skipped} user submission(s) that were already approved or still processing.",
                messages.WARNING,
            )
        if name_collisions:
            self.message_user(
                request,
                "Skipped submission(s) whose name is already taken by an audio asset -- rename them first:"
                f" {', '.join(name_collisions)}.",
                messages.WARNING,
            )

    @admin.action(description="Reject selected user submissions", permissions=("change",))
    def reject(self, request, queryset):
        rejected = skipped = 0
        for submission in queryset:
            if submission.submit_status == Submission.SubmitStatus.APPROVED or submission.asset_id:
                skipped += 1  # Un-approving means dealing with the created asset -- do that by hand
                continue
            if submission.submit_status != Submission.SubmitStatus.REJECTED:
                submission.submit_status = Submission.SubmitStatus.REJECTED
                submission.save()
                rejected += 1

        if rejected:
            self.message_user(request, f"Rejected {rejected} user submission(s).", messages.SUCCESS)
        if skipped:
            self.message_user(
                request,
                f"Skipped {skipped} approved user submission(s). To reject them, delete their audio assets first.",
                messages.WARNING,
            )

    def has_add_permission(self, request):
        return False  # Submissions only come in through the portal

    def has_module_permission(self, request):
        return config.ENABLE_USER_SUBMIT and super().has_module_permission(request)


admin_site.register(Submission, SubmissionAdmin)
