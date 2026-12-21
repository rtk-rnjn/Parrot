# extensions/cc/__init__.py

from __future__ import annotations

import datetime as dt
import functools
import logging
import math
import time
from typing import TYPE_CHECKING, Annotated

import discord
import re2
from colorama import Fore
from discord.ext import commands

from core import BaseLayoutView, PaginationView
from core.utils.database.models import CustomCommand as CustomCommandModel

from .jinja import SandboxForbiddenSyntax, SandboxRenderError, SandboxTemplateSyntaxError, render_sandboxed, validate_template
from .tutorials import CUSTOM_COMMAND_EXAMPLES_PAGES, CUSTOM_COMMAND_HELP, CUSTOM_COMMAND_VARIABLES_PAGES
from .variables import Channel, Member, Message, Server, ServerDatabase
from .variables.actions import ActionQueue

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from core import Bot

options = re2.Options()
options.case_sensitive = False

VALID_COMMAND_NAME: re2._Regexp = re2.compile(r"^[a-z0-9_-]{2,32}$", options)

_log = logging.getLogger(__name__)
DISCORD_MESSAGE_LIMIT = 2000
PAGE_SIZE = 6
PREVIEW_LIMIT = 70
DETAIL_RESPONSE_LIMIT = 1500
LOGS_SHOWN = 10
LOG_ENTRY_LIMIT = 300
SELECT_LIMIT = 25
COMMAND_SNAPSHOT_TTL_SECONDS = 30

REGEX_PREFIX = "re:"
MAX_REGEX_LENGTH = 64
MAX_TRIGGER_LENGTH = 64
# Heuristic ReDoS guard: rejects quantified groups that contain a quantifier or an alternation, e.g. `(a+)+` or `(a|aa)*`.
_UNSAFE_REGEX = re2.compile(r"\((?:[^()\\]|\\.)*[+*|](?:[^()\\]|\\.)*\)[+*{]")


def compile_trigger_pattern(pattern: str) -> re2._Regexp:
    """Compile a regex command trigger, raising ValueError if it is invalid or unsafe."""
    if len(pattern) > MAX_REGEX_LENGTH:
        msg = f"regex triggers are limited to {MAX_REGEX_LENGTH} characters"
        raise ValueError(msg)
    if _UNSAFE_REGEX.search(pattern):
        msg = "nested quantifiers and quantified alternations like `(a+)+` or `(a|b)*` are not allowed"
        raise ValueError(msg)
    try:
        compiled = re2.compile(pattern, options)
    except re2.error as error:
        msg = f"invalid regex: {error}"
        raise ValueError(msg) from error
    if compiled.fullmatch("") is not None:
        msg = "the regex must not match an empty trigger"
        raise ValueError(msg)
    return compiled


def trigger_text(command: CustomCommandModel, prefix: str) -> str:
    return f"{prefix}{command['name']}" if command.get("require_prefix", True) else command["name"]


def preview(response: str) -> str:
    flat = " ".join(response.split()).replace("`", "'")
    return flat if len(flat) <= PREVIEW_LIMIT else f"{flat[: PREVIEW_LIMIT - 1]}\N{HORIZONTAL ELLIPSIS}"


class PanelButton(discord.ui.Button):
    def __init__(
        self,
        handler: Callable[[discord.Interaction[Bot]], Awaitable[None]],
        **kwargs,
    ) -> None:
        super().__init__(**kwargs)
        self.handler = handler

    async def callback(self, interaction: discord.Interaction[Bot]) -> None:
        await self.handler(interaction)


class CustomCommandVariablesButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Variables", style=discord.ButtonStyle.gray)

    async def callback(self, interaction: discord.Interaction[Bot]) -> None:
        view = PaginationView(
            author=interaction.user,
            items=CUSTOM_COMMAND_VARIABLES_PAGES,
            hide_quit_button=True,
        )
        await interaction.response.send_message(embed=CUSTOM_COMMAND_VARIABLES_PAGES[0], view=view, ephemeral=True)


class CustomCommandExamplesButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Examples", style=discord.ButtonStyle.gray)

    async def callback(self, interaction: discord.Interaction[Bot]) -> None:
        view = PaginationView(
            author=interaction.user,
            items=CUSTOM_COMMAND_EXAMPLES_PAGES,
            hide_quit_button=True,
        )
        await interaction.response.send_message(embed=CUSTOM_COMMAND_EXAMPLES_PAGES[0], view=view, ephemeral=True)


