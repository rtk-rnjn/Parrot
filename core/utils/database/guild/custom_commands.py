from __future__ import annotations

import re
from typing import Any

import discord
from pymongo import ReturnDocument

from ..base import DatabaseMixin
from ..cache_keys import RedisKeys
from ..models import CustomCommand

_DB_KEY = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_DB_MAX_VALUE_LENGTH = 2000

# Error circuit breaker
ERROR_STREAK_LIMIT = 5  # consecutive failures needed to trip...
ERROR_STREAK_MIN_USERS = 3  # ...if they came from at least this many distinct users
ERROR_STREAK_HARD_LIMIT = 25  # ...or this many from anyone (covers rarely-used commands)
ERROR_STREAK_TTL = 24 * 60 * 60  # old errors stop counting after a day without activity

_CLEARED_ERROR_STATE: dict[str, Any] = {
    "forced_disabled": False,
    "forced_disabled_at": None,
    "last_error": None,
    "last_error_at": None,
}

MISSING: Any = discord.utils.MISSING


def _db_hash_key(guild_id: int) -> str:
    return RedisKeys.GUILD_CUSTOM_COMMAND_DB.format(guild_id=guild_id)


def _streak_keys(guild_id: int, command_name: str) -> tuple[str, str]:
    return (
        RedisKeys.GUILD_CUSTOM_COMMAND_ERROR_STREAK.format(guild_id=guild_id, command_name=command_name),
        RedisKeys.GUILD_CUSTOM_COMMAND_ERROR_STREAK_USERS.format(guild_id=guild_id, command_name=command_name),
    )


def _validate_db_key(key: str) -> str:
    if not _DB_KEY.match(key):
        msg = "database keys may only contain letters, numbers, '_' and '-' (max 64 characters)"
        raise ValueError(msg)
    return key


