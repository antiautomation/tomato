import json
import logging

import redis.asyncio as redis

from django.conf import settings

from tomato.constants import REDIS_MESSAGES_PUBSUB_KEY

from .base import MessagesBase
from .connections import admins, users
from .schemas import ServerMessageTypes
from .utils import task


logger = logging.getLogger(__name__)
DB_QUEUE_DEDUPE_TIMEOUT = 0.2
MAX_MESSAGES_PER_DEDUPE_BATCH = 50


class ServerMessages(MessagesBase):
    Types = ServerMessageTypes

    async def process_db_change(self, message):
        force = message.get("force", False)
        logger.debug(f"Got DB change message {force=}")
        await users.broadcast_data_change(force=force)

    async def process_logout(self, message):
        admin_only = message.get("admin_only", False)
        user_ids = message["user_ids"]
        logger.info(f"Got logout for user {user_ids=}{' (admin only)' if admin_only else ''}")
        for user_id in user_ids:
            if not admin_only:
                await users.disconnect_user(user_id)
            await admins.disconnect_user(user_id)

    @task
    async def consume_redis_notifications(self):
        conn = redis.Redis.from_url(settings.REDIS_URL)

        async with conn.pubsub() as pubsub:
            await pubsub.subscribe(REDIS_MESSAGES_PUBSUB_KEY)
            logger.info(f"Subscribed to redis pubsubs key {REDIS_MESSAGES_PUBSUB_KEY!r}")

            while True:
                redis_message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
                if redis_message is None:
                    continue

                # Coalesce bursts of db-change messages (eg a bulk upload completing across many
                # huey workers) into a single re-serialization + broadcast: keep draining until a
                # DB_QUEUE_DEDUPE_TIMEOUT quiet gap, then process one combined db-change. Other
                # message types are processed immediately as they arrive.
                pending_db_change_force = None
                num_messages = 0
                while redis_message is not None:
                    for notification in json.loads(redis_message["data"]):
                        if isinstance(notification, str):
                            message_type, message = notification, None
                        else:
                            message_type, message = notification

                        logger.debug(f"Got redis notification: {message_type}: ({message=!r}")
                        if message_type == ServerMessageTypes.DB_CHANGE:
                            force = (message or {}).get("force", False)
                            pending_db_change_force = bool(pending_db_change_force) or force
                        else:
                            await self.process(message_type, message or {})

                    num_messages += 1
                    if num_messages >= MAX_MESSAGES_PER_DEDUPE_BATCH:
                        # Don't starve on a continuous stream -- flush now, the outer loop
                        # picks up whatever is still queued
                        break
                    redis_message = await pubsub.get_message(
                        ignore_subscribe_messages=True, timeout=DB_QUEUE_DEDUPE_TIMEOUT
                    )

                if pending_db_change_force is not None:
                    await self.process(ServerMessageTypes.DB_CHANGE, {"force": pending_db_change_force})


server_messages = ServerMessages()
