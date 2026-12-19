# core/utils/database/guild/giveaway.py

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

import discord
import pymongo
from bson import ObjectId
from pymongo.results import InsertOneResult

from ..base import DatabaseMixin
from ..cache_keys import RedisKeys
from ..models import GiveawayConfig, GiveawayEntry

try:
    MISSING: Any = sentinel("MISSING")
except NameError:
    MISSING = discord.utils.MISSING


class _GuildGiveawayMixin(DatabaseMixin):
    async def __cache_giveaway_config(self, *, guild_id: int, config: GiveawayConfig) -> None:
        key = RedisKeys.GUILD_GIVEAWAY_CONFIG_ENABLED.format(guild_id=guild_id)
        await self.redis_client.set(key, int(config["enabled"]))
        for key, field in (
            (RedisKeys.GUILD_GIVEAWAY_CONFIG_CHANNEL_ID, "giveaway_channel_id"),
            (RedisKeys.GUILD_GIVEAWAY_CONFIG_ROLE_ID, "giveaway_role_id"),
        ):
            value = config[field]
            redis_key = key.format(guild_id=guild_id)
            if value is None:
                await self.redis_client.delete(redis_key)
            else:
                await self.redis_client.set(redis_key, value)

    async def __invalidate_giveaway_config_cache(self, *, guild_id: int) -> None:
        await self.redis_client.delete(
            RedisKeys.GUILD_GIVEAWAY_CONFIG_ENABLED.format(guild_id=guild_id),
            RedisKeys.GUILD_GIVEAWAY_CONFIG_CHANNEL_ID.format(guild_id=guild_id),
            RedisKeys.GUILD_GIVEAWAY_CONFIG_ROLE_ID.format(guild_id=guild_id),
        )

    async def edit_giveaway_config(
        self,
        *,
        guild_id: int,
        enabled: bool = MISSING,
        giveaway_channel_id: int | None = MISSING,
        giveaway_role_id: int | None = MISSING,
    ) -> bool:
        updates = {}
        if enabled is not MISSING:
            updates["giveaway_config.enabled"] = enabled
        if giveaway_channel_id is not MISSING:
            updates["giveaway_config.giveaway_channel_id"] = giveaway_channel_id
        if giveaway_role_id is not MISSING:
            updates["giveaway_config.giveaway_role_id"] = giveaway_role_id

        if not updates:
            return False

        result = await self.guilds_collection.update_one(
            {"_id": guild_id, "giveaway_config": {"$exists": True}},
            {"$set": updates},
        )
        if result.matched_count == 0:
            return False

        await self.__invalidate_giveaway_config_cache(guild_id=guild_id)
        return True

    async def is_giveaway_config_enabled(self, guild_id: int, /) -> bool:
        key = RedisKeys.GUILD_GIVEAWAY_CONFIG_ENABLED.format(guild_id=guild_id)
        value = await self.__get_int(key)
        if value is not None:
            return bool(value)

        config = await self.guilds_collection.find_one(
            {"_id": guild_id, "giveaway_config.enabled": {"$exists": True}},
            {"giveaway_config": 1},
        )
        if config is None:
            return False

        await self.__cache_giveaway_config(guild_id=guild_id, config=config["giveaway_config"])
        return config["giveaway_config"]["enabled"]

    async def get_giveaway_channel_id(self, guild_id: int, /) -> int | None:
        key = RedisKeys.GUILD_GIVEAWAY_CONFIG_CHANNEL_ID.format(guild_id=guild_id)
        value = await self.__get_int(key)
        if value is not None:
            return value

        config = await self.guilds_collection.find_one(
            {
                "_id": guild_id,
                "giveaway_config.giveaway_channel_id": {"$exists": True},
            },
            {"giveaway_config": 1},
        )
        if config is None:
            return None

        await self.__cache_giveaway_config(guild_id=guild_id, config=config["giveaway_config"])
        return config["giveaway_config"]["giveaway_channel_id"]

    async def get_giveaway_role_id(self, guild_id: int, /) -> int | None:
        key = RedisKeys.GUILD_GIVEAWAY_CONFIG_ROLE_ID.format(guild_id=guild_id)
        value = await self.__get_int(key)
        if value is not None:
            return value

        config = await self.guilds_collection.find_one(
            {
                "_id": guild_id,
                "giveaway_config.giveaway_role_id": {"$exists": True},
            },
            {"giveaway_config": 1},
        )
        if config is None:
            return None

        await self.__cache_giveaway_config(guild_id=guild_id, config=config["giveaway_config"])
        return config["giveaway_config"]["giveaway_role_id"]

    async def create_giveaway(
        self,
        *,
        guild_id: int,
        channel_id: int,
        message_id: int,
        host_id: int,
        prize: str,
        winners: int,
        ends_at: datetime,
        entry_mode: Literal["button", "reaction"],
    ) -> InsertOneResult:
        giveaway: GiveawayEntry = {
            "_id": ObjectId(),
            "guild_id": guild_id,
            "channel_id": channel_id,
            "message_id": message_id,
            "host_id": host_id,
            "prize": prize,
            "winners": winners,
            "ends_at": ends_at,
            "entry_mode": entry_mode,
            "entrants": [],
            "ended": False,
            "created_at": datetime.now(UTC),
            "ended_at": None,
            "cancelled": False,
            "winner_ids": [],
        }
        return await self.giveaways_collection.insert_one(giveaway)

    async def get_giveaway(self, giveaway_id: ObjectId, /, *, include_entrants: bool = True) -> GiveawayEntry | None:
        """Fetch one giveaway. Pass ``include_entrants=False`` on hot paths (button clicks) to skip the big array."""
        projection = None if include_entrants else {"entrants": 0}
        return await self.giveaways_collection.find_one({"_id": giveaway_id}, projection)

    async def get_giveaway_by_message(self, *, guild_id: int, message_id: int) -> GiveawayEntry | None:
        return await self.giveaways_collection.find_one({"guild_id": guild_id, "message_id": message_id})

    async def get_giveaways(
        self,
        *,
        guild_id: int | None = None,
        ended: bool | None = None,
        include_entrants: bool = True,
    ) -> list[GiveawayEntry]:
        query: dict[str, object] = {}
        if guild_id is not None:
            query["guild_id"] = guild_id
        if ended is not None:
            query["ended"] = ended
        projection = None if include_entrants else {"entrants": 0}
        return await self.giveaways_collection.find(query, projection).to_list(length=None)

    async def get_running_giveaway_summaries(self, guild_id: int, /) -> list[dict[str, Any]]:
        """Running giveaways of a guild, soonest first, with an ``entry_count`` field instead of the entrants array."""
        pipeline = [
            {"$match": {"guild_id": guild_id, "ended": False}},
            {"$sort": {"ends_at": 1}},
            {"$addFields": {"entry_count": {"$size": {"$ifNull": ["$entrants", []]}}}},
            {"$project": {"entrants": 0, "winner_ids": 0}},
        ]
        cursor = await self.giveaways_collection.aggregate(pipeline)
        return await cursor.to_list(length=None)  # pyright: ignore[reportReturnType]

    async def count_running_giveaways(self, guild_id: int, /) -> int:
        return await self.giveaways_collection.count_documents({"guild_id": guild_id, "ended": False})

    async def add_giveaway_entrant(self, *, giveaway_id: ObjectId, user_id: int) -> bool:
        """Add a user. ``False`` means they were already in (or the giveaway ended)."""
        result = await self.giveaways_collection.update_one(
            {"_id": giveaway_id, "ended": False},
            {"$addToSet": {"entrants": user_id}},
        )
        return result.modified_count > 0

    async def remove_giveaway_entrant(self, *, giveaway_id: ObjectId, user_id: int) -> bool:
        """Remove a user. ``False`` means they were not in (or the giveaway ended)."""
        result = await self.giveaways_collection.update_one(
            {"_id": giveaway_id, "ended": False},
            {"$pull": {"entrants": user_id}},
        )
        return result.modified_count > 0

    async def is_giveaway_entrant(self, giveaway_id: ObjectId, user_id: int, /) -> bool:
        return await self.giveaways_collection.count_documents({"_id": giveaway_id, "entrants": user_id}, limit=1) > 0

    async def count_giveaway_entrants(self, giveaway_id: ObjectId, /) -> int:
        pipeline = [
            {"$match": {"_id": giveaway_id}},
            {
                "$project": {
                    "_id": 0,
                    "count": {"$size": {"$ifNull": ["$entrants", []]}},
                }
            },
        ]
        cursor = await self.giveaways_collection.aggregate(pipeline)
        rows = await cursor.to_list(length=1)
        return rows[0]["count"] if rows else 0  # pyright: ignore[reportGeneralTypeIssues]

    async def get_giveaway_entrants(self, giveaway_id: ObjectId, /, *, skip: int, limit: int) -> list[int]:
        """One page of entrants in join order, sliced by the server so the full array is never transferred."""
        document = await self.giveaways_collection.find_one({"_id": giveaway_id}, {"entrants": {"$slice": [skip, limit]}})
        return list(document["entrants"]) if document else []

    async def set_giveaway_entrants(self, giveaway_id: ObjectId, entrants: list[int], /) -> None:
        await self.giveaways_collection.update_one({"_id": giveaway_id}, {"$set": {"entrants": entrants}})

    async def end_giveaway(self, giveaway_id: ObjectId, /, *, cancelled: bool = False) -> GiveawayEntry | None:
        return await self.giveaways_collection.find_one_and_update(
            {"_id": giveaway_id, "ended": False},
            {
                "$set": {
                    "ended": True,
                    "cancelled": cancelled,
                    "ended_at": datetime.now(UTC),
                }
            },
            return_document=pymongo.ReturnDocument.AFTER,
        )

    async def set_giveaway_winners(self, giveaway_id: ObjectId, winner_ids: list[int], /) -> None:
        await self.giveaways_collection.update_one({"_id": giveaway_id}, {"$set": {"winner_ids": winner_ids}})

    async def __get_int(self, key: str) -> int | None:
        value = await self.redis_client.get(key)
        return int(value) if value is not None else None
