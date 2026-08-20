import datetime

import pytest

from django.utils import timezone

from captcha.models import CaptchaStore
from constance.test import override_config

from tomato.models import Asset, Rotator, User
from tomato.submit.admin import SubmissionAdmin
from tomato.submit.forms import SubmissionForm
from tomato.submit.models import Submission


SUBMITTER = "submitter@example.com"


@pytest.fixture
def moderator(db):
    return User.objects.create_superuser(username="moderator", password="password")


@pytest.fixture
def submission(db):
    return Submission.objects.create(
        name="My Ad",
        file="a/my-ad.mp3",
        original_filename="my-ad.mp3",
        duration=datetime.timedelta(seconds=30),
        status=Submission.Status.READY,
        created_by=SUBMITTER,
    )


@pytest.fixture
def submission_admin(monkeypatch):
    admin_messages = []
    monkeypatch.setattr(
        SubmissionAdmin, "message_user", lambda self, request, message, *args, **kwargs: admin_messages.append(message)
    )
    from tomato.admin import admin_site

    model_admin = SubmissionAdmin(Submission, admin_site)
    model_admin.test_messages = admin_messages
    return model_admin


@pytest.fixture
def admin_request(rf, moderator):
    request = rf.post("/")
    request.user = moderator
    return request


# --- Moderation actions ---


@pytest.mark.django_db
def test_approve_creates_asset_in_default_rotator(submission_admin, admin_request, submission, moderator):
    rotator = Rotator.objects.create(name="User submissions")
    with override_config(USER_SUBMIT_DEFAULT_ROTATOR=str(rotator.id)):
        submission_admin.approve(admin_request, Submission.objects.all())

    submission.refresh_from_db()
    assert submission.submit_status == Submission.SubmitStatus.APPROVED
    asset = submission.asset
    assert asset is not None
    assert asset.name == submission.name
    assert asset.file.name == submission.file.name
    assert asset.duration == submission.duration
    assert asset.status == Asset.Status.READY
    assert asset.created_by == moderator
    assert list(asset.rotators.all()) == [rotator]


@pytest.mark.django_db
def test_approve_is_idempotent(submission_admin, admin_request, submission):
    submission_admin.approve(admin_request, Submission.objects.all())
    submission_admin.approve(admin_request, Submission.objects.all())
    assert Asset.objects.count() == 1


@pytest.mark.django_db
def test_approve_skips_processing_and_name_collisions(submission_admin, admin_request, submission, db):
    Asset.objects.create(name="Taken", file="a/taken.mp3", status=Asset.Status.READY)
    submission.name = "Taken"
    submission.save()
    still_processing = Submission.objects.create(
        name="Processing", file="a/processing.mp3", status=Submission.Status.PENDING, created_by=SUBMITTER
    )

    submission_admin.approve(admin_request, Submission.objects.all())

    submission.refresh_from_db()
    still_processing.refresh_from_db()
    assert submission.submit_status == Submission.SubmitStatus.PENDING  # skipped: name taken
    assert still_processing.submit_status == Submission.SubmitStatus.PENDING  # skipped: not processed yet
    assert Asset.objects.count() == 1  # only the pre-existing one


@pytest.mark.django_db
def test_reject_marks_rejected_but_skips_approved(submission_admin, admin_request, submission):
    approved = Submission.objects.create(
        name="Already approved",
        file="a/approved.mp3",
        status=Submission.Status.READY,
        submit_status=Submission.SubmitStatus.APPROVED,
        created_by=SUBMITTER,
    )
    submission_admin.reject(admin_request, Submission.objects.all())

    submission.refresh_from_db()
    approved.refresh_from_db()
    assert submission.submit_status == Submission.SubmitStatus.REJECTED
    assert approved.submit_status == Submission.SubmitStatus.APPROVED


# --- Portal views ---


def portal_login(client, email=SUBMITTER):
    session = client.session
    session["logged_in_email"] = email
    session.save()


@pytest.mark.django_db
def test_portal_404s_when_disabled(client):
    assert client.get("/submissions/").status_code == 404


