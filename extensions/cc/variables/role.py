# extensions/cc/variables/role.py

from __future__ import annotations

from dataclasses import dataclass, field

import discord


@dataclass(frozen=True, slots=True, repr=False)
class Role:
    _role: discord.Role = field(repr=False)

    def __str__(self) -> str:
        return self.name

    @property
    def id(self) -> int:
        """Get role id."""
        return self._role.id

    @property
    def name(self) -> str:
        """Get role name."""
        return self._role.name

    @property
    def mention(self) -> str:
        """Get role mention."""
        return self._role.mention

    @property
    def color(self) -> str:
        """Get role color."""
        return f"#{self._role.color.value:06x}"

    @property
    def position(self) -> int:
        """Get role position."""
        return self._role.position

    @property
    def hoist(self) -> bool:
        """Get role hoist."""
        return self._role.hoist

    @property
    def managed(self) -> bool:
        """Get role managed."""
        return self._role.managed

    @property
    def mentionable(self) -> bool:
        """Get role mentionable."""
        return self._role.mentionable

    @property
    def created_at(self) -> float:
        """Get role creation time as a Unix timestamp."""
        return self._role.created_at.timestamp()

    @property
    def permissions(self) -> dict[str, bool]:
        """Get role permissions."""
        permissions = self._role.permissions
        return {
            name: bool(getattr(permissions, name, False))
            for name in (
                "administrator",
                "manage_guild",
                "manage_roles",
                "manage_channels",
                "manage_webhooks",
                "ban_members",
                "kick_members",
                "moderate_members",
                "add_reactions",
                "read_messages",
                "read_message_history",
            )
        }
