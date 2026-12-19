# extensions/cc/variables/channel.py

from __future__ import annotations

from dataclasses import dataclass

import discord

__all__ = ("Channel",)


@dataclass(frozen=True, slots=True, repr=False)
class BaseChannel:
    _channel: discord.abc.MessageableChannel | discord.abc.GuildChannel | discord.Thread

    @property
    def id(self) -> int:
        return self._channel.id

    @property
    def jump_url(self) -> str:
        return self._channel.jump_url


@dataclass(frozen=True, slots=True, repr=False)
class Channel(BaseChannel):
    _channel: discord.abc.MessageableChannel | discord.abc.GuildChannel | discord.Thread

    def __str__(self) -> str:
        return self.name

    @property
    def name(self) -> str:
        return str(getattr(self._channel, "name", ""))

    @property
    def mention(self) -> str:
        return str(getattr(self._channel, "mention", f"<#{self.id}>"))

    @property
    def position(self) -> int | None:
        if isinstance(self._channel, discord.Thread):
            return None
        return getattr(self._channel, "position", None)

    @property
    def category(self) -> Channel | None:
        category = getattr(self._channel, "category", None)
        return Channel(_channel=category) if category else None

    @property
    def type(self) -> str:
        channel_type = getattr(self._channel, "type", None)
        return str(getattr(channel_type, "name", "unknown"))

    @property
    def is_thread(self) -> bool:
        return isinstance(self._channel, discord.Thread)

    @property
    def parent(self) -> Channel | None:
        parent = getattr(self._channel, "parent", None)
        return Channel(_channel=parent) if parent is not None else None

    @property
    def topic(self) -> str | None:
        return getattr(self._channel, "topic", None)

    @property
    def nsfw(self) -> bool:
        value = getattr(self._channel, "is_nsfw", False)
        return bool(value() if callable(value) else value)
