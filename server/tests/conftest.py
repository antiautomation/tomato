import pytest

from tomato import utils


@pytest.fixture(autouse=True)
def block_notify_api_messages():
    # Buffer db-change notifications so model saves never attempt a real redis publish
    utils.block_pending_notify_api_messages()
    yield
    # Discard rather than unblock-and-flush -- flushing would publish to redis
    utils.tomato_thread_local.blocked_pending_notify_api_messages_list = None
