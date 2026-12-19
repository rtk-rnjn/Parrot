# extensions/cc/variables/message.py

from __future__ import annotations

from dataclasses import dataclass, field

import discord

from ..jinja import TemplateActionError
from .actions import Action, get_action_queue
from .member import Member
from .role import Role

MAX_UNIQUE_REACTIONS = 20
MAX_MENTIONS = 25


@dataclass(frozen=True, slots=True, repr=False)
class Message:
    _message: discord.Message = field(repr=False)

    @property
    def id(self) -> int:
        return self._message.id

    @property
    def content(self) -> str:
        return self._message.content

    @property
    def args(self) -> list[str]:
        return self._message.content.split()[1:]

    @property
    def rest(self) -> str:
        parts = self._message.content.split(maxsplit=1)
        return parts[1].strip() if len(parts) > 1 else ""

    @property
    def channel_id(self) -> int:
        return self._message.channel.id

    @property
    def jump_url(self) -> str:
        return self._message.jump_url

    @property
    def created_at(self) -> float:
        return self._message.created_at.timestamp()

    @property
    def pinned(self) -> bool:
        return self._message.pinned

    @property
    def is_reply(self) -> bool:
        return self._message.reference is not None

    @property
    def reply_to_id(self) -> int | None:
        reference = self._message.reference
        return reference.message_id if reference is not None else None

    @property
    def mentions(self) -> list[Member]:
        return [Member(_member=user) for user in self._message.mentions if isinstance(user, discord.Member)][:MAX_MENTIONS]

    @property
    def role_mentions(self) -> list[Role]:
        return [Role(_role=role) for role in self._message.role_mentions][:MAX_MENTIONS]

    @property
    def attachment_urls(self) -> list[str]:
        return [attachment.url for attachment in self._message.attachments]

    def _bot_permissions(self, source: str) -> discord.Permissions:
        guild = self._message.guild
        if guild is None:
            msg = f"{source}: guild context is unavailable"
            raise TemplateActionError(msg)
        return self._message.channel.permissions_for(guild.me)

    async def delete(self) -> None:
        if not self._bot_permissions("message.delete").manage_messages:
            msg = "message.delete: bot lacks Manage Messages"
            raise TemplateActionError(msg)
        message = self._message
        queue = get_action_queue()
        if queue is None:
            await message.delete()
            return

        async def execute() -> None:
            await message.delete()

        queue.add(Action(kind="delete_message", execute=execute, dedupe_key=f"delete_message:{self.id}"))

    async def pin(self) -> None:
        permissions = self._bot_permissions("message.pin")
        if not (permissions.manage_messages or getattr(permissions, "pin_messages", False)):
            msg = "message.pin: bot lacks permission to pin messages"
            raise TemplateActionError(msg)
        message = self._message
        queue = get_action_queue()
        if queue is None:
            await message.pin()
            return

        async def execute() -> None:
            await message.pin()

        queue.add(Action(kind="pin", execute=execute, dedupe_key=f"pin:{self.id}"))

    async def add_reaction(self, emoji: str) -> None:
        value = str(emoji).strip()
        if not value:
            msg = "message.add_reaction: emoji is empty"
            raise TemplateActionError(msg)
        if self._message.guild is None:
            msg = "message.add_reaction: guild context is unavailable"
            raise TemplateActionError(msg)
        permissions = self._message.channel.permissions_for(self._message.guild.me)
        if not permissions.add_reactions:
            msg = "message.add_reaction: bot lacks Add Reactions"
            raise TemplateActionError(msg)
        if not permissions.read_message_history:
            msg = "message.add_reaction: bot lacks Read Message History"
            raise TemplateActionError(msg)

        existing = {str(reaction.emoji) for reaction in self._message.reactions}
        if value not in existing and len(self._message.reactions) >= MAX_UNIQUE_REACTIONS:
            msg = "message.add_reaction: message already has 20 unique reactions"
            raise TemplateActionError(msg)

        queue = get_action_queue()
        if queue is None:
            await self._message.add_reaction(value)
            return

        async def execute() -> None:
            await self._message.add_reaction(value)

        queue.add(Action(kind="reaction", execute=execute, dedupe_key=f"reaction:{self.id}:{value}"))
