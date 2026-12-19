# core/utils/database/models/commands.py

from __future__ import annotations

import datetime as dt
from typing import NotRequired, TypedDict

from bson import ObjectId


class CustomCommand(TypedDict):
    _id: ObjectId
    guild_id: int
    name: str
    response: str
    ignored_roles: list[int]
    ignored_channels: list[int]
    enabled: bool
    require_prefix: NotRequired[bool]
    # When True, `name` is a regular expression matched (case-insensitively) against the whole first word.
    regex: NotRequired[bool]

    # Usage counters. New commands start at 0; legacy documents may still hold None until migrated.
    successful_uses: NotRequired[int | None]
    error_uses: NotRequired[int | None]

    # Error circuit breaker.
    # forced_disabled is set automatically when the template keeps failing and is cleared when the
    # response is changed (or by an admin). It is independent of `enabled`, which stays the admin's switch.
    forced_disabled: NotRequired[bool | None]
    forced_disabled_at: NotRequired[dt.datetime | None]
    last_error: NotRequired[str | None]
    last_error_at: NotRequired[dt.datetime | None]

    # Metadata
    created_at: NotRequired[dt.datetime | None]
    updated_at: NotRequired[dt.datetime | None]
