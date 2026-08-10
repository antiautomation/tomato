import datetime

import pytest

from django.conf import settings

from tomato.models import Asset, Rotator, Stopset, StopsetRotator, serialize_for_api_sync


@pytest.mark.django_db
def test_serialize_for_api_shape():
    rotator = Rotator.objects.create(name="ADs")
    stopset = Stopset.objects.create(name="Standard")
    StopsetRotator.objects.create(stopset=stopset, rotator=rotator)

    ready = Asset.objects.create(
        name="Ready asset",
        file="assets/ready.mp3",
        status=Asset.Status.READY,
        duration=datetime.timedelta(seconds=30),
        md5sum=b"\x01" * 16,
    )
    ready.rotators.add(rotator)
    Asset.objects.create(name="Archived asset", file="assets/archived.mp3", status=Asset.Status.READY, archived=True)
    Asset.objects.create(name="Pending asset", file="assets/pending.mp3", status=Asset.Status.PENDING)

    data = serialize_for_api_sync(skip_config=True)

    assert [asset["name"] for asset in data["assets"]] == ["Ready asset"]
    assert data["assets"][0]["rotators"] == [rotator.id]
    assert data["assets"][0]["duration"] == 30
    assert data["assets"][0]["url"] == f"{settings.MEDIA_URL}assets/ready.mp3"
    assert [r["name"] for r in data["rotators"]] == ["ADs"]
    assert [s["name"] for s in data["stopsets"]] == ["Standard"]
    assert data["stopsets"][0]["rotators"] == [rotator.id]
    assert "config" not in data


@pytest.mark.django_db
def test_serialize_for_api_config():
    data = serialize_for_api_sync()
    config = data["config"]

    assert config
    # Server-only settings must never be pushed to clients
    assert not set(config) & settings.CONSTANCE_SERVER_ONLY_SETTINGS
    assert isinstance(config["UI_MODES"], list)
    assert isinstance(config["UI_MODE_RESET_TIMES"], list)
    assert isinstance(config["_numeric"], list)
