# extensions/cc/variables/database.py

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from collections.abc import Awaitable
from typing import Protocol

import discord

from ..jinja import TemplateActionError, to_snowflake
from .actions import MAX_DB_WRITES, Action, get_action_queue

_DB_KEY = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
MAX_DB_VALUE_LENGTH = 2000
MAX_DB_READS = 20


class GetFunc(Protocol):
    def __call__(self, *, guild_id: int, key: str, default: str | None = None) -> Awaitable[str | None]: ...


class SetFunc(Protocol):
    def __call__(self, *, guild_id: int, key: str, value: str) -> Awaitable[None]: ...


class DeleteFunc(Protocol):
    def __call__(self, *, guild_id: int, key: str) -> Awaitable[None]: ...


class ExistsFunc(Protocol):
    def __call__(self, *, guild_id: int, key: str) -> Awaitable[bool]: ...


class IncrFunc(Protocol):
    def __call__(self, *, guild_id: int, key: str, delta: int = 1) -> Awaitable[str]: ...


class Database(ABC):
    @abstractmethod
    async def get(self, key: str, default: str | None = None) -> str | None:
        """Get a value by key."""
        raise NotImplementedError

    @abstractmethod
    async def set(self, key: str, value: str) -> None:
        """Set a value."""
        raise NotImplementedError

    @abstractmethod
    async def delete(self, key: str) -> None:
        """Delete a value."""
        raise NotImplementedError

    @abstractmethod
    async def exists(self, key: str) -> bool:
        """Check whether a key exists."""
        raise NotImplementedError


MAX_USER_KEY_LENGTH = 40


class UserDatabase:
    """A per-user view of the server database. Keys are stored as ``u<user id>_<key>``."""

    def __init__(self, parent: ServerDatabase, user_id: int) -> None:
        self._parent = parent
        self._user_id = user_id

    def _key(self, key: str) -> str:
        if not isinstance(key, str) or not 0 < len(key) <= MAX_USER_KEY_LENGTH:
            msg = f"user database keys must be 1-{MAX_USER_KEY_LENGTH} characters"
            raise TemplateActionError(msg)
        return f"u{self._user_id}_{key}"

    async def get(self, key: str, default: str | None = None) -> str | None:
        return await self._parent.get(self._key(key), default)

    async def get_int(self, key: str, default: int = 0) -> int:
        return await self._parent.get_int(self._key(key), default)

    async def set(self, key: str, value: str | int | bool) -> None:  # noqa: FBT001
        await self._parent.set(self._key(key), value)

    async def delete(self, key: str) -> None:
        await self._parent.delete(self._key(key))

    async def exists(self, key: str) -> bool:
        return await self._parent.exists(self._key(key))

    async def incr(self, key: str, delta: int = 1) -> str:
        return await self._parent.incr(self._key(key), delta)


class ServerDatabase(Database):
    def __init__(
        self,
        *,
        guild: discord.Guild,
        get_func: GetFunc,
        set_func: SetFunc,
        delete_func: DeleteFunc,
        exists_func: ExistsFunc,
        incr_func: IncrFunc | None = None,
    ) -> None:
        self.guild_id = guild.id
        self.get_func = get_func
        self.set_func = set_func
        self.delete_func = delete_func
        self.exists_func = exists_func
        self.incr_func = incr_func
        self._overlay: dict[str, str | None] = {}
        self._read_count = 0
        self._write_count = 0

    def user(self, user: object) -> UserDatabase:
        user_id = to_snowflake(user)
        if user_id is None or user_id.bit_length() > 63:  # noqa: PLR2004
            msg = "database.user: expected a member or a Discord user ID"
            raise TemplateActionError(msg)
        return UserDatabase(self, user_id)

    def _track_read(self) -> None:
        self._read_count += 1
        if self._read_count > MAX_DB_READS:
            msg = "database: per-render database read limit reached"
            raise TemplateActionError(msg)

    def _track_write(self) -> None:
        self._write_count += 1
        if self._write_count > MAX_DB_WRITES:
            msg = "database: per-render database write limit reached"
            raise TemplateActionError(msg)

    def _validate_key(self, key: str) -> str:
        if not isinstance(key, str) or not _DB_KEY.fullmatch(key):
            msg = "database key must contain 1-64 letters, numbers, '_' or '-'"
            raise TemplateActionError(msg)
        return key

    async def get(self, key: str, default: str | None = None) -> str | None:
        self._track_read()
        key = self._validate_key(key)
        if key in self._overlay:
            value = self._overlay[key]
            return default if value is None else value
        try:
            return await self.get_func(guild_id=self.guild_id, key=key, default=default)
        except ValueError as error:
            msg = f"database.get: {error}"
            raise TemplateActionError(msg) from error

    async def get_int(self, key: str, default: int = 0) -> int:
        value = await self.get(key)
        if value is None:
            return default
        try:
            return int(value)
        except ValueError:
            return default

    async def set(self, key: str, value: str | int | bool) -> None:  # noqa: FBT001
        self._track_write()
        key = self._validate_key(key)
        if not isinstance(value, (str, int, bool)) or isinstance(value, float):
            msg = "database.set: value must be a string, integer, or boolean"
            raise TemplateActionError(msg)
        stored = str(value)
        if len(stored) > MAX_DB_VALUE_LENGTH:
            msg = "database.set: value exceeds 2000 characters"
            raise TemplateActionError(msg)
        try:
            self._overlay[key] = stored
            queue = get_action_queue()
            if queue is None:
                await self.set_func(guild_id=self.guild_id, key=key, value=stored)
                return

            async def execute() -> None:
                await self.set_func(guild_id=self.guild_id, key=key, value=stored)

            queue.add(Action(kind="database_set", execute=execute, dedupe_key=f"database_set:{key}:{stored}"))
        except ValueError as error:
            msg = f"database.set: {error}"
            raise TemplateActionError(msg) from error

    async def delete(self, key: str) -> None:
        self._track_write()
        key = self._validate_key(key)
        try:
            self._overlay[key] = None
            queue = get_action_queue()
            if queue is None:
                await self.delete_func(guild_id=self.guild_id, key=key)
                return

            async def execute() -> None:
                await self.delete_func(guild_id=self.guild_id, key=key)

            queue.add(Action(kind="database_delete", execute=execute, dedupe_key=f"database_delete:{key}"))
        except ValueError as error:
            msg = f"database.delete: {error}"
            raise TemplateActionError(msg) from error

    async def exists(self, key: str) -> bool:
        self._track_read()
        key = self._validate_key(key)
        if key in self._overlay:
            return self._overlay[key] is not None
        try:
            return await self.exists_func(guild_id=self.guild_id, key=key)
        except ValueError as error:
            msg = f"database.exists: {error}"
            raise TemplateActionError(msg) from error

    async def incr(self, key: str, delta: int = 1) -> str:
        self._track_write()
        key = self._validate_key(key)
        if not isinstance(delta, int) or isinstance(delta, bool):
            msg = "database.incr: delta must be an integer"
            raise TemplateActionError(msg)
        if self.incr_func is None:
            msg = "database.incr: atomic increment is unavailable"
            raise TemplateActionError(msg)
        try:
            value = await self.incr_func(guild_id=self.guild_id, key=key, delta=delta)
        except ValueError as error:
            msg = f"database.incr: {error}"
            raise TemplateActionError(msg) from error
        self._overlay[key] = value
        return value
