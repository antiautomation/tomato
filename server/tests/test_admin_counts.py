import datetime

import pytest

from django.utils import timezone

from tomato.admin.base import NumAssetsMixin
from tomato.models import Asset, Rotator, Stopset, StopsetRotator


@pytest.fixture
def rotator_with_assets():
    rotator = Rotator.objects.create(name="ADs")
    yesterday = timezone.now() - datetime.timedelta(days=1)
    assets = [
        Asset.objects.create(name="Eligible", file="a/eligible.mp3", status=Asset.Status.READY),
        Asset.objects.create(name="Disabled", file="a/disabled.mp3", status=Asset.Status.READY, enabled=False),
        Asset.objects.create(name="Expired", file="a/expired.mp3", status=Asset.Status.READY, end=yesterday),
        Asset.objects.create(name="Pending", file="a/pending.mp3", status=Asset.Status.PENDING),
        Asset.objects.create(name="Archived", file="a/archived.mp3", status=Asset.Status.READY, archived=True),
    ]
    for asset in assets:
        asset.rotators.add(rotator)
    # An asset in no rotator, which must not be counted
    Asset.objects.create(name="Unrelated", file="a/unrelated.mp3", status=Asset.Status.READY)
    return rotator


def fallback_counts(rotator):
    # The original per-row queries from NumAssetsMixin.num_assets
    assets = Asset.objects.filter(rotators=rotator.id)
    active = assets.filter(archived=False)
    return {
        "_num_assets": active.count(),
        "_num_assets_eligible": active.eligible_to_air().count(),
        "_num_assets_archived": assets.filter(archived=True).count(),
    }


@pytest.mark.django_db
def test_rotator_asset_count_annotations_match_fallback(rotator_with_assets):
    annotated = Rotator.objects.annotate(**NumAssetsMixin.asset_count_annotations("assets")).get(
        id=rotator_with_assets.id
    )
    expected = fallback_counts(rotator_with_assets)

    assert annotated._num_assets == expected["_num_assets"] == 4
    assert annotated._num_assets_eligible == expected["_num_assets_eligible"] == 1
    assert annotated._num_assets_archived == expected["_num_assets_archived"] == 1


@pytest.mark.django_db
def test_stopset_asset_count_annotations_match_fallback(rotator_with_assets):
    stopset = Stopset.objects.create(name="Standard")
    # The same rotator twice: distinct=True must prevent double-counting
    StopsetRotator.objects.create(stopset=stopset, rotator=rotator_with_assets)
    StopsetRotator.objects.create(stopset=stopset, rotator=rotator_with_assets)

    annotated = Stopset.objects.annotate(**NumAssetsMixin.asset_count_annotations("rotators__assets")).get(
        id=stopset.id
    )
    expected = fallback_counts(rotator_with_assets)

    assert annotated._num_assets == expected["_num_assets"]
    assert annotated._num_assets_eligible == expected["_num_assets_eligible"]
    assert annotated._num_assets_archived == expected["_num_assets_archived"]
