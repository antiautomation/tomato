from asgiref.sync import async_to_sync
import pytest

from api.connections import users
from api.utils import TomatoAuthError
from tomato.constants import PROTOCOL_VERSION
from tomato.models import User


class FakeWebsocket:
    cookies = {}


def make_greeting(**overrides):
    return {
        "username": "dj",
        "password": "topsecret",
        "tomato": "radio-automation",
        "protocol_version": PROTOCOL_VERSION,
        "admin_mode": False,
        "method": "text",
        **overrides,
    }


@pytest.mark.django_db
def test_authorize_success():
    user = User.objects.create_user(username="dj", password="topsecret")
    connection = async_to_sync(users.authorize)(make_greeting(), FakeWebsocket())
    assert connection.user == user


@pytest.mark.django_db
def test_authorize_rejects_bad_password():
    User.objects.create_user(username="dj", password="topsecret")
    with pytest.raises(TomatoAuthError) as excinfo:
        async_to_sync(users.authorize)(make_greeting(password="wrong"), FakeWebsocket())
    assert excinfo.value.field == "userpass"
    assert excinfo.value.should_sleep


@pytest.mark.django_db
def test_authorize_rejects_inactive_user():
    User.objects.create_user(username="dj", password="topsecret", is_active=False)
    with pytest.raises(TomatoAuthError):
        async_to_sync(users.authorize)(make_greeting(), FakeWebsocket())


@pytest.mark.django_db
def test_authorize_rejects_protocol_mismatch():
    with pytest.raises(TomatoAuthError, match="upgrade"):
        async_to_sync(users.authorize)(make_greeting(protocol_version=PROTOCOL_VERSION - 1), FakeWebsocket())
    with pytest.raises(TomatoAuthError, match="downgrade"):
        async_to_sync(users.authorize)(make_greeting(protocol_version=PROTOCOL_VERSION + 1), FakeWebsocket())