class _GuildCustomCommandsMixin(DatabaseMixin):
    """Persistence and cache operations for guild custom commands."""

    async def __cache_custom_command(self, guild_id: int, command: CustomCommand) -> None:
        await self.redis_client.set(
            RedisKeys.GUILD_CUSTOM_COMMAND_RESPONSE.format(guild_id=guild_id, command_name=command["name"]),
            command["response"],
        )
        if command.get("ignored_roles"):
            await self.redis_client.sadd(
                RedisKeys.GUILD_CUSTOM_COMMAND_IGNORED_ROLES.format(guild_id=guild_id, command_name=command["name"]),
                *command["ignored_roles"],
            )
        if command.get("ignored_channels"):
            await self.redis_client.sadd(
                RedisKeys.GUILD_CUSTOM_COMMAND_IGNORED_CHANNELS.format(guild_id=guild_id, command_name=command["name"]),
                *command["ignored_channels"],
            )
        await self.redis_client.set(
            RedisKeys.GUILD_CUSTOM_COMMAND_ENABLED.format(guild_id=guild_id, command_name=command["name"]),
            int(command["enabled"]),
        )
        await self.redis_client.set(
            RedisKeys.GUILD_CUSTOM_COMMAND_REQUIRE_PREFIX.format(guild_id=guild_id, command_name=command["name"]),
            int(command.get("require_prefix", True)),
        )
        await self.redis_client.sadd(
            RedisKeys.GUILD_CUSTOM_COMMAND_NAMES.format(guild_id=guild_id),
            command["name"],
        )

        created_at = command.get("created_at")
        if created_at:
            await self.redis_client.set(
                RedisKeys.GUILD_CUSTOM_COMMAND_CREATED_AT.format(guild_id=guild_id, command_name=command["name"]),
                int(created_at.timestamp()),
            )

        updated_at = command.get("updated_at")
        if updated_at:
            await self.redis_client.set(
                RedisKeys.GUILD_CUSTOM_COMMAND_UPDATED_AT.format(guild_id=guild_id, command_name=command["name"]),
                int(updated_at.timestamp()),
            )

        await self.redis_client.set(
            RedisKeys.GUILD_CUSTOM_COMMAND_FORCED_DISABLED.format(guild_id=guild_id, command_name=command["name"]),
            int(bool(command.get("forced_disabled"))),
        )

        successful_uses = command.get("successful_uses")
        if successful_uses is not None:
            await self.redis_client.set(
                RedisKeys.GUILD_CUSTOM_COMMAND_SUCCESSFUL_USES.format(guild_id=guild_id, command_name=command["name"]),
                successful_uses,
            )

        error_uses = command.get("error_uses")
        if error_uses is not None:
            await self.redis_client.set(
                RedisKeys.GUILD_CUSTOM_COMMAND_ERROR_USES.format(guild_id=guild_id, command_name=command["name"]),
                error_uses,
            )

    async def __invalidate_custom_command_cache(self, guild_id: int, command_name: str) -> None:
        per_command_keys = (
            RedisKeys.GUILD_CUSTOM_COMMAND_RESPONSE,
            RedisKeys.GUILD_CUSTOM_COMMAND_IGNORED_ROLES,
            RedisKeys.GUILD_CUSTOM_COMMAND_IGNORED_CHANNELS,
            RedisKeys.GUILD_CUSTOM_COMMAND_ENABLED,
            RedisKeys.GUILD_CUSTOM_COMMAND_REQUIRE_PREFIX,
            RedisKeys.GUILD_CUSTOM_COMMAND_CREATED_AT,
            RedisKeys.GUILD_CUSTOM_COMMAND_UPDATED_AT,
            RedisKeys.GUILD_CUSTOM_COMMAND_FORCED_DISABLED,
            RedisKeys.GUILD_CUSTOM_COMMAND_SUCCESSFUL_USES,
            RedisKeys.GUILD_CUSTOM_COMMAND_ERROR_USES,
        )
        await self.redis_client.delete(
            *(key.format(guild_id=guild_id, command_name=command_name) for key in per_command_keys),
            *_streak_keys(guild_id, command_name),
        )
        await self.redis_client.srem(RedisKeys.GUILD_CUSTOM_COMMAND_NAMES.format(guild_id=guild_id), command_name)

    async def add_custom_command(
        self,
        *,
        guild_id: int,
        name: str,
        response: str,
        ignored_roles: list[int] | None = None,
        ignored_channels: list[int] | None = None,
        require_prefix: bool = True,
    ) -> bool:
        now = discord.utils.utcnow()
        result = await self.custom_commands_collection.update_one(
            {"guild_id": guild_id, "name": name},
            {
                "$setOnInsert": {
                    "response": response,
                    "ignored_roles": ignored_roles or [],
                    "ignored_channels": ignored_channels or [],
                    "enabled": True,
                    "require_prefix": require_prefix,
                    "created_at": now,
                    "updated_at": now,
                    "forced_disabled": False,
                    "forced_disabled_at": None,
                    "last_error": None,
                    "last_error_at": None,
                    "successful_uses": 0,
                    "error_uses": 0,
                }
            },
            upsert=True,
        )
        return result.upserted_id is not None

    async def edit_custom_command(  # noqa: PLR0912
        self,
        *,
        guild_id: int,
        name: str,
        response: str = MISSING,
        ignored_roles: list[int] = MISSING,
        ignored_channels: list[int] = MISSING,
        enabled: bool = MISSING,
        require_prefix: bool = MISSING,
        forced_disabled: bool = MISSING,
        successful_uses: int = MISSING,
        error_uses: int = MISSING,
    ) -> bool:
        payload: dict[str, Any] = {}
        if response is not MISSING:
            payload["response"] = response
        if ignored_roles is not MISSING:
            payload["ignored_roles"] = ignored_roles
        if ignored_channels is not MISSING:
            payload["ignored_channels"] = ignored_channels
        if enabled is not MISSING:
            payload["enabled"] = enabled
        if require_prefix is not MISSING:
            payload["require_prefix"] = require_prefix
        if forced_disabled is not MISSING:
            if forced_disabled:
                payload["forced_disabled"] = True
                payload["forced_disabled_at"] = discord.utils.utcnow()
            else:
                payload |= _CLEARED_ERROR_STATE
        if successful_uses is not MISSING:
            payload["successful_uses"] = successful_uses
        if error_uses is not MISSING:
            payload["error_uses"] = error_uses

        if payload:
            payload["updated_at"] = discord.utils.utcnow()

        before = await self.custom_commands_collection.find_one_and_update(
            {"guild_id": guild_id, "name": name},
            {"$set": payload},
            projection={"response": 1},
        )
        if before is None:
            return False

        # Only a *changed* template lifts an automatic disable. Re-saving the same text (for example when
        # editing only the ignored channels) keeps it disabled. The filter on `response` makes sure a breaker
        # trip that raced with this edit can't be wiped for a template that is still the new one.
        if response is not MISSING and forced_disabled is MISSING and before["response"] != response:
            await self.custom_commands_collection.update_one(
                {"guild_id": guild_id, "name": name, "response": response},
                {"$set": _CLEARED_ERROR_STATE},
            )

        await self.__invalidate_custom_command_cache(guild_id, name)
        return True

    async def get_custom_command_successful_uses(self, *, guild_id: int, name: str) -> int | None:
        cached = await self.redis_client.get(RedisKeys.GUILD_CUSTOM_COMMAND_SUCCESSFUL_USES.format(guild_id=guild_id, command_name=name))
        if cached is not None:
            return int(cached)

        command = await self.custom_commands_collection.find_one({"guild_id": guild_id, "name": name}, {"successful_uses": 1})
        if command is None:
            return None

        successful_uses = command.get("successful_uses")
        if successful_uses is not None:
            await self.redis_client.set(
                RedisKeys.GUILD_CUSTOM_COMMAND_SUCCESSFUL_USES.format(guild_id=guild_id, command_name=name),
                successful_uses,
            )
        return successful_uses

    async def get_custom_command_error_uses(self, *, guild_id: int, name: str) -> int | None:
        cached = await self.redis_client.get(RedisKeys.GUILD_CUSTOM_COMMAND_ERROR_USES.format(guild_id=guild_id, command_name=name))
        if cached is not None:
            return int(cached)

        command = await self.custom_commands_collection.find_one({"guild_id": guild_id, "name": name}, {"error_uses": 1})
        if command is None:
            return None

        error_uses = command.get("error_uses")
        if error_uses is not None:
            await self.redis_client.set(
                RedisKeys.GUILD_CUSTOM_COMMAND_ERROR_USES.format(guild_id=guild_id, command_name=name),
                error_uses,
            )
        return error_uses

    async def increment_custom_command_successful_uses(self, *, guild_id: int, name: str) -> None:
        await self.custom_commands_collection.update_one(
            {"guild_id": guild_id, "name": name, "successful_uses": None},
            {"$set": {"successful_uses": 0}},
        )
        await self.custom_commands_collection.update_one({"guild_id": guild_id, "name": name}, {"$inc": {"successful_uses": 1}})
        await self.redis_client.incr(RedisKeys.GUILD_CUSTOM_COMMAND_SUCCESSFUL_USES.format(guild_id=guild_id, command_name=name))

    async def increment_custom_command_error_uses(self, *, guild_id: int, name: str) -> None:
        await self.custom_commands_collection.update_one(
            {"guild_id": guild_id, "name": name, "error_uses": None},
            {"$set": {"error_uses": 0}},
        )
        await self.custom_commands_collection.update_one({"guild_id": guild_id, "name": name}, {"$inc": {"error_uses": 1}})
        await self.redis_client.incr(RedisKeys.GUILD_CUSTOM_COMMAND_ERROR_USES.format(guild_id=guild_id, command_name=name))

    async def is_custom_command_forced_disabled(self, *, guild_id: int, name: str) -> bool | None:
        cached = await self.redis_client.get(RedisKeys.GUILD_CUSTOM_COMMAND_FORCED_DISABLED.format(guild_id=guild_id, command_name=name))
        if cached is not None:
            return bool(int(cached))

        command = await self.custom_commands_collection.find_one({"guild_id": guild_id, "name": name}, {"forced_disabled": 1})
        if command is None:
            return None

        forced_disabled = bool(command.get("forced_disabled"))
        await self.redis_client.set(
            RedisKeys.GUILD_CUSTOM_COMMAND_FORCED_DISABLED.format(guild_id=guild_id, command_name=name),
            int(forced_disabled),
        )
        return forced_disabled

    async def record_custom_command_success(self, *, guild_id: int, name: str) -> None:
        """Reset the consecutive-error streak after a successful run (one Redis DEL, no Mongo write)."""
        await self.redis_client.delete(*_streak_keys(guild_id, name))

    async def record_custom_command_error(
        self,
        *,
        guild_id: int,
        name: str,
        response: str,
        user_id: int,
        reason: str,
        static: bool = False,
    ) -> bool:
        tripped = static
        if not static:
            streak_key, users_key = _streak_keys(guild_id, name)
            streak = await self.redis_client.incr(streak_key)
            await self.redis_client.sadd(users_key, user_id)
            await self.redis_client.expire(streak_key, ERROR_STREAK_TTL)
            await self.redis_client.expire(users_key, ERROR_STREAK_TTL)
            users = await self.redis_client.scard(users_key)
            tripped = streak >= ERROR_STREAK_HARD_LIMIT or (streak >= ERROR_STREAK_LIMIT and users >= ERROR_STREAK_MIN_USERS)

        now = discord.utils.utcnow()
        changes: dict[str, Any] = {"last_error": reason[:300], "last_error_at": now}
        if tripped:
            changes |= {"forced_disabled": True, "forced_disabled_at": now}

        await self.custom_commands_collection.update_one(
            {"guild_id": guild_id, "name": name, "error_uses": None},
            {"$set": {"error_uses": 0}},
        )
        result = await self.custom_commands_collection.update_one(
            {"guild_id": guild_id, "name": name, "response": response, "forced_disabled": {"$ne": True}},
            {"$set": changes, "$inc": {"error_uses": 1}},
        )
        if result.matched_count == 0:
            return False  # edited, deleted or already disabled in the meantime

        await self.redis_client.delete(RedisKeys.GUILD_CUSTOM_COMMAND_ERROR_USES.format(guild_id=guild_id, command_name=name))
        if tripped:
            await self.redis_client.set(
                RedisKeys.GUILD_CUSTOM_COMMAND_FORCED_DISABLED.format(guild_id=guild_id, command_name=name),
                1,
            )
        return tripped

    async def delete_custom_command(self, *, guild_id: int, name: str) -> bool:
        result = await self.custom_commands_collection.delete_one({"guild_id": guild_id, "name": name})
        if result.deleted_count == 0:
            return False

        await self.__invalidate_custom_command_cache(guild_id, name)
        return True

    async def rename_custom_command(self, *, guild_id: int, old_name: str, new_name: str) -> bool:
        result = await self.custom_commands_collection.update_one(
            {"guild_id": guild_id, "name": old_name},
            {"$set": {"name": new_name}},
        )
        if result.matched_count == 0:
            return False

        await self.__invalidate_custom_command_cache(guild_id, old_name)
        return True

    async def get_custom_commands(self, guild_id: int, /) -> list[CustomCommand]:
        return await self.custom_commands_collection.find({"guild_id": guild_id}).to_list(length=None)

    async def get_custom_command(self, *, guild_id: int, name: str) -> CustomCommand | None:
        command = await self.custom_commands_collection.find_one({"guild_id": guild_id, "name": name})
        if command is None:
            return None
        await self.__cache_custom_command(guild_id, command)
        return command

    async def push_custom_command_log(self, *, guild_id: int, log_entry: str) -> None:
        await self.guilds_collection.update_one(
            {"_id": guild_id},
            {
                "$push": {
                    "custom_commands_logs": {
                        "$each": [log_entry],
                        "$slice": -100,
                    }
                }
            },
            upsert=True,
        )

    async def get_custom_command_logs(self, *, guild_id: int) -> list[str]:
        guild = await self.guilds_collection.find_one({"_id": guild_id}, {"custom_commands_logs": 1})
        if guild is None:
            return []

        return guild.get("custom_commands_logs", [])

    async def clear_custom_command_logs(self, *, guild_id: int) -> None:
        await self.guilds_collection.update_one({"_id": guild_id}, {"$set": {"custom_commands_logs": []}})

    async def is_custom_command_enabled(self, *, guild_id: int, name: str) -> bool:
        cached = await self.redis_client.get(RedisKeys.GUILD_CUSTOM_COMMAND_ENABLED.format(guild_id=guild_id, command_name=name))
        if cached is not None:
            return bool(int(cached))

        command = await self.custom_commands_collection.find_one({"guild_id": guild_id, "name": name}, {"enabled": 1})
        if command is None:
            return False

        await self.redis_client.set(
            RedisKeys.GUILD_CUSTOM_COMMAND_ENABLED.format(guild_id=guild_id, command_name=name),
            int(command["enabled"]),
        )
        return command["enabled"]

    async def is_custom_command_runnable(self, *, guild_id: int, name: str) -> bool:
        """True if the command exists, is enabled and hasn't been force-disabled. One Redis round trip on a hit."""
        enabled_key = RedisKeys.GUILD_CUSTOM_COMMAND_ENABLED.format(guild_id=guild_id, command_name=name)
        forced_key = RedisKeys.GUILD_CUSTOM_COMMAND_FORCED_DISABLED.format(guild_id=guild_id, command_name=name)
        enabled, forced = await self.redis_client.mget(enabled_key, forced_key)
        if enabled is not None and forced is not None:
            return bool(int(enabled)) and not bool(int(forced))

        command = await self.custom_commands_collection.find_one({"guild_id": guild_id, "name": name}, {"enabled": 1, "forced_disabled": 1})
        if command is None:
            return False

        is_enabled = bool(command.get("enabled", True))
        is_forced = bool(command.get("forced_disabled"))
        await self.redis_client.set(enabled_key, int(is_enabled))
        await self.redis_client.set(forced_key, int(is_forced))
        return is_enabled and not is_forced

    async def does_custom_command_exist(self, *, guild_id: int, name: str) -> bool:
        cached = await self.redis_client.sismember(RedisKeys.GUILD_CUSTOM_COMMAND_NAMES.format(guild_id=guild_id), name)
        if cached:
            return True

        command = await self.custom_commands_collection.find_one({"guild_id": guild_id, "name": name}, {"_id": 1})
        if command is None:
            return False

        await self.redis_client.sadd(RedisKeys.GUILD_CUSTOM_COMMAND_NAMES.format(guild_id=guild_id), name)
        return True

    async def get_custom_command_response(self, *, guild_id: int, name: str) -> str | None:
        cached = await self.redis_client.get(RedisKeys.GUILD_CUSTOM_COMMAND_RESPONSE.format(guild_id=guild_id, command_name=name))
        if cached is not None:
            return cached.decode() if isinstance(cached, bytes) else cached

        command = await self.custom_commands_collection.find_one({"guild_id": guild_id, "name": name}, {"response": 1})
        if command is None:
            return None

        await self.redis_client.set(
            RedisKeys.GUILD_CUSTOM_COMMAND_RESPONSE.format(guild_id=guild_id, command_name=name),
            command["response"],
        )
        return command["response"]

    async def get_custom_command_ignored_roles(self, *, guild_id: int, name: str) -> list[int]:
        cached = await self.redis_client.smembers(RedisKeys.GUILD_CUSTOM_COMMAND_IGNORED_ROLES.format(guild_id=guild_id, command_name=name))
        if cached:
            return [int(role_id) for role_id in cached]

        command = await self.custom_commands_collection.find_one({"guild_id": guild_id, "name": name}, {"ignored_roles": 1})
        if command is None:
            return []

        if command["ignored_roles"]:
            await self.redis_client.sadd(
                RedisKeys.GUILD_CUSTOM_COMMAND_IGNORED_ROLES.format(guild_id=guild_id, command_name=name),
                *command["ignored_roles"],
            )
        return command["ignored_roles"]

    async def get_custom_command_ignored_channels(self, *, guild_id: int, name: str) -> list[int]:
        cached = await self.redis_client.smembers(RedisKeys.GUILD_CUSTOM_COMMAND_IGNORED_CHANNELS.format(guild_id=guild_id, command_name=name))
        if cached:
            return [int(channel_id) for channel_id in cached]

        command = await self.custom_commands_collection.find_one({"guild_id": guild_id, "name": name}, {"ignored_channels": 1})
        if command is None:
            return []

        if command["ignored_channels"]:
            await self.redis_client.sadd(
                RedisKeys.GUILD_CUSTOM_COMMAND_IGNORED_CHANNELS.format(guild_id=guild_id, command_name=name),
                *command["ignored_channels"],
            )
        return command["ignored_channels"]

    async def does_custom_command_require_prefix(self, *, guild_id: int, name: str) -> bool:
        cached = await self.redis_client.get(RedisKeys.GUILD_CUSTOM_COMMAND_REQUIRE_PREFIX.format(guild_id=guild_id, command_name=name))
        if cached is not None:
            return bool(int(cached))

        command = await self.custom_commands_collection.find_one({"guild_id": guild_id, "name": name}, {"require_prefix": 1})
        if command is None:
            return True  # Default to requiring prefix if the command doesn't exist

        await self.redis_client.set(
            RedisKeys.GUILD_CUSTOM_COMMAND_REQUIRE_PREFIX.format(guild_id=guild_id, command_name=name),
            int(command.get("require_prefix", True)),
        )
        return command.get("require_prefix", True)

    class CustomCommandInternalDatabase:
        def __init__(self, parent: _GuildCustomCommandsMixin) -> None:
            self.parent = parent
            self.redis_client = parent.redis_client
            self.collection = parent.guilds_collection

        async def set(self, *, guild_id: int, key: str, value: str) -> None:
            field = _validate_db_key(str(key))
            val = str(value)
            if len(val) > _DB_MAX_VALUE_LENGTH:
                msg = f"database values are limited to {_DB_MAX_VALUE_LENGTH} characters"
                raise ValueError(msg)

            await self.collection.update_one(
                {"_id": guild_id},
                {"$set": {f"custom_commands_db.{field}": val}},
                upsert=True,
            )
            await self.redis_client.hset(_db_hash_key(guild_id), field, val)

        async def get(self, *, guild_id: int, key: str, default: str | None = None) -> str | None:
            field = _validate_db_key(str(key))
            cached = await self.redis_client.hget(_db_hash_key(guild_id), field)
            if cached is not None:
                return cached.decode() if isinstance(cached, bytes) else cached

            guild = await self.collection.find_one({"_id": guild_id}, {f"custom_commands_db.{field}": 1})
            data = (guild or {}).get("custom_commands_db", {}).get(field)
            if data is None:
                return default

            await self.redis_client.hset(_db_hash_key(guild_id), field, data)
            return data

        async def delete(self, *, guild_id: int, key: str) -> None:
            field = _validate_db_key(str(key))
            await self.collection.update_one(
                {"_id": guild_id},
                {"$unset": {f"custom_commands_db.{field}": ""}},
            )
            await self.redis_client.hdel(_db_hash_key(guild_id), field)

        async def exists(self, *, guild_id: int, key: str) -> bool:
            field = _validate_db_key(str(key))
            if await self.redis_client.hexists(_db_hash_key(guild_id), field):
                return True

            guild = await self.collection.find_one({"_id": guild_id}, {f"custom_commands_db.{field}": 1})
            data = (guild or {}).get("custom_commands_db", {}).get(field)
            if data is None:
                return False

            await self.redis_client.hset(_db_hash_key(guild_id), field, data)
            return True

        async def incr(self, *, guild_id: int, key: str, delta: int = 1) -> str:
            field = _validate_db_key(str(key))
            if not isinstance(delta, int) or isinstance(delta, bool):
                msg = "database increments must use an integer delta"
                raise ValueError(msg)
            full_field = f"custom_commands_db.{field}"
            result = await self.collection.find_one_and_update(
                {"_id": guild_id},
                [
                    {
                        "$set": {
                            full_field: {
                                "$toString": {
                                    "$add": [
                                        {
                                            "$convert": {
                                                "input": f"${full_field}",
                                                "to": "long",
                                                "onError": 0,
                                                "onNull": 0,
                                            }
                                        },
                                        delta,
                                    ]
                                }
                            }
                        }
                    }
                ],
                upsert=True,
                return_document=ReturnDocument.AFTER,
            )
            data = (result or {}).get("custom_commands_db", {}).get(field)
            value = str(data)
            await self.redis_client.hset(_db_hash_key(guild_id), field, value)
            return value

    @property
    def cc_internal_database(self) -> CustomCommandInternalDatabase:
        return self.CustomCommandInternalDatabase(self)
