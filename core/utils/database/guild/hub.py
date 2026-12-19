# core/utils/database/guild/hub.py

from __future__ import annotations

from ..base import DatabaseMixin
from ..cache_keys import RedisKeys


class _GuildHubMixin(DatabaseMixin):
    """Guild hub channel and ownership operations."""

    async def get_hub_channel_id(self, *, guild_id: int) -> int | None:
        redis_key = RedisKeys.GUILD_HUB_CHANNEL_ID.format(guild_id=guild_id)

        cached = await self.redis_client.get(redis_key)
        if cached is not None and isinstance(cached, int):
            return cached

        guild_config = await self.guilds_collection.find_one(
            {"_id": guild_id, "hub_channel_id": {"$exists": True, "$ne": None}},
            {"hub_channel_id": 1},
        )
        if guild_config is None:
            return None

        hub_channel_id = guild_config["hub_channel_id"]
        if hub_channel_id is not None:
            await self.redis_client.set(redis_key, hub_channel_id)
        return hub_channel_id

    async def edit_hub_config(self, *, guild_id: int, hub_channel_id: int | None) -> None:
        redis_key = RedisKeys.GUILD_HUB_CHANNEL_ID.format(guild_id=guild_id)

        if hub_channel_id is None:
            await self.redis_client.delete(redis_key)
            await self.guilds_collection.update_one(
                {"_id": guild_id},
                {"$set": {"hub_channel_id": None}},
                upsert=True,
            )
        else:
            await self.guilds_collection.update_one(
                {"_id": guild_id},
                {"$set": {"hub_channel_id": hub_channel_id}},
                upsert=True,
            )
            await self.redis_client.set(redis_key, hub_channel_id)

    async def set_hub_channel_owner_id(self, *, guild_id: int, channel_id: int, owner_id: int) -> None:
        redis_key = RedisKeys.GUILD_HUB_CHANNEL_OWNER.format(guild_id=guild_id, channel_id=channel_id)
        await self.guilds_collection.update_one(
            {"_id": guild_id},
            {"$set": {f"hub_channel_owners.{channel_id}": owner_id}},
            upsert=True,
        )
        await self.redis_client.set(redis_key, owner_id)

    async def get_hub_channel_owner_id(self, *, guild_id: int, channel_id: int) -> int | None:
        redis_key = RedisKeys.GUILD_HUB_CHANNEL_OWNER.format(guild_id=guild_id, channel_id=channel_id)

        cached = await self.redis_client.get(redis_key)
        if cached is not None and isinstance(cached, int):
            return cached

        guild_config = await self.guilds_collection.find_one(
            {
                "_id": guild_id,
                f"hub_channel_owners.{channel_id}": {
                    "$exists": True,
                    "$ne": None,
                },
            },
            {f"hub_channel_owners.{channel_id}": 1},
        )
        if guild_config is None:
            return None

        owner_id = guild_config.get("hub_channel_owners", {}).get(str(channel_id))
        if owner_id is not None:
            await self.redis_client.set(redis_key, owner_id)
        return owner_id

    async def remove_hub_channel_owner_id(self, *, guild_id: int, channel_id: int) -> None:
        redis_key = RedisKeys.GUILD_HUB_CHANNEL_OWNER.format(guild_id=guild_id, channel_id=channel_id)
        await self.guilds_collection.update_one(
            {"_id": guild_id},
            {"$set": {f"hub_channel_owners.{channel_id}": None}},
            upsert=True,
        )
        await self.redis_client.delete(redis_key)
