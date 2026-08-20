import random
import re

from django import forms
from django.core.cache import cache
from django.utils import formats, timezone

from captcha.fields import CaptchaField
from constance import config
from django_file_form.forms import FileFormMixin, UploadedFileField

from ..models import Rotator
from ..tasks import process_asset
from .constants import SUBMIT_LOGIN_CAPTCHA_MAX_LENGTH, SUBMIT_LOGIN_CAPTCHA_MIN_LENGTH
from .models import Submission


class RotatorPickerField(forms.ChoiceField):
    def __init__(self, required=False, *args, **kwargs):
        choices = [("", "No default selected")]
        choices.extend(Rotator.objects.order_by("name").values_list("pk", "name"))
        super().__init__(choices=choices, required=required, *args, **kwargs)


class AlwaysClearableConstanceFileInput(forms.ClearableFileInput):
    template_name = "submit/admin/widgets/always_clearable_file_input.html"


LETTERS_ONLY_RE = re.compile(rf"^[a-z]{{{SUBMIT_LOGIN_CAPTCHA_MIN_LENGTH},{SUBMIT_LOGIN_CAPTCHA_MAX_LENGTH}}}$")
DICT_WORDS_PATH = "/usr/share/dict/words"  # Provided by wamerican-small in the docker image
FALLBACK_WORDS = ("tomato", "radio", "audio", "studio", "signal", "stereo", "record", "singer", "speaker", "antenna")
WORDS_CACHE_KEY = "tomato:words:cache"


def captcha_challenge():
    words = cache.get(WORDS_CACHE_KEY)
    if words is None:
        try:
            with open(DICT_WORDS_PATH, "r") as f:
                words = [w.strip() for w in f if LETTERS_ONLY_RE.match(w)]
        except OSError:
            words = []
        if not words:  # No system dictionary (eg CI or a dev machine)
            words = [word for word in FALLBACK_WORDS if LETTERS_ONLY_RE.match(word)]
        cache.set(WORDS_CACHE_KEY, words, timeout=60 * 60)
    word = random.choice(words).strip().upper()
    return (word, word)


class LoginForm(forms.Form):
    email = forms.EmailField(
        label="Email Address",
        help_text="Enter your email address to login.",
        widget=forms.TextInput(attrs={"placeholder": "user@example.com"}),
    )
    captcha = CaptchaField(
        label="CAPTCHA Test",
        help_text="Enter the word exactly as you see below. If you can't make it out, click refresh for a new word.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        if getattr(config, "USER_SUBMIT_LOGIN_VIA_EMAIL", False):
            self.fields["email"].help_text += " You will be sent an email to confirm it"


DATETIME_LOCAL_INPUT_FORMATS = ["%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"]


def _format_bound(dt):
    return formats.date_format(timezone.localtime(dt), "SHORT_DATETIME_FORMAT")


class SubmissionForm(FileFormMixin, forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields["file"].label = "Audio file"
        self.fields["file"].help_text = "The audio you'd like to submit. Most common audio formats are accepted."

        # USER_SUBMIT_START/END constrain the submitter's begin/end air dates, and
        # USER_SUBMIT_START/END_REQUIRED force a choice (only meaningful with a bound set)
        for field_name, config_prefix in (("begin", "USER_SUBMIT_START"), ("end", "USER_SUBMIT_END")):
            bound = getattr(config, config_prefix) or None
            if bound is not None and timezone.is_naive(bound):
                bound = timezone.make_aware(bound)
            setattr(self, f"{field_name}_bound", bound)

            field = self.fields[field_name]
            field.required = bound is not None and getattr(config, f"{config_prefix}_REQUIRED")
            field.widget = forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M")
            field.input_formats = DATETIME_LOCAL_INPUT_FORMATS

    def clean_begin(self):
        begin = self.cleaned_data.get("begin")
        if begin and self.begin_bound and begin < self.begin_bound:
            raise forms.ValidationError(f"The begin air date can't be earlier than {_format_bound(self.begin_bound)}.")
        return begin

    def clean_end(self):
        end = self.cleaned_data.get("end")
        if end and self.end_bound and end > self.end_bound:
            raise forms.ValidationError(f"The end air date can't be later than {_format_bound(self.end_bound)}.")
        return end

    def clean(self):
        cleaned_data = super().clean()
        begin, end = cleaned_data.get("begin"), cleaned_data.get("end")
        if begin and end and begin >= end:
            self.add_error("end", "The end air date must come after the begin air date.")
        return cleaned_data

    def save(self, *args, **kwargs):
        submission = super().save(*args, **kwargs)
        process_asset(submission)  # Enqueues a huey task
        return submission

    class Meta:
        model = Submission
        fields = ("name", "file", "begin", "end")
        field_classes = {
            "file": UploadedFileField,
        }
