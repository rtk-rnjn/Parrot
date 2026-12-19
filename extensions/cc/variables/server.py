# extensions/cc/variables/server.py

from __future__ import annotations

from dataclasses import dataclass, field

import discord

from ..jinja import to_snowflake
from .channel import Channel
from .member import Member
from .role import Role


@dataclass(frozen=True, slots=True, repr=False)
class Server:
    _guild: discord.Guild = field(repr=False)

    def __str__(self) -> str:
        return self.name

    @property
    def id(self) -> int:
        """Get server id."""
        return self._guild.id

    @property
    def name(self) -> str:
        """Get server name."""
        return self._guild.name

    @property
    def icon_url(self) -> str | None:
        """Get server icon URL."""
        return getattr(self._guild.icon, "url", None)

    @property
    def member_count(self) -> int | None:
        """Get server member count."""
        return self._guild.member_count

    @property
    def description(self) -> str | None:
        """Get server description."""
        return self._guild.description

    @property
    def banner_url(self) -> str | None:
        """Get server banner URL."""
        return getattr(self._guild.banner, "url", None)

    @property
    def vanity_url(self) -> str | None:
        """Get server vanity URL."""
        return self._guild.vanity_url_code

    @property
    def region(self) -> str:
        """Get server region."""
        return "deprecated"

    @property
    def premium_tier(self) -> int:
        """Get server premium tier."""
        return self._guild.premium_tier

    @property
    def premium_subscription_count(self) -> int | None:
        """Get server premium subscription count."""
        return self._guild.premium_subscription_count

    @property
    def preferred_locale(self) -> str:
        """Get server preferred locale."""
        return self._guild.preferred_locale.value

    @property
    def afk_timeout(self) -> int:
        """Get server AFK timeout."""
        return self._guild.afk_timeout

    @property
    def owner_id(self) -> int:
        return self._guild.owner_id or 0

    @property
    def created_at(self) -> float:
        return self._guild.created_at.timestamp()

    @property
    def owner(self) -> Member | None:
        owner = self._guild.owner
        return Member(_member=owner) if owner is not None else None

    @property
    def roles(self) -> list[Role]:
        return [Role(_role=role) for role in self._guild.roles if not role.is_default()]

    @property
    def channels(self) -> list[Channel]:
        return [Channel(_channel=channel) for channel in self._guild.channels]

    @property
    def verification_level(self) -> str:
        return self._guild.verification_level.name

    def get_member(self, member_id: object) -> Member | None:
        snowflake = to_snowflake(member_id)
        member = self._guild.get_member(snowflake) if snowflake is not None else None
        return Member(_member=member) if member is not None else None

    def get_channel(self, channel_id: object) -> Channel | None:
        snowflake = to_snowflake(channel_id)
        channel = self._guild.get_channel_or_thread(snowflake) if snowflake is not None else None
        return Channel(_channel=channel) if channel is not None else None

    def get_role(self, role_id: object) -> Role | None:
        snowflake = to_snowflake(role_id)
        role = self._guild.get_role(snowflake) if snowflake is not None else None
        return Role(_role=role) if role is not None else None

    @property
    def icon(self) -> str | None:
        """Get server icon."""
        return getattr(self._guild.icon, "url", None)

    @property
    def splash(self) -> str | None:
        """Get server splash."""
        return getattr(self._guild.splash, "url", None)

    @property
    def discovery_splash(self) -> str | None:
        """Get server discovery splash."""
        return getattr(self._guild.discovery_splash, "url", None)
