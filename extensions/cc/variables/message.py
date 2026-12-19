# extensions/cc/variables/message.py

from __future__ import annotations

from dataclasses import dataclass, field

import discord

from ..jinja import TemplateActionError
from .actions import Action, get_action_queue

MAX_UNIQUE_REACTIONS = 20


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
