import subprocess

import pytest

from constance import config
from constance.test import override_config

from user_messages.models import Message

from tomato.models import Asset, AssetAlternate, Rotator, User


TOKEN = "sekrit-token"


@pytest.fixture
def mp3_file(tmp_path):
    # A half-second 440Hz sine, so ffprobe detects audio and silence detection passes
    path = tmp_path / "test_submission.mp3"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=0.5", "-b:a", "32k", str(path)],
        check=True,
        capture_output=True,
    )
    return path


@pytest.mark.django_db
def test_submission_form_disabled_by_default(client):
    assert config.ASSET_SUBMISSION_TOKEN == ""
    assert client.get(f"/submit/{TOKEN}/").status_code == 404


@override_config(ASSET_SUBMISSION_TOKEN=TOKEN)
@pytest.mark.django_db
def test_submission_form_wrong_token_404s(client):
    assert client.get("/submit/wrong-token/").status_code == 404


@override_config(ASSET_SUBMISSION_TOKEN=TOKEN)
@pytest.mark.django_db
def test_submission_creates_disabled_asset(client, mp3_file):
    superuser = User.objects.create_superuser(username="admin", password="test-password")
    rotator = Rotator.objects.create(name="Test Rotator")

    assert client.get(f"/submit/{TOKEN}/").status_code == 200

    with open(mp3_file, "rb") as f:
        response = client.post(
            f"/submit/{TOKEN}/",
            {"name": "Larry Harvey", "file": f, "rotator": rotator.id, "notes": "For the 6 o'clock slot"},
        )
    assert response.status_code == 200
    assert response.context["submitted"], response.context["form"].errors

    asset = Asset.objects.get()
    assert not asset.enabled  # Pending review
    assert asset.status == Asset.Status.READY  # Processed synchronously (immediate huey)
    assert "Larry Harvey" in asset.comment
    assert "For the 6 o'clock slot" in asset.comment
    assert list(asset.rotators.all()) == [rotator]
    assert not asset.is_eligible_to_air()
    assert Message.objects.filter(user=superuser, message__icontains="submitted by Larry Harvey").exists()


@override_config(ASSET_SUBMISSION_TOKEN=TOKEN)
@pytest.mark.django_db
def test_submission_rejects_non_audio(client, tmp_path):
    bogus = tmp_path / "not-audio.mp3"
    bogus.write_bytes(b"this is not audio at all")
    with open(bogus, "rb") as f:
        response = client.post(f"/submit/{TOKEN}/", {"name": "Mallory", "file": f})
    assert response.status_code == 200
    assert not response.context["submitted"]
    assert "No audio detected" in str(response.context["form"].errors)
    assert Asset.objects.count() == 0


@pytest.mark.django_db
def test_convert_assets_to_alternates(admin_client):
    target = Asset.objects.create(name="Target", file="prefix/target.mp3", status=Asset.Status.READY)
    source = Asset.objects.create(name="Source", file="prefix/source.mp3", status=Asset.Status.READY)
    source_alt = AssetAlternate.objects.create(
        asset=source, file="prefix/source-alt.mp3", status=AssetAlternate.Status.READY
    )
    pending = Asset.objects.create(name="Pending", file="prefix/pending.mp3", status=Asset.Status.PENDING)

    response = admin_client.post(
        "/tomato/asset/",
        {
            "action": "convert_to_alternates",
            "_selected_action": [source.id, pending.id],
            "alternates_target": target.id,
        },
    )
    assert response.status_code == 302

    # Source and its alternate became the target's alternates, in order; source rows gone
    alternates = list(target.alternates.order_by("id").values_list("file", flat=True))
    assert alternates == ["prefix/source.mp3", "prefix/source-alt.mp3"]
    assert not Asset.objects.filter(id=source.id).exists()
    assert not AssetAlternate.objects.filter(id=source_alt.id).exists()

    # Non-READY assets are skipped and survive
    assert Asset.objects.filter(id=pending.id).exists()


@pytest.mark.django_db
def test_convert_requires_target(admin_client):
    asset = Asset.objects.create(name="Lonely", file="prefix/lonely.mp3", status=Asset.Status.READY)
    admin_client.post(
        "/tomato/asset/",
        {"action": "convert_to_alternates", "_selected_action": [asset.id], "alternates_target": ""},
    )
    assert Asset.objects.filter(id=asset.id).exists()
    assert AssetAlternate.objects.count() == 0
