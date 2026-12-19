# extensions/cc/variables/channel.py

from __future__ import annotations

from dataclasses import dataclass

import discord

from ..jinja import TemplateActionError
from .actions import Action, clean_message_text, get_action_queue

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
    def created_at(self) -> float:
        return self._channel.created_at.timestamp()

    @property
    def slowmode_delay(self) -> int:
        return int(getattr(self._channel, "slowmode_delay", 0) or 0)

    async def send(self, content: str) -> None:
        channel = self._channel
        guild = getattr(channel, "guild", None)
        if guild is None or not isinstance(channel, discord.abc.Messageable):
            msg = "channel.send: this channel cannot receive messages"
            raise TemplateActionError(msg)
        permissions = channel.permissions_for(guild.me)
        can_send = permissions.send_messages_in_threads if isinstance(channel, discord.Thread) else permissions.send_messages
        if not (permissions.view_channel and can_send):
            msg = "channel.send: bot lacks permission to send messages in this channel"
            raise TemplateActionError(msg)
        text = clean_message_text(content)
        if not text:
            return

        async def execute() -> None:
            await channel.send(text, allowed_mentions=discord.AllowedMentions.none())

        queue = get_action_queue()
        if queue is None:
            await execute()
            return
        queue.add(Action(kind="send_message", execute=execute, dedupe_key=f"send_message:{self.id}:{text}"))

    @property
    def nsfw(self) -> bool:
        value = getattr(self._channel, "is_nsfw", False)
        return bool(value() if callable(value) else value)