class CommandEditorModal(discord.ui.Modal):
    def __init__(
        self,
        *,
        panel: CustomCommandPanel,
        guild: discord.Guild,
        existing: CustomCommandModel | None = None,
    ) -> None:
        super().__init__(title=f"Edit: {existing['name']}" if existing else "Create custom command")
        self.panel = panel
        self.existing = existing
        self.name_input: discord.ui.TextInput | None = None

        if existing is None:
            self.name_input = discord.ui.TextInput(
                label="Command name (re: prefix for regex)",
                placeholder="welcome  or  re:\\d+",
                max_length=len(REGEX_PREFIX) + MAX_REGEX_LENGTH,
                required=True,
            )
            self.add_item(self.name_input)

        self.response_input = discord.ui.TextInput(
            label="Response template",
            placeholder="Hello {{ author.display_name }}!",
            style=discord.TextStyle.paragraph,
            max_length=3000,
            default=existing["response"] if existing else None,
            required=True,
        )
        self.add_item(self.response_input)

        ignored_roles = existing["ignored_roles"] if existing else []
        ignored_channels = existing["ignored_channels"] if existing else []

        self.roles_select = discord.ui.RoleSelect(
            min_values=0,
            max_values=SELECT_LIMIT,
            required=False,
            default_values=[discord.Object(id=role_id) for role_id in ignored_roles if guild.get_role(role_id) is not None][:SELECT_LIMIT],
        )
        self.add_item(
            discord.ui.Label(
                text="Ignored roles",
                description="Members with these roles can't trigger the command.",
                component=self.roles_select,
            )
        )

        self.channels_select = discord.ui.ChannelSelect(
            min_values=0,
            max_values=SELECT_LIMIT,
            required=False,
            default_values=[discord.Object(id=channel_id) for channel_id in ignored_channels if guild.get_channel_or_thread(channel_id) is not None][
                :SELECT_LIMIT
            ],
        )
        self.add_item(
            discord.ui.Label(
                text="Ignored channels",
                description="The command won't trigger in these channels (or their threads).",
                component=self.channels_select,
            )
        )

        self.prefix_checkbox = discord.ui.Checkbox(default=existing.get("require_prefix", True) if existing else True)
        self.add_item(
            discord.ui.Label(
                text="Require prefix",
                description="Unticked: triggers when a message starts with the name (no prefix needed).",
                component=self.prefix_checkbox,
            )
        )

    def validate(
        self,
        interaction: discord.Interaction[Bot],
        name: str,
        response: str,
        *,
        require_prefix: bool,
        regex: bool,
    ) -> str | None:
        if regex:
            try:
                compile_trigger_pattern(name)
            except ValueError as error:
                return f"`{name.replace(chr(96), chr(39))}` is not a valid regex: {error}"
        elif not VALID_COMMAND_NAME.match(name):
            return f"`{name}` is not a valid command name. Use only letters, numbers, underscores, and hyphens."

        try:
            validate_template(response)
        except SandboxRenderError as error:
            return f"Template error: {error}"

        if require_prefix and not regex:
            existing_bot_command = interaction.client.get_command(name)
            if existing_bot_command is not None:
                help_line = f"\n-# Help: {existing_bot_command.help}" if existing_bot_command.help else ""
                return (
                    f"A command with the name `{name}` already exists as a bot command. Pick a different name or untick *Require prefix*.{help_line}"
                )
        return None

    async def on_submit(self, interaction: discord.Interaction[Bot]) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message("This can only be used in a guild.", ephemeral=True)
            return

        if self.existing is not None:
            name = self.existing["name"]
            is_regex = bool(self.existing.get("regex", False))
        elif self.name_input is not None:
            raw_name = self.name_input.value.strip()
            is_regex = raw_name.lower().startswith(REGEX_PREFIX)
            # Regex escapes are case-sensitive (\d vs \D), so only plain names are lowercased.
            name = raw_name[len(REGEX_PREFIX) :].strip() if is_regex else raw_name.lower()
        else:
            return

        response = self.response_input.value.strip()
        require_prefix = self.prefix_checkbox.value

        error = self.validate(interaction, name, response, require_prefix=require_prefix, regex=is_regex)
        if error is not None:
            await interaction.response.send_message(error, ephemeral=True)
            return

        options = {
            "guild_id": interaction.guild_id,
            "name": name,
            "response": response,
            "ignored_roles": [role.id for role in self.roles_select.values],
            "ignored_channels": [channel.id for channel in self.channels_select.values],
            "require_prefix": require_prefix,
        }
        database = interaction.client.database
        if self.existing is None:
            success = await database.add_custom_command(**options, regex=is_regex)
            failure = f"A command with the name `{name}` already exists."
            notice = f"Custom command `{name}` has been created."
        else:
            success = await database.edit_custom_command(**options)
            failure = f"No command with the name `{name}` exists."
            notice = f"Custom command `{name}` has been updated."

        if not success:
            await interaction.response.send_message(failure, ephemeral=True)
            return

        await self.panel.after_save(interaction, name, notice)


