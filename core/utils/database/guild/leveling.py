# core/utils/database/guild/leveling.py

from __future__ import annotations

from typing import Any

import discord
from pymongo import UpdateOne

from ..base import DatabaseMixin
from ..cache_keys import RedisKeys

GUILD_LEVELING_KEY_PARTS = 3

try:
    MISSING: Any = sentinel("MISSING")
except NameError:
    MISSING = discord.utils.MISSING


class _GuildLevelingMixin(DatabaseMixin):
    async def __invalidate_leveling_config_cache(self, *, guild_id: int) -> None:
        await self.redis_client.delete(
            RedisKeys.GUILD_LEVELING_CONFIG_ENABLED.format(guild_id=guild_id),
            RedisKeys.GUILD_LEVELING_CONFIG_CHANNEL_ID.format(guild_id=guild_id),
            RedisKeys.GUILD_LEVELING_CONFIG_LEVEL_ROLES.format(guild_id=guild_id),
        )

    async def edit_leveling_config(
        self,
        *,
        guild_id: int,
        enabled: bool = MISSING,
        channel_id: int | None = MISSING,
    ) -> bool:
        updates = {}
        if enabled is not MISSING:
            updates["leveling_config.enabled"] = enabled
        if channel_id is not MISSING:
            updates["leveling_config.channel_id"] = channel_id
        if not updates:
            return False
        result = await self.guilds_collection.update_one(
            {"_id": guild_id, "leveling_config": {"$exists": True}},
            {"$set": updates},
        )
        if result.matched_count == 0:
            return False

        await self.__invalidate_leveling_config_cache(guild_id=guild_id)
        return True

    async def is_leveling_enabled(self, guild_id: int, /) -> bool:
        enabled_key = RedisKeys.GUILD_LEVELING_CONFIG_ENABLED.format(guild_id=guild_id)
        enabled_value = await self.redis_client.get(enabled_key)
        if enabled_value is not None:
            return bool(int(enabled_value))

        guild_config = await self.guilds_collection.find_one(
            {"_id": guild_id, "leveling_config.enabled": {"$exists": True}},
            {"leveling_config.enabled": 1},
        )
        if guild_config is None or "leveling_config" not in guild_config:
            return False

        enabled = guild_config["leveling_config"].get("enabled", False)
        await self.redis_client.set(enabled_key, int(enabled))
        return enabled

    async def get_leveling_channel_id(self, guild_id: int, /) -> int | None:
        key = RedisKeys.GUILD_LEVELING_CONFIG_CHANNEL_ID.format(guild_id=guild_id)
        cached_channel_id = await self.redis_client.get(key)
        if cached_channel_id is not None:
            return int(cached_channel_id)

        guild_config = await self.guilds_collection.find_one(
            {"_id": guild_id, "leveling_config.channel_id": {"$exists": True}},
            {"leveling_config.channel_id": 1},
        )
        if guild_config is None or "leveling_config" not in guild_config:
            return None

        channel_id = guild_config["leveling_config"]["channel_id"]
        if channel_id is not None:
            await self.redis_client.set(key, str(channel_id))

        return channel_id

    async def set_level_role(self, *, guild_id: int, level: int, role_id: int) -> None:
        await self.guilds_collection.update_one(
            {"_id": guild_id},
            {"$set": {f"leveling_config.level_roles.{level}": role_id}},
            upsert=True,
        )
        roles_key = RedisKeys.GUILD_LEVELING_CONFIG_LEVEL_ROLES.format(guild_id=guild_id)
        await self.redis_client.hset(roles_key, str(level), str(role_id))

    async def remove_level_role(self, *, guild_id: int, level: int) -> None:
        await self.guilds_collection.update_one(
            {"_id": guild_id},
            {"$unset": {f"leveling_config.level_roles.{level}": ""}},
        )
        roles_key = RedisKeys.GUILD_LEVELING_CONFIG_LEVEL_ROLES.format(guild_id=guild_id)
        await self.redis_client.hdel(roles_key, str(level))

    async def get_level_roles(self, guild_id: int, /) -> dict[int, int]:
        """Return every configured reward as ``{level: role_id}``, sorted by level."""
        guild_config = await self.guilds_collection.find_one({"_id": guild_id}, {"leveling_config.level_roles": 1})
        level_roles = ((guild_config or {}).get("leveling_config") or {}).get("level_roles") or {}
        return dict(sorted((int(level), int(role_id)) for level, role_id in level_roles.items() if role_id))

    async def get_level_role(self, *, guild_id: int, level: int) -> int | None:
        roles_key = RedisKeys.GUILD_LEVELING_CONFIG_LEVEL_ROLES.format(guild_id=guild_id)
        role_id = await self.redis_client.hget(roles_key, str(level))
        if role_id is not None:
            return int(role_id)

        guild_config = await self.guilds_collection.find_one(
            {
                "_id": guild_id,
                f"leveling_config.level_roles.{level}": {
                    "$exists": True,
                    "$ne": None,
                },
            },
            {f"leveling_config.level_roles.{level}": 1},
        )
        if guild_config is None or "leveling_config" not in guild_config:
            return None

        level_roles = guild_config["leveling_config"].get("level_roles", {})
        role_id = level_roles.get(str(level), 0)
        if role_id:
            await self.redis_client.hset(roles_key, str(level), str(role_id))
        return role_id

    async def increase_user_xp(self, *, guild_id: int, user_id: int, xp: int) -> None:
        key = RedisKeys.GUILD_LEVELING_DATA.format(guild_id=guild_id)
        await self.redis_client.hincrby(key, str(user_id), xp)

    async def flush_leveling_data(self, guild_id: int, /) -> int:
        """Persist accumulated Redis XP in one MongoDB bulk operation."""
        active_key = RedisKeys.GUILD_LEVELING_DATA.format(guild_id=guild_id)
        pending_key = f"{active_key}:pending"

        if not await self.redis_client.exists(pending_key):
            if not await self.redis_client.exists(active_key):
                return 0
            await self.redis_client.rename(active_key, pending_key)

        data = await self.redis_client.hgetall(pending_key)
        if not data:
            await self.redis_client.delete(pending_key)
            return 0

        operations = [
            UpdateOne(
                {"_id": guild_id},
                {"$inc": {f"leveling_data.{user_id}": int(xp)}},
                upsert=True,
            )
            for user_id, xp in data.items()
        ]
        await self.guilds_collection.bulk_write(operations, ordered=False)
        await self.redis_client.delete(pending_key)
        return len(operations)

    async def flush_all_leveling_data(self) -> int:
        """Persist accumulated XP for every guild with a Redis leveling hash."""
        guild_ids: set[int] = set()
        async for key in self.redis_client.scan_iter(match="guild:*:leveling_data*"):
            parts = key.split(":")
            if len(parts) >= GUILD_LEVELING_KEY_PARTS and parts[0] == "guild" and parts[2] == "leveling_data":
                guild_ids.add(int(parts[1]))

        flushed_users = 0
        for guild_id in guild_ids:
            flushed_users += await self.flush_leveling_data(guild_id)
        return flushed_users

    async def get_user_xp(self, *, guild_id: int, user_id: int) -> int | None:
        key = RedisKeys.GUILD_LEVELING_DATA.format(guild_id=guild_id)
        pending_key = f"{key}:pending"

        guild_config = await self.guilds_collection.find_one({"_id": guild_id}, {f"leveling_data.{user_id}": 1})
        user_xp = (guild_config or {}).get("leveling_data", {}).get(str(user_id), 0)
        active_delta = await self.redis_client.hget(key, str(user_id))
        pending_delta = await self.redis_client.hget(pending_key, str(user_id))
        total_xp = user_xp + int(active_delta or 0) + int(pending_delta or 0)
        if guild_config is None and not active_delta and not pending_delta:
            return None
        return total_xp

    async def predict_user_rank(self, *, guild_id: int, user_id: int) -> int | None:
        """Predict the rank of a user based on their current XP and the XP of other users in the guild."""
        user_xp = await self.get_user_xp(guild_id=guild_id, user_id=user_id)
        if user_xp is None:
            return None

        key = RedisKeys.GUILD_LEVELING_DATA.format(guild_id=guild_id)
        pending_key = f"{key}:pending"

        # Get all users' XP from MongoDB
        guild_config = await self.guilds_collection.find_one(
            {"_id": guild_id, "leveling_data": {"$exists": True}},
            {"leveling_data": 1},
        )
        leveling_data = guild_config.get("leveling_data", {}) if guild_config else {}

        # Include Redis data
        redis_data = await self.redis_client.hgetall(key)
        pending_data = await self.redis_client.hgetall(pending_key)

        # Combine all XP data
        combined_xp = {}
        for uid, xp in leveling_data.items():
            combined_xp[int(uid)] = int(xp)
        for uid, xp in redis_data.items():
            combined_xp[int(uid)] = combined_xp.get(int(uid), 0) + int(xp)
        for uid, xp in pending_data.items():
            combined_xp[int(uid)] = combined_xp.get(int(uid), 0) + int(xp)

        # Sort users by XP in descending order and determine rank
        sorted_users = sorted(combined_xp.items(), key=lambda item: item[1], reverse=True)
        for rank, (uid, _) in enumerate(sorted_users, start=1):
            if uid == user_id:
                return rank
        return None
