from django import forms
from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.uploadhandler import TemporaryFileUploadHandler
from django.http import Http404, HttpResponse, HttpResponseForbidden, HttpResponseRedirect, JsonResponse
from django.http.request import split_domain_port
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.views.decorators.csrf import csrf_exempt, csrf_protect
from django.views.decorators.http import require_POST

from constance import config
from user_messages import api as user_messages_api
from user_messages.models import Message

from .models import Asset, Rotator, User, serialize_for_api_sync
from .tasks import process_asset


def server_logs(request):
    if not settings.SERVER_LOGS_VIEWER:
        raise Http404("The server logs viewer is not available in this deployment.")
    if request.user.is_superuser:
        if settings.DEBUG and not request.is_secure():
            domain, _ = split_domain_port(request.get_host())
            return HttpResponseRedirect(f"http://{domain}:{settings.DEBUG_LOGS_PORT}/server_logs/")
        else:
            return HttpResponse(headers={"X-Accel-Redirect": f"/_internal{request.get_full_path()}"})
    else:
        return HttpResponseForbidden()


@require_POST
def dismiss_message(request):
    if not request.user.is_authenticated:
        return HttpResponseForbidden()

    message = get_object_or_404(Message, user=request.user, id=request.POST.get("id"))
    message.delivered_at = timezone.now()
    message.save()

    return HttpResponse(status=204)  # No content


def debug_json(request):
    if request.user.is_superuser:
        return JsonResponse(serialize_for_api_sync(include_archived=bool(request.GET.get("include_archived"))))
    else:
        return HttpResponseForbidden()


SUBMISSIONS_PER_HOUR_PER_IP = 10


class AssetSubmissionForm(forms.Form):
    name = forms.CharField(label="Your name", max_length=100)
    file = forms.FileField(label="Audio file")
    rotator = forms.ModelChoiceField(
        Rotator.objects.all(), required=False, label="Rotator (optional)", empty_label="--- I'm not sure ---"
    )
    notes = forms.CharField(
        label="Notes (optional)", required=False, max_length=1024, widget=forms.Textarea(attrs={"rows": 3})
    )


@csrf_exempt
def asset_submission(request, token):
    # Force disk-backed uploads so audio validation (ffprobe) can inspect the file
    # pre-save. csrf_exempt + csrf_protect inner view is the documented dance for
    # swapping upload handlers before the POST body gets parsed.
    request.upload_handlers = [TemporaryFileUploadHandler(request)]
    return _asset_submission(request, token)


@csrf_protect
def _asset_submission(request, token):
    expected = config.ASSET_SUBMISSION_TOKEN.strip()
    if not expected or not constant_time_compare(token, expected):
        raise Http404

    submitted = False
    form = AssetSubmissionForm()

    if request.method == "POST":
        ip = request.META.get("REMOTE_ADDR") or "unknown"
        rate_key = f"asset-submission:{ip}"
        form = AssetSubmissionForm(request.POST, request.FILES)
        if cache.get(rate_key, 0) >= SUBMISSIONS_PER_HOUR_PER_IP:
            form.add_error(None, "Too many submissions from your network. Please try again later.")
        elif form.is_valid():
            submitter = form.cleaned_data["name"].strip()
            notes = form.cleaned_data["notes"].strip()
            comment = f"Submitted via public form by {submitter} (IP: {ip})"
            if notes:
                comment += f"\nNotes: {notes}"
            asset = Asset(file=form.cleaned_data["file"], enabled=False, comment=comment)
            try:
                asset.full_clean(exclude={"original_filename", "name"})
            except ValidationError as error:
                for message in error.messages:
                    form.add_error("file", message)
            else:
                asset.save()
                rotator = form.cleaned_data["rotator"]
                if rotator is not None:
                    asset.rotators.add(rotator)
                process_asset(asset)
                cache.add(rate_key, 0, timeout=60 * 60)
                try:
                    cache.incr(rate_key)
                except ValueError:  # Key expired between add() and incr()
                    pass
                for superuser in User.objects.filter(is_superuser=True, is_active=True):
                    user_messages_api.info(
                        superuser,
                        f'New audio asset "{asset.filename}" submitted by {submitter} via the public submission'
                        " form. It will remain disabled until reviewed and enabled.",
                    )
                submitted = True
                form = AssetSubmissionForm()

    return render(
        request,
        "submit.html",
        {"form": form, "submitted": submitted, "station_name": config.STATION_NAME},
    )