class CustomCommandPanel(BaseLayoutView):
    def __init__(
        self,
        *,
        author: discord.User | discord.Member,
        guild: discord.Guild,
        prefix: str,
        custom_commands: list[CustomCommandModel],
        selected: str | None = None,
    ) -> None:
        super().__init__(author=author)
        self.guild = guild
        self.prefix = prefix
        self.custom_commands = custom_commands
        self.selected = selected
        self.mode = "detail" if selected else "list"
        self.page = 0
        self.logs: list[str] = []
        self.confirm_delete = False
        self.build()

    def find(self, name: str | None) -> CustomCommandModel | None:
        return next(
            (command for command in self.custom_commands if command["name"] == name),
            None,
        )

    def build(self) -> None:
        self.clear_items()
        if self.mode == "detail" and self.find(self.selected) is None:
            self.mode, self.selected, self.confirm_delete = "list", None, False

        match self.mode:
            case "detail":
                items = self.detail_items()
            case "logs":
                items = self.logs_items()
            case _:
                items = self.list_items()
        self.add_item(discord.ui.Container(*items))

    def describe(self, command: CustomCommandModel) -> str:
        badges = []
        if not command.get("enabled", True):
            badges.append("disabled")
        if command.get("forced_disabled"):
            badges.append("auto-disabled")
        if command.get("regex", False):
            badges.append("regex")
        if not command.get("require_prefix", True):
            badges.append("no prefix")
        suffix = f" \N{MIDDLE DOT} {' \N{MIDDLE DOT} '.join(badges)}" if badges else ""
        return f"**`{trigger_text(command, self.prefix)}`**{suffix}\n-# {preview(command['response'])}"

    def list_items(self) -> list[discord.ui.Item]:
        pages = max(1, math.ceil(len(self.custom_commands) / PAGE_SIZE))
        self.page = max(0, min(self.page, pages - 1))
        chunk = self.custom_commands[self.page * PAGE_SIZE : (self.page + 1) * PAGE_SIZE]

        items: list[discord.ui.Item] = [
            discord.ui.TextDisplay(f"## Custom Commands\n-# {len(self.custom_commands)} total \N{MIDDLE DOT} prefix `{self.prefix}`"),
            discord.ui.Separator(),
        ]

        if not chunk:
            items.append(discord.ui.TextDisplay(CUSTOM_COMMAND_HELP.strip()))

        items.extend(
            discord.ui.Section(
                self.describe(command),
                accessory=PanelButton(
                    functools.partial(self.open_detail, command["name"]),
                    label="Manage",
                ),
            )
            for command in chunk
        )

        if pages > 1:
            items.append(
                discord.ui.ActionRow(
                    PanelButton(
                        self.previous_page,
                        label="\N{BLACK LEFT-POINTING TRIANGLE}",
                        disabled=self.page == 0,
                    ),
                    discord.ui.Button(label=f"{self.page + 1}/{pages}", disabled=True),
                    PanelButton(
                        self.next_page,
                        label="\N{BLACK RIGHT-POINTING TRIANGLE}",
                        disabled=self.page >= pages - 1,
                    ),
                )
            )

        items.append(discord.ui.Separator())
        items.append(
            discord.ui.ActionRow(
                PanelButton(self.create, label="Create", style=discord.ButtonStyle.green),
                CustomCommandVariablesButton(),
                CustomCommandExamplesButton(),
                PanelButton(self.show_logs, label="Logs"),
            )
        )
        return items

    def detail_items(self) -> list[discord.ui.Item]:
        command = self.find(self.selected)
        if TYPE_CHECKING:
            assert command is not None

        enabled = command.get("enabled", True)
        require_prefix = command.get("require_prefix", True)
        forced_disabled = bool(command.get("forced_disabled"))
        response = command["response"]
        shown = response if len(response) <= DETAIL_RESPONSE_LIMIT else f"{response[:DETAIL_RESPONSE_LIMIT]}\n\N{HORIZONTAL ELLIPSIS}"

        items: list[discord.ui.Item] = [
            discord.ui.TextDisplay(
                f"## `{trigger_text(command, self.prefix)}`\n"
                f"-# {'auto-disabled' if forced_disabled else ('enabled' if enabled else 'disabled')} \N{MIDDLE DOT} "
                f"{'requires the prefix' if require_prefix else 'triggers without a prefix'}"
            ),
            discord.ui.TextDisplay(f"```jinja\n{shown.replace('```', chr(39) * 3)}\n```"),
        ]
        error_lines = []
        last_error = command.get("last_error")
        last_error_at = command.get("last_error_at")
        forced_disabled_at = command.get("forced_disabled_at")
        if isinstance(last_error, str) and last_error:
            error_lines.append(f"**Last error:** {last_error[:300].replace('`', chr(39))}")
        if isinstance(last_error_at, dt.datetime):
            if last_error_at.tzinfo is None:
                last_error_at = last_error_at.replace(tzinfo=dt.UTC)
            error_lines.append(f"**Last error at:** {discord.utils.format_dt(last_error_at, 'F')}")
        if forced_disabled and isinstance(forced_disabled_at, dt.datetime):
            if forced_disabled_at.tzinfo is None:
                forced_disabled_at = forced_disabled_at.replace(tzinfo=dt.UTC)
            error_lines.append(f"**Auto-disabled at:** {discord.utils.format_dt(forced_disabled_at, 'F')}")
        if error_lines:
            items.append(discord.ui.TextDisplay("\n".join(error_lines)))

        roles = " ".join(f"<@&{role_id}>" for role_id in command["ignored_roles"])
        channels = " ".join(f"<#{channel_id}>" for channel_id in command["ignored_channels"])
        ignored = [
            text
            for text in (
                f"**Ignored roles:** {roles}" if roles else "",
                f"**Ignored channels:** {channels}" if channels else "",
            )
            if text
        ]
        if ignored:
            items.append(discord.ui.TextDisplay("\n".join(ignored)))

        items.append(discord.ui.Separator())
        if self.confirm_delete:
            items.append(discord.ui.TextDisplay("**Delete this command?** This can't be undone."))
            items.append(
                discord.ui.ActionRow(
                    PanelButton(
                        self.delete_confirmed,
                        label="Confirm delete",
                        style=discord.ButtonStyle.red,
                    ),
                    PanelButton(self.cancel_delete, label="Cancel"),
                )
            )
        else:
            toggle_label = "Re-enable" if forced_disabled else ("Disable" if enabled else "Enable")
            items.append(
                discord.ui.ActionRow(
                    PanelButton(
                        self.edit,
                        label="Edit",
                        style=discord.ButtonStyle.blurple,
                    ),
                    PanelButton(self.toggle, label=toggle_label),
                    PanelButton(
                        self.ask_delete,
                        label="Delete",
                        style=discord.ButtonStyle.red,
                    ),
                    PanelButton(self.back, label="Back"),
                )
            )
        return items

    def logs_items(self) -> list[discord.ui.Item]:
        recent = self.logs[-LOGS_SHOWN:][::-1]
        body = "\n".join(f"- {entry[:LOG_ENTRY_LIMIT]}" for entry in recent) or "*No activity yet.*"
        return [
            discord.ui.TextDisplay("## Recent activity"),
            discord.ui.TextDisplay(body),
            discord.ui.Separator(),
            discord.ui.ActionRow(
                PanelButton(self.back, label="Back"),
                PanelButton(
                    self.clear_logs,
                    label="Clear logs",
                    style=discord.ButtonStyle.red,
                    disabled=not self.logs,
                ),
            ),
        ]

    async def render(self, interaction: discord.Interaction[Bot], *, reload: bool = False) -> None:
        database = interaction.client.database
        if reload:
            self.custom_commands = await database.get_custom_commands(self.guild.id)
            if self.mode == "logs":
                self.logs = await database.get_custom_command_logs(guild_id=self.guild.id)

        self.build()
        if interaction.response.is_done():
            await interaction.edit_original_response(view=self)
        else:
            await interaction.response.edit_message(view=self)

    async def after_save(self, interaction: discord.Interaction[Bot], name: str, notice: str) -> None:
        self.mode, self.selected, self.confirm_delete = "detail", name, False
        cog = interaction.client.get_cog("Custom Commands")
        if isinstance(cog, CC):
            cog._invalidate_command_snapshot(self.guild.id)  # noqa: SLF001
        await self.render(interaction, reload=True)
        await interaction.followup.send(notice, ephemeral=True)

    async def open_detail(self, name: str, interaction: discord.Interaction[Bot]) -> None:
        self.mode, self.selected, self.confirm_delete = "detail", name, False
        await self.render(interaction)

    async def previous_page(self, interaction: discord.Interaction[Bot]) -> None:
        self.page -= 1
        await self.render(interaction)

    async def next_page(self, interaction: discord.Interaction[Bot]) -> None:
        self.page += 1
        await self.render(interaction)

    async def back(self, interaction: discord.Interaction[Bot]) -> None:
        self.mode, self.selected, self.confirm_delete = "list", None, False
        await self.render(interaction, reload=True)

    async def show_logs(self, interaction: discord.Interaction[Bot]) -> None:
        self.mode = "logs"
        await self.render(interaction, reload=True)

    async def clear_logs(self, interaction: discord.Interaction[Bot]) -> None:
        await interaction.client.database.clear_custom_command_logs(guild_id=self.guild.id)
        await self.render(interaction, reload=True)

    async def create(self, interaction: discord.Interaction[Bot]) -> None:
        await interaction.response.send_modal(CommandEditorModal(panel=self, guild=self.guild))

    async def edit(self, interaction: discord.Interaction[Bot]) -> None:
        command = self.find(self.selected)
        if command is None:
            await self.render(interaction, reload=True)
            return
        await interaction.response.send_modal(CommandEditorModal(panel=self, guild=self.guild, existing=command))

    async def toggle(self, interaction: discord.Interaction[Bot]) -> None:
        command = self.find(self.selected)
        if command is not None:
            if command.get("forced_disabled"):
                await interaction.client.database.edit_custom_command(
                    guild_id=self.guild.id,
                    name=command["name"],
                    enabled=True,
                    forced_disabled=False,
                )
            else:
                await interaction.client.database.edit_custom_command(
                    guild_id=self.guild.id,
                    name=command["name"],
                    enabled=not command.get("enabled", True),
                )
            cog = interaction.client.get_cog("Custom Commands")
            if isinstance(cog, CC):
                cog._invalidate_command_snapshot(self.guild.id)  # noqa: SLF001
        await self.render(interaction, reload=True)

    async def ask_delete(self, interaction: discord.Interaction[Bot]) -> None:
        self.confirm_delete = True
        await self.render(interaction)

    async def cancel_delete(self, interaction: discord.Interaction[Bot]) -> None:
        self.confirm_delete = False
        await self.render(interaction)

    async def delete_confirmed(self, interaction: discord.Interaction[Bot]) -> None:
        name = self.selected
        deleted = bool(name) and await interaction.client.database.delete_custom_command(guild_id=self.guild.id, name=name)
        if deleted:
            cog = interaction.client.get_cog("Custom Commands")
            if isinstance(cog, CC):
                cog._invalidate_command_snapshot(self.guild.id)  # noqa: SLF001
        self.mode, self.selected, self.confirm_delete = "list", None, False
        await self.render(interaction, reload=True)
        await interaction.followup.send(
            f"Custom command `{name}` has been deleted." if deleted else "That command no longer exists.",
            ephemeral=True,
        )


