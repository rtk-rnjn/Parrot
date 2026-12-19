# extensions/cc/variables/member.py

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

import discord

from ..jinja import TemplateActionError
from .actions import Action, clean_message_text, get_action_queue
from .role import Role

MAX_TIMEOUT_SECONDS = 28 * 24 * 60 * 60

_DANGEROUS_ROLE_PERMS = (
    "administrator",
    "manage_guild",
    "manage_roles",
    "manage_channels",
    "manage_webhooks",
    "ban_members",
    "kick_members",
    "moderate_members",
)


@dataclass(frozen=True, slots=True, repr=False)
class Member:
    _member: discord.Member = field(repr=False)

    def __str__(self) -> str:
        return self.name

    @property
    def id(self) -> int:
        return self._member.id

    @property
    def name(self) -> str:
        return self._member.name

    @property
    def mention(self) -> str:
        return self._member.mention

    @property
    def nick(self) -> str | None:
        return self._member.nick

    @property
    def display_name(self) -> str:
        return self._member.display_name

    @property
    def avatar_url(self) -> str:
        return self._member.display_avatar.url

    @property
    def roles(self) -> list[Role]:
        return [Role(_role=role) for role in self._member.roles if not role.is_default()]

    def has_role(self, role: Role | discord.Object | int | str) -> bool:
        try:
            target = self._resolve_role(role)
        except TemplateActionError:
            return False
        return target is not None and target in self._member.roles

    @property
    def joined_at(self) -> float | None:
        return self._member.joined_at.timestamp() if self._member.joined_at is not None else None

    @property
    def created_at(self) -> float:
        return self._member.created_at.timestamp()

    @property
    def top_role(self) -> Role:
        return Role(_role=self._member.top_role)

    @property
    def bot(self) -> bool:
        return self._member.bot

    @property
    def global_name(self) -> str | None:
        return self._member.global_name

    @property
    def role_ids(self) -> list[int]:
        return [role.id for role in self._member.roles if not role.is_default()]

    @property
    def permissions(self) -> dict[str, bool]:
        return {name: bool(value) for name, value in self._member.guild_permissions}

    @property
    def boosting_since(self) -> float | None:
        since = self._member.premium_since
        return since.timestamp() if since is not None else None

    @property
    def timed_out_until(self) -> float | None:
        until = self._member.timed_out_until
        return until.timestamp() if until is not None else None

    @property
    def is_timed_out(self) -> bool:
        return self._member.is_timed_out()

    def has_permission(self, permission: str) -> bool:
        if not isinstance(permission, str) or permission not in discord.Permissions.VALID_FLAGS:
            return False
        return bool(getattr(self._member.guild_permissions, permission))

    def _resolve_role(self, role: Role | discord.Object | int | str) -> discord.Role | None:
        if isinstance(role, (Role, discord.Object)):
            role_id = role.id
        elif isinstance(role, str):
            stripped = role.strip()
            if stripped.isdigit():
                role_id = int(stripped)
            else:
                return discord.utils.get(self._member.guild.roles, name=stripped)
        else:
            try:
                role_id = int(role)
            except (TypeError, ValueError, OverflowError) as error:
                msg = f"author role argument is not a valid role id or name: {role!s}"
                raise TemplateActionError(msg) from error
        target = self._member.guild.get_role(role_id)
        if target is None:
            msg = f"author.add_role/remove_role: role {role_id} not found"
            raise TemplateActionError(msg)
        return target

    @staticmethod
    def _bounded_reason(reason: str | None) -> str:
        text = " ".join((reason or "").split())
        return text[:512]

    def _audit_reason(self, queue_name: str | None, reason: str | None) -> str:
        custom_reason = self._bounded_reason(reason)
        prefix = f'Custom command "{queue_name}"' if queue_name else "Custom command"
        suffix = f": {custom_reason}" if custom_reason else ""
        value = f"{prefix} triggered by {self.name} ({self.id}){suffix}"
        return value[:512]

    def _can_moderate_member(self, **perms: bool) -> bool:
        me = self._member.guild.me
        if me is None:
            msg = "author action: bot guild member is unavailable"
            raise TemplateActionError(msg)
        if self._member == self._member.guild.owner or self._member.id == me.id:
            msg = "author action: the guild owner and bot cannot be targeted"
            raise TemplateActionError(msg)
        required = discord.Permissions(**perms)
        if not me.guild_permissions >= required:
            msg = f"author action: bot lacks required permission {', '.join(name for name, enabled in perms.items() if enabled)}"
            raise TemplateActionError(msg)
        if not me.top_role > self._member.top_role:
            msg = "author action: bot role is not above the target member"
            raise TemplateActionError(msg)
        return True

    def _resolve_assignable_role(self, role: Role | discord.Object | int | str) -> discord.Role:
        me = self._member.guild.me
        if me is None:
            msg = "author role action: bot guild member is unavailable"
            raise TemplateActionError(msg)
        if not me.guild_permissions.manage_roles:
            msg = "author role action: bot lacks Manage Roles"
            raise TemplateActionError(msg)

        target = self._resolve_role(role)
        if target is None or target.is_default():
            msg = f"author role action: role {role!s} is not assignable"
            raise TemplateActionError(msg)
        assert target is not None
        if target.managed:
            msg = f"author role action: role {target.id} is managed"
            raise TemplateActionError(msg)
        if target >= me.top_role:
            msg = f"author role action: role {target.id} is not below the bot role"
            raise TemplateActionError(msg)
        if any(getattr(target.permissions, perm, False) for perm in _DANGEROUS_ROLE_PERMS):
            msg = f"author role action: role {target.id} grants dangerous permissions"
            raise TemplateActionError(msg)
        return target

    async def send_dm(self, content: str) -> None:
        queue = get_action_queue()
        if queue is not None and queue.trigger_user_id != self.id:
            msg = "author.send_dm: DMs can only be sent to the member who ran the command"
            raise TemplateActionError(msg)
        prefix = f"-# Sent from **{discord.utils.escape_markdown(self._member.guild.name)}**\n"
        text = clean_message_text(content, reserved=len(prefix))
        if not text:
            return
        message = prefix + text
        member = self._member

        async def execute() -> None:
            await member.send(message, allowed_mentions=discord.AllowedMentions.none())

        if queue is None:
            await execute()
            return
        queue.add(Action(kind="dm", execute=execute, dedupe_key=f"dm:{self.id}:{text}"))

    async def set_nick(self, nick: str | None = None, *, reason: str | None = None) -> None:
        self._can_moderate_member(manage_nicknames=True)
        new_nick = " ".join(str(nick).split())[:32] if nick else None
        queue = get_action_queue()
        if queue is None:
            await self._member.edit(nick=new_nick or None, reason=self._audit_reason(None, reason))
            return
        audit_reason = self._audit_reason(queue.command_name, reason)

        async def execute() -> None:
            await self._member.edit(nick=new_nick or None, reason=audit_reason)

        queue.add(Action(kind="nickname", execute=execute, dedupe_key=f"nickname:{self.id}"))

    async def _apply_timeout(self, duration: dt.timedelta | None, reason: str | None) -> None:
        self._can_moderate_member(moderate_members=True)
        queue = get_action_queue()
        if queue is None:
            await self._member.timeout(duration, reason=self._audit_reason(None, reason))
            return
        audit_reason = self._audit_reason(queue.command_name, reason)

        async def execute() -> None:
            await self._member.timeout(duration, reason=audit_reason)

        queue.add(Action(kind="timeout", execute=execute, dedupe_key=f"timeout:{self.id}"))

    async def timeout(self, seconds: int, *, reason: str | None = None) -> None:
        try:
            duration = max(1, min(int(seconds), MAX_TIMEOUT_SECONDS))
        except (TypeError, ValueError, OverflowError) as error:
            msg = "author.timeout: seconds must be an integer"
            raise TemplateActionError(msg) from error
        await self._apply_timeout(dt.timedelta(seconds=duration), reason)

    async def remove_timeout(self, *, reason: str | None = None) -> None:
        await self._apply_timeout(None, reason)

    async def kick(self, *, reason: str | None = None) -> None:
        self._can_moderate_member(kick_members=True)
        queue = get_action_queue()
        if queue is None:
            await self._member.kick(reason=self._audit_reason(None, reason))
            return

        audit_reason = self._audit_reason(queue.command_name, reason)

        async def execute() -> None:
            await self._member.kick(reason=audit_reason)

        queue.add(Action(kind="kick", execute=execute, dedupe_key=f"kick:{self.id}"))

    async def ban(self, *, reason: str | None = None, delete_message_days: int = 0) -> None:
        self._can_moderate_member(ban_members=True)
        try:
            days = max(0, min(int(delete_message_days), 7))
        except (TypeError, ValueError, OverflowError) as error:
            msg = "author.ban: delete_message_days must be an integer from 0 to 7"
            raise TemplateActionError(msg) from error
        queue = get_action_queue()
        if queue is None:
            await self._member.ban(reason=self._audit_reason(None, reason), delete_message_seconds=days * 86400)
            return
        audit_reason = self._audit_reason(queue.command_name, reason)

        async def execute() -> None:
            await self._member.ban(reason=audit_reason, delete_message_seconds=days * 86400)

        queue.add(Action(kind="ban", execute=execute, dedupe_key=f"ban:{self.id}"))

    async def add_role(
        self,
        role: Role | discord.Object | int | str,
        *,
        reason: str | None = None,
    ) -> None:
        target = self._resolve_assignable_role(role)
        if target in self._member.roles:
            return
        queue = get_action_queue()
        if queue is None:
            await self._member.add_roles(target, reason=self._audit_reason(None, reason))
            return
        audit_reason = self._audit_reason(queue.command_name, reason)

        async def execute() -> None:
            await self._member.add_roles(target, reason=audit_reason)

        queue.add(Action(kind="role", execute=execute, dedupe_key=f"add_role:{self.id}:{target.id}"))

    async def remove_role(
        self,
        role: Role | discord.Object | int | str,
        *,
        reason: str | None = None,
    ) -> None:
        target = self._resolve_assignable_role(role)
        if target not in self._member.roles:
            return
        queue = get_action_queue()
        if queue is None:
            await self._member.remove_roles(target, reason=self._audit_reason(None, reason))
            return
        audit_reason = self._audit_reason(queue.command_name, reason)

        async def execute() -> None:
            await self._member.remove_roles(target, reason=audit_reason)

        queue.add(Action(kind="role", execute=execute, dedupe_key=f"remove_role:{self.id}:{target.id}"))
