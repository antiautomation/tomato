"""Regression tests for the send-vs-queue decision in notify_api_multiple().

The rules (established by DBNotifyMiddleware/RequestMiddleware + the huey tasks):
- force=True always publishes immediately.
- Outside a request with no explicit block active, publish immediately.
- During a request, buffer on the request; the middleware flushes at the end.
- While block_pending_notify_api_messages() is active, buffer on the thread local.
"""

import json
from types import SimpleNamespace
from unittest import mock

import pytest

from tomato import utils


@pytest.fixture
def published(monkeypatch):
    calls = []
    fake_redis = mock.Mock()
    fake_redis.publish.side_effect = lambda key, payload: calls.append((key, json.loads(payload)))
    monkeypatch.setattr(utils, "get_redis_connection", lambda: fake_redis)
    return calls


@pytest.fixture
def clean_thread_local():
    # The autouse conftest fixture installs a block; these tests manage the
    # thread local themselves, then restore a discard-safe state for teardown.
    request = getattr(utils.tomato_thread_local, "request", None)
    blocked = getattr(utils.tomato_thread_local, "blocked_pending_notify_api_messages_list", None)
    utils.tomato_thread_local.request = None
    utils.tomato_thread_local.blocked_pending_notify_api_messages_list = None
    yield
    utils.tomato_thread_local.request = request
    utils.tomato_thread_local.blocked_pending_notify_api_messages_list = blocked


def test_publishes_immediately_outside_request_and_block(published, clean_thread_local):
    utils.notify_api("db-change")
    assert published == [(utils.REDIS_MESSAGES_PUBSUB_KEY, ["db-change"])]


def test_buffers_on_request_and_does_not_publish(published, clean_thread_local):
    request = SimpleNamespace(_notify_api_messages=[])
    utils.tomato_thread_local.request = request
    utils.notify_api("db-change")
    assert published == []
    assert request._notify_api_messages == ["db-change"]


def test_buffers_while_blocked_then_flushes_once(published, clean_thread_local):
    utils.block_pending_notify_api_messages()
    utils.notify_api("db-change")
    utils.notify_api("db-change")
    utils.notify_api("logout")
    assert published == []
    utils.unblock_and_flush_blocked_pending_notify_api_messages()
    assert len(published) == 1
    _, payload = published[0]
    assert payload == ["db-change", "logout"]  # de-duped, order preserved


def test_force_publishes_even_during_request(published, clean_thread_local):
    request = SimpleNamespace(_notify_api_messages=[])
    utils.tomato_thread_local.request = request
    utils.notify_api("db-change", force=True)
    assert len(published) == 1
    assert request._notify_api_messages == []