class CC(commands.Cog, name="Custom Commands", command_attrs={"hidden": True}):
    """Manage custom commands."""

    help_emoji = "\N{JIGSAW PUZZLE PIECE}"

    def __init__(self, bot: Bot) -> None:
        self.bot = bot
        self._cooldown_mapping = commands.CooldownMapping.from_cooldown(10, 10.0, commands.BucketType.guild)
        self._user_cooldown_mapping = commands.CooldownMapping.from_cooldown(3, 10.0, commands.BucketType.member)
        self._command_snapshot: dict[int, tuple[float, set[str], list[tuple[re2._Regexp, str]]]] = {}
        _log.debug("Cog loaded: %s", self.__class__.__name__)

    async def _command_triggers(self, guild_id: int) -> tuple[set[str], list[tuple[re2._Regexp, str]]]:
        """Return the runnable plain command names and compiled regex triggers of a guild (cached briefly)."""
        cached = self._command_snapshot.get(guild_id)
        now = time.monotonic()
        if cached is not None and now - cached[0] < COMMAND_SNAPSHOT_TTL_SECONDS:
            return cached[1], cached[2]

        names: set[str] = set()
        patterns: list[tuple[re2._Regexp, str]] = []
        for command in await self.bot.database.get_custom_commands(guild_id):
            if not command.get("enabled", True) or command.get("forced_disabled", False):
                continue
            if not command.get("regex", False):
                names.add(command["name"])
                continue
            try:
                patterns.append((compile_trigger_pattern(command["name"]), command["name"]))
            except ValueError:
                _log.warning("Skipping invalid regex custom command %r in guild %s", command["name"], guild_id)
        patterns.sort(key=lambda item: item[1])
        self._command_snapshot[guild_id] = (now, names, patterns)
        return names, patterns

    @staticmethod
    def _resolve_trigger(
        trigger: str,
        names: set[str],
        patterns: list[tuple[re2._Regexp, str]],
    ) -> tuple[str, re2._Match | None] | None:
        """Exact names win; otherwise the first regex (sorted by pattern) that matches the whole trigger."""
        if trigger in names:
            return trigger, None
        for pattern, command_name in patterns:
            if (match := pattern.fullmatch(trigger)) is not None:
                return command_name, match
        return None

    def _invalidate_command_snapshot(self, guild_id: int) -> None:
        self._command_snapshot.pop(guild_id, None)

    async def _find_command(self, guild_id: int, name: str) -> CustomCommandModel | None:
        """Look a command up by its stored name, falling back to the lowercased spelling (regex names keep their case)."""
        database = self.bot.database
        command = await database.get_custom_command(guild_id=guild_id, name=name)
        if command is None and name != name.lower():
            command = await database.get_custom_command(guild_id=guild_id, name=name.lower())
        return command

    async def open_panel(self, ctx: commands.Context[Bot], *, selected: str | None = None) -> None:
        if TYPE_CHECKING:
            assert ctx.guild is not None

        custom_commands = await self.bot.database.get_custom_commands(ctx.guild.id)
        layout = CustomCommandPanel(
            author=ctx.author,
            guild=ctx.guild,
            prefix=ctx.clean_prefix,
            custom_commands=custom_commands,
            selected=selected,
        )
        await ctx.reply(view=layout, allowed_mentions=discord.AllowedMentions.none())

    @commands.group(name="cc", aliases=["customcommand"], invoke_without_command=True)
    async def cc(self, ctx: commands.Context[Bot]) -> None:
        """Manage custom commands."""
        if ctx.invoked_subcommand is None:
            await ctx.send_help(ctx.command)

    @cc.command(name="manage")
    @commands.has_permissions(administrator=True)
    async def manage(self, ctx: commands.Context[Bot]) -> None:
        """Open the custom-command management panel."""
        await self.open_panel(ctx)

    @cc.command(name="logs", aliases=["log"])
    @commands.has_permissions(administrator=True)
    async def logs(self, ctx: commands.Context[Bot]) -> None:
        """View the custom command logs."""
        if TYPE_CHECKING:
            assert ctx.guild is not None

        logs = await self.bot.database.get_custom_command_logs(guild_id=ctx.guild.id)
        if not logs:
            await ctx.reply("No custom command logs found.")
            return

        embeds = [discord.Embed(description="\n".join(chunk), color=discord.Color.blue()) for chunk in discord.utils.as_chunks(logs[::-1], 10)]
        view = PaginationView(author=ctx.author, items=embeds)
        await view.start(ctx)

    @staticmethod
    def _match_variable(match: re2._Match | None) -> dict[str, object]:
        """Expose a regex match to templates as plain data: `match.trigger`, `match.groups` and `match.named`."""
        if match is None:
            return {"trigger": "", "groups": [], "named": {}}
        return {"trigger": match.group(0), "groups": list(match.groups(default="")), "named": match.groupdict(default="")}

    def prepare_context(self, ctx: commands.Context[Bot], match: re2._Match | None = None) -> dict[str, object]:
        if TYPE_CHECKING:
            assert ctx.guild is not None
            assert isinstance(ctx.author, discord.Member)

        internal_db = self.bot.database.cc_internal_database
        return {
            "channel": Channel(_channel=ctx.channel),
            "guild": Server(_guild=ctx.guild),
            "author": Member(_member=ctx.author),
            "message": Message(_message=ctx.message),
            "match": self._match_variable(match),
            "database": ServerDatabase(
                guild=ctx.guild,
                get_func=internal_db.get,
                set_func=internal_db.set,
                delete_func=internal_db.delete,
                exists_func=internal_db.exists,
                incr_func=internal_db.incr,
            ),
        }

    @staticmethod
    def _log_entry(message: discord.Message, name: str, *, error: str | None = None) -> str:
        author = discord.utils.escape_markdown(str(message.author))
        entry = f"{discord.utils.format_dt(message.created_at, 'R')} {author} (`{message.author.id}`) ran `{name}` in <#{message.channel.id}>"
        return f"{entry} - failed: {' '.join(error.split())[:200]}" if error else entry

    async def _render_custom_command(
        self,
        ctx: commands.Context[Bot],
        response: str,
        name: str,
        match: re2._Match | None = None,
    ) -> tuple[str | None, ActionQueue | None]:
        if TYPE_CHECKING:
            assert ctx.guild is not None
            assert isinstance(ctx.author, discord.Member)

        queue = ActionQueue(command_name=name, trigger_user_id=ctx.author.id)
        try:
            rendered = await render_sandboxed(response, action_queue=queue, **self.prepare_context(ctx, match))
            return rendered, queue
        except SandboxRenderError as error:
            _log.warning(
                "Custom command %r failed in guild %s",
                name,
                ctx.guild.id,
                exc_info=error,
            )
            reason = str(error)
            await self.bot.database.push_custom_command_log(
                guild_id=ctx.guild.id,
                log_entry=self._log_entry(ctx.message, name, error=reason),
            )
            static = isinstance(error, (SandboxTemplateSyntaxError, SandboxForbiddenSyntax))
            tripped = await self.bot.database.record_custom_command_error(
                guild_id=ctx.guild.id,
                name=name,
                response=response,
                user_id=ctx.author.id,
                reason=reason,
                static=static,
            )
            if tripped:
                _log.warning("Custom command %r was automatically disabled in guild %s", name, ctx.guild.id)

            if ctx.author.guild_permissions.administrator:
                content = f"```ansi\n{Fore.BLUE}Error while rendering cc id: {name}\n{Fore.RED}{reason[:1200].replace('```', chr(39) * 3)}```"
            else:
                content = "This custom command is currently broken. An admin can check `cc logs` for details."
            try:
                await ctx.reply(content, allowed_mentions=discord.AllowedMentions.none())
            except (discord.Forbidden, discord.HTTPException) as send_error:
                _log.info("Could not send custom-command render error in guild %s: %s", ctx.guild.id, send_error)
            return None, None
        except (discord.HTTPException, OSError, RuntimeError) as error:
            _log.warning("Environmental custom-command render failure in guild %s: %s", ctx.guild.id, error)
            if ctx.author.guild_permissions.administrator:
                await ctx.reply(
                    "This custom command could not run because a service or Discord API is unavailable.",
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            return None, None

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:  # noqa: PLR0911, PLR0912
        if message.guild is None or message.author.bot or not message.content or not isinstance(message.author, discord.Member):
            return

        context = await self.bot.get_context(message)
        if context.command is not None:
            return

        prefixed = context.prefix is not None and bool(context.invoked_with)
        word = context.invoked_with if prefixed else message.content.split(maxsplit=1)[0]
        trigger = (word or "").lower()
        if not trigger or len(trigger) > MAX_TRIGGER_LENGTH:
            return
        names, patterns = await self._command_triggers(message.guild.id)
        resolved = self._resolve_trigger(trigger, names, patterns)
        if resolved is None:
            return
        name, matched_trigger = resolved

        if not await self.bot.database.is_custom_command_runnable(guild_id=message.guild.id, name=name):
            return

        require_prefix = await self.bot.database.does_custom_command_require_prefix(guild_id=message.guild.id, name=name)
        if require_prefix and not prefixed:
            return

        ignored_channels = await self.bot.database.get_custom_command_ignored_channels(guild_id=message.guild.id, name=name)
        ignored_roles = await self.bot.database.get_custom_command_ignored_roles(guild_id=message.guild.id, name=name)

        channel = message.channel
        channel_ids = {
            channel.id,
            getattr(channel, "parent_id", None),
            getattr(channel, "category_id", None),
        }
        if channel_ids.intersection(ignored_channels):
            return
        if any(role.id in ignored_roles for role in message.author.roles):
            return

        user_bucket = self._user_cooldown_mapping.get_bucket(message)
        retry_after = user_bucket.update_rate_limit() if user_bucket is not None else None
        if retry_after:
            _log.info(
                "Custom command '%s' invoked too quickly by user %s in guild %s.",
                name,
                message.author.id,
                message.guild.id,
            )
            return
        bucket = self._cooldown_mapping.get_bucket(message)
        retry_after = bucket.update_rate_limit() if bucket is not None else None
        if retry_after:
            _log.info(
                "Custom command '%s' invoked too quickly in guild %s (%s). Retry after %.2f seconds.",
                name,
                message.guild.name,
                message.guild.id,
                retry_after,
            )
            return

        response = await self.bot.database.get_custom_command_response(guild_id=message.guild.id, name=name)
        if response is None:
            return

        rendered, queue = await self._render_custom_command(context, response, name, matched_trigger)
        if rendered is None:
            return

        cleaned = rendered.strip()
        if not cleaned:
            return
        if len(cleaned) > DISCORD_MESSAGE_LIMIT:
            cleaned = f"{cleaned[:1999]}\N{HORIZONTAL ELLIPSIS}"
        if queue is not None:
            try:
                action_errors = await queue.execute()
            except (discord.Forbidden, discord.HTTPException) as error:
                _log.warning("Custom command action failed environmentally in guild %s: %s", message.guild.id, error)
                action_errors = []
            for error in action_errors:
                _log.warning("Custom command action failed in guild %s: %s", message.guild.id, error)
        try:
            await message.channel.send(cleaned, allowed_mentions=discord.AllowedMentions.none())
        except (discord.Forbidden, discord.HTTPException) as error:
            _log.info("Could not send custom command %r in guild %s: %s", name, message.guild.id, error)
            return

        await self.bot.database.record_custom_command_success(guild_id=message.guild.id, name=name)

    @cc.command(name="edit")
    @commands.has_permissions(administrator=True)
    async def edit_custom_command(
        self,
        ctx: commands.Context[Bot],
        name: Annotated[str, commands.clean_content] = commands.parameter(description="The name of the custom command to edit."),
    ) -> None:
        """Edit an existing custom command."""
        if TYPE_CHECKING:
            assert ctx.guild is not None

        command = await self._find_command(ctx.guild.id, name)
        if command is None:
            await ctx.reply(f"No command with the name `{name}` exists.")
            return

        await self.open_panel(ctx, selected=command["name"])

    @cc.command(name="delete")
    @commands.has_permissions(administrator=True)
    async def delete_custom_command(
        self,
        ctx: commands.Context[Bot],
        name: Annotated[str, commands.clean_content] = commands.parameter(description="The name of the custom command to delete."),
    ) -> None:
        """Delete an existing custom command."""
        if TYPE_CHECKING:
            assert ctx.guild is not None

        command = await self._find_command(ctx.guild.id, name)
        if command is None:
            await ctx.reply(f"No command with the name `{name}` exists.")
            return

        name = command["name"]
        result = await self.bot.database.delete_custom_command(guild_id=ctx.guild.id, name=name)
        if not result:
            await ctx.reply(f"No command with the name `{name}` exists.")
            return
        self._invalidate_command_snapshot(ctx.guild.id)

        await ctx.reply(f"Command `{name}` deleted.")

    @cc.command(name="rename")
    @commands.has_permissions(administrator=True)
    async def rename_custom_command(
        self,
        ctx: commands.Context[Bot],
        old_name: Annotated[str, commands.clean_content] = commands.parameter(description="The current name of the custom command."),
        new_name: Annotated[str, commands.clean_content] = commands.parameter(description="The new name for the custom command."),
    ) -> None:
        """Rename an existing custom command."""
        if TYPE_CHECKING:
            assert ctx.guild is not None

        new_name = new_name.lower()
        if not VALID_COMMAND_NAME.match(new_name):
            await ctx.reply(f"`{new_name}` is not a valid command name. Use only letters, numbers, underscores, and hyphens.")
            return

        command = await self._find_command(ctx.guild.id, old_name)
        if command is None:
            await ctx.reply(f"No command with the name `{old_name}` exists.")
            return

        if command.get("regex", False):
            await ctx.reply("Regex commands can't be renamed. Delete it and create a new one instead.")
            return
        old_name = command["name"]

        if command.get("require_prefix", True) and self.bot.get_command(new_name) is not None:
            await ctx.reply(f"`{new_name}` is already a bot command. Please choose a different name.")
            return

        result = await self.bot.database.rename_custom_command(guild_id=ctx.guild.id, old_name=old_name, new_name=new_name)
        if not result:
            await ctx.reply(f"Failed to rename `{old_name}` to `{new_name}`. The new name may already be taken.")
            return
        self._invalidate_command_snapshot(ctx.guild.id)

        await ctx.reply(f"Command `{old_name}` has been renamed to `{new_name}`.")


async def setup(bot: Bot) -> None:
    await bot.add_cog(CC(bot))