@pytest.mark.django_db
def test_landing_lists_only_own_submissions(client, submission):
    Submission.objects.create(name="Not mine", file="a/other.mp3", created_by="other@example.com")
    with override_config(ENABLE_USER_SUBMIT=True):
        portal_login(client)
        response = client.get("/submissions/")
    assert response.status_code == 200
    assert list(response.context["SUBMISSIONS"]) == [submission]
    content = response.content.decode()
    assert "My Ad" in content and "Not mine" not in content


@pytest.mark.django_db
def test_create_requires_portal_login(client):
    with override_config(ENABLE_USER_SUBMIT=True):
        response = client.get("/submissions/create/")
    assert response.status_code == 302
    assert response.url == "/submissions/login/"


@pytest.mark.django_db
def test_create_blocked_when_submissions_inactive(client):
    with override_config(ENABLE_USER_SUBMIT=True, USER_SUBMIT_ACTIVE=False):
        portal_login(client)
        response = client.get("/submissions/create/")
    assert response.status_code == 302
    assert response.url == "/submissions/"


@pytest.mark.django_db
def test_login_without_email_verification_starts_session(client):
    key = CaptchaStore.generate_key()
    answer = CaptchaStore.objects.get(hashkey=key).response
    with override_config(ENABLE_USER_SUBMIT=True):
        response = client.post("/submissions/login/", {"email": SUBMITTER, "captcha_0": key, "captcha_1": answer})
    assert response.status_code == 302
    assert client.session["logged_in_email"] == SUBMITTER


@pytest.mark.django_db
def test_logout_clears_session(client):
    with override_config(ENABLE_USER_SUBMIT=True):
        portal_login(client)
        response = client.get("/submissions/logout/")
    assert response.status_code == 302
    assert "logged_in_email" not in client.session


# --- Submission form date bounds ---


@pytest.mark.django_db
def test_form_enforces_configured_air_date_window():
    window_start = timezone.now() + datetime.timedelta(days=1)
    window_end = timezone.now() + datetime.timedelta(days=30)
    with override_config(
        ENABLE_USER_SUBMIT=True,
        USER_SUBMIT_START=window_start,
        USER_SUBMIT_START_REQUIRED=True,
        USER_SUBMIT_END=window_end,
        USER_SUBMIT_END_REQUIRED=False,
    ):
        form = SubmissionForm(data={"name": "My Ad"})
        assert form.fields["begin"].required and not form.fields["end"].required

        too_early = window_start - datetime.timedelta(days=1)
        too_late = window_end + datetime.timedelta(days=1)
        form = SubmissionForm(data={
            "name": "My Ad",
            "begin": timezone.localtime(too_early).strftime("%Y-%m-%dT%H:%M"),
            "end": timezone.localtime(too_late).strftime("%Y-%m-%dT%H:%M"),
        })
        assert not form.is_valid()
        assert any("can't be earlier" in e for e in form.errors["begin"])
        assert any("can't be later" in e for e in form.errors["end"])


@pytest.mark.django_db
def test_form_rejects_inverted_dates():
    begin = timezone.now() + datetime.timedelta(days=2)
    end = timezone.now() + datetime.timedelta(days=1)
    form = SubmissionForm(data={
        "name": "My Ad",
        "begin": timezone.localtime(begin).strftime("%Y-%m-%dT%H:%M"),
        "end": timezone.localtime(end).strftime("%Y-%m-%dT%H:%M"),
    })
    assert not form.is_valid()
    assert any("must come after" in e for e in form.errors["end"])


# --- Processing failures ---


@pytest.mark.django_db
def test_processing_failure_rejects_submission_instead_of_deleting(submission, settings):
    from pathlib import Path

    from tomato.tasks import process_asset

    path = Path(settings.MEDIA_ROOT) / submission.file.name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("this is not audio")

    process_asset.call_local(submission)

    submission.refresh_from_db()  # Still exists -- an asset would have been deleted
    assert submission.submit_status == Submission.SubmitStatus.REJECTED
    assert "does not appear to contain any audio" in submission.comment
