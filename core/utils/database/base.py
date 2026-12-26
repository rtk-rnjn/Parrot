# core/utils/database/base.py

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pymongo.asynchronous.collection import AsyncCollection
from pymongo.asynchronous.mongo_client import AsyncMongoClient
from redis.asyncio import Redis

from .models import CommandConfig, CustomCommand, GiveawayEntry, GuildConfiguration, ModAction, StarboardEntry, Tag, UserConfiguration, UserViolation


class DatabaseMixin[DocumentT: Mapping[str, Any]]:
    """Base contract for database mixins.

    Mixins are stateless domain slices composed by ``DatabaseManager``. They
    may declare the typed collection and cache dependencies they use, expose
    readable public operations, and keep implementation helpers private.
    """

    redis_client: Redis
    mongo_client: AsyncMongoClient[DocumentT]

    guilds_collection: AsyncCollection[GuildConfiguration]
    users_collection: AsyncCollection[UserConfiguration]

    giveaways_collection: AsyncCollection[GiveawayEntry]
    starboards_collection: AsyncCollection[StarboardEntry]
    user_violations_collection: AsyncCollection[UserViolation]

    custom_commands_collection: AsyncCollection[CustomCommand]
    tags_collection: AsyncCollection[Tag]

    mod_actions_collection: AsyncCollection[ModAction]

    commands_config_collection: AsyncCollection[CommandConfig]

    __slots__ = ()
