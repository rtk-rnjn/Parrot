# core/help.py

from __future__ import annotations

import asyncio
import contextlib
import inspect
import itertools
import os
import urllib.parse
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol, get_args, get_origin, override

import arrow
import discord
import pygit2
from discord.ext import commands
from dotenv import load_dotenv
from rapidfuzz import fuzz, process
from yarl import URL

from .utils import BaseLayoutView, NoticeLayout, PaginationControls, human_join, truncate
from .utils.paginator import GotoPageModal

if TYPE_CHECKING:

    class ButtonHandler[BotT: commands.Bot | commands.AutoShardedBot](Protocol):
        async def __call__(self, interaction: discord.Interaction[BotT]) -> None: ...


load_dotenv(verbose=True)

__all__ = ("Help",)

BOT_OWNER_ID = int(os.getenv("OWNER_ID") or 0)
FLAG_LIMIT = 1500
COMMANDS_PER_PAGE = 8
SELECT_LIMIT = 25
COMMIT_COUNT = 3
COMMIT_SUMMARY_LIMIT = 50
SUGGESTION_COUNT = 3
MAX_TEXT = 3800
DEFAULT_EMOJI = "\N{PACKAGE}"
DOT = " \N{MIDDLE DOT} "

USAGE_LEGEND = (
    "1. `<argument>` required"
    "\n"
    "2. `[argument]` optional"
    "\n"
    "3. `[argument=value]` optional with a default"
    "\n"
    "4. `[arguments...]` several allowed\n"
    "-# Members, roles and channels can be given as a mention, a name or an ID. Do not type the brackets."
)

PERMISSION_NAMES = {
    "administrator": "Administrator",
    "manage_guild": "Manage Server",
    "moderate_members": "Timeout Members",
    "manage_emojis_and_stickers": "Manage Expressions",
    "external_emojis": "Use External Emoji",
    "use_external_emojis": "Use External Emoji",
    "mention_everyone": "Mention @everyone",
    "send_tts_messages": "Send TTS Messages",
    "use_application_commands": "Use Application Commands",
    "view_audit_log": "View Audit Log",
}

BUCKET_NAMES = {
    commands.BucketType.default: "for everyone",
    commands.BucketType.user: "per user",
    commands.BucketType.guild: "per server",
    commands.BucketType.channel: "per channel",
    commands.BucketType.member: "per member",
    commands.BucketType.category: "per category",
    commands.BucketType.role: "per role",
}


repo = pygit2.Repository(".git")
_remote_url = repo.remotes["origin"]

remote_url = URL(_remote_url.url) if _remote_url.url else URL("https://github.com/rtk-rnjn/Parrot")

REPO_SLUG = remote_url.path.lstrip("/").removesuffix(".git")
REPO_URL = str(remote_url.with_scheme("https").with_user(None).with_password(None).with_host("github.com").with_path(f"/{REPO_SLUG}"))


@dataclass(slots=True)
class Category:
    """A help menu entry: one or more cogs that share a ``help_category`` name."""

    name: str
    emoji: str
    description: str
    commands: list[commands.Command] = field(default_factory=list)

    @property
    def total(self) -> int:
        return sum(count_commands(command) for command in self.commands)


def walk_commands(command: commands.Command):
    """Yield ``command`` and every nested subcommand, hidden ones included."""
    yield command
    if isinstance(command, commands.Group):
        for child in sorted(command.commands, key=lambda child: child.name):
            yield from walk_commands(child)


def count_commands(command: commands.Command, *, include_hidden: bool = False) -> int:
    if not isinstance(command, commands.Group):
        return 1
    return 1 + sum(count_commands(child, include_hidden=include_hidden) for child in command.commands if include_hidden or not child.hidden)


def category_name(cog: commands.Cog) -> str:
    return getattr(cog, "help_category", None) or cog.qualified_name


def build_categories(
    mapping: dict[commands.Cog | None, list[commands.Command]],
) -> list[Category]:
    grouped: dict[str, Category] = {}
    for cog, cog_commands in mapping.items():
        if cog is None or not cog_commands:
            continue

        name = category_name(cog)
        description = getattr(cog, "help_description", None) or cog.description or ""
        category = grouped.get(name)
        if category is None:
            grouped[name] = Category(
                name,
                getattr(cog, "help_emoji", DEFAULT_EMOJI),
                description,
                list(cog_commands),
            )
            continue

        category.commands.extend(cog_commands)
        if cog.qualified_name == name:
            category.emoji = getattr(cog, "help_emoji", category.emoji)
            category.description = description or category.description

    for category in grouped.values():
        category.commands.sort(key=lambda command: command.qualified_name)
    return sorted(grouped.values(), key=lambda category: category.name.lower())


def permission_label(flag: str) -> str:
    return PERMISSION_NAMES.get(flag, flag.replace("_", " ").title())


def permission_list(perms: dict[str, bool]) -> str:
    return human_join(
        [f"**{permission_label(flag)}**" for flag, wanted in perms.items() if wanted],
        final="and",
    )


def flag_converter_of(annotation: Any) -> type[commands.FlagConverter] | None:
    """The FlagConverter subclass behind a parameter annotation, looking through Optional[...]."""
    if inspect.isclass(annotation) and issubclass(annotation, commands.FlagConverter):
        return annotation
    for arg in get_args(annotation):
        found = flag_converter_of(arg)
        if found is not None:
            return found
    return None


def type_label(annotation: Any) -> str:
    """Short, human readable type name: Member, text, int or str, list[Member] -> Member ..."""
    origin = get_origin(annotation)
    args = [arg for arg in get_args(annotation) if arg is not type(None) and arg is not Ellipsis]
    if origin is Literal:
        return " | ".join(map(str, args))
    if args:  # Optional[X], X | Y, list[X], tuple[X, X] ...
        return " or ".join(dict.fromkeys(type_label(arg) for arg in args))
    return getattr(annotation, "__name__", str(annotation))


def flag_syntax(converter: type[commands.FlagConverter]) -> tuple[str, str]:
    # These two attributes are set by FlagConverter's metaclass but are not public API,
    # hence the getattr defaults (docs: default prefix is none, default delimiter is ':').
    prefix = getattr(converter, "__commands_flag_prefix__", "")
    delimiter = getattr(converter, "__commands_flag_delimiter__", ":")
    return prefix, delimiter


def flag_lines(converter: type[commands.FlagConverter]) -> list[str]:
    prefix, delimiter = flag_syntax(converter)
    flags = sorted(converter.get_flags().values(), key=lambda flag: not flag.positional)  # positional first

    lines: list[str] = []
    for flag in flags:
        value = f"<{type_label(flag.annotation)}>"
        usage = value if flag.positional else f"{prefix}{flag.name}{delimiter}{value}"

        if flag.required:
            status = ["required"]
        elif flag.default is None or callable(flag.default):  # callables take ctx, so no static value to show
            status = ["optional"]
        else:
            status = [f"optional, defaults to `{flag.default}`"]

        if flag.positional:
            status.append("positional, no name needed")
        if flag.aliases:
            status.append("aliases: " + ", ".join(f"`{prefix}{alias}`" for alias in flag.aliases))
        if flag.max_args < 0:
            status.append("can be repeated")
        elif flag.max_args > 1:
            status.append(f"up to {flag.max_args} times")

        text = f"`{usage}`" + (f" - {flag.description}" if flag.description else "")
        lines.append(f"{text} ({'; '.join(status)})")
    return lines


def flag_section(command: commands.Command) -> str | None:
    for parameter in command.clean_params.values():
        converter = flag_converter_of(parameter.annotation)
        if converter is None:
            continue
        prefix, delimiter = flag_syntax(converter)
        hint = f"-# Written as `{prefix}name{delimiter}value`, in any order"
        if getattr(converter, "__commands_flag_case_insensitive__", False):
            hint += ", names are not case sensitive"
        return truncate(
            "### Flags\n" + hint + "\n" + "\n".join(flag_lines(converter)),
            FLAG_LIMIT,
        )
    return None


FIXED_CHECKS = {
    "is_owner": "Bot owner only",
    "guild_only": "Servers only",
    "dm_only": "Direct messages only",
    "is_nsfw": "NSFW channels only",
}
PERMISSION_CHECKS = {
    "has_permissions": "You need",
    "has_guild_permissions": "You need",
    "bot_has_permissions": "Bot needs",
    "bot_has_guild_permissions": "Bot needs",
}


def permission_requirement(check: Any) -> tuple[str, list[str]] | None:
    """For a permission check, return ``(subject, [labels])``; ``None`` for any other check."""
    kind = getattr(check, "__qualname__", "").partition(".")[0]
    subject = PERMISSION_CHECKS.get(kind)
    if subject is None:
        return None

    try:
        closure = inspect.getclosurevars(check).nonlocals
    except TypeError, ValueError:
        return None

    perms = closure.get("perms") or {}
    return subject, [permission_label(flag) for flag, wanted in perms.items() if wanted]


def describe_check(check: Any) -> str | None:
    """Turn a non-permission built-in check into a sentence, or ``None`` if unknown."""
    kind = getattr(check, "__qualname__", "").partition(".")[0]
    if kind in FIXED_CHECKS:
        return FIXED_CHECKS[kind]

    try:
        closure = inspect.getclosurevars(check).nonlocals
    except TypeError, ValueError:
        return None

    if kind == "has_role":
        return f"You need the **{closure.get('item')}** role"
    if kind == "has_any_role":
        return f"You need one of these roles: {human_join([f'**{item}**' for item in closure.get('items', ())])}"
    return None


def bucket_name(kind: object) -> str:
    return BUCKET_NAMES.get(kind, "") if isinstance(kind, commands.BucketType) else ""


def describe_cooldown(command: commands.Command) -> str | None:
    cooldown = command._buckets._cooldown  # noqa: SLF001
    if cooldown is None:
        return None
    uses = "once" if cooldown.rate == 1 else f"{cooldown.rate} times"
    return f"Usable {uses} every {cooldown.per:g} seconds {bucket_name(command._buckets.type)}".rstrip()  # noqa: SLF001


def describe_concurrency(command: commands.Command) -> str | None:
    limit = command._max_concurrency  # noqa: SLF001
    if limit is None:
        return None
    return f"Only {limit.number} at a time {bucket_name(limit.per)}".rstrip()


def requirements(command: commands.Command) -> list[str]:
    """Permissions, cooldowns and other limits, including those inherited from parent groups."""
    lines: list[str] = []
    permissions: dict[str, set[str]] = {}  # "You need" / "Bot needs" -> merged permission labels

    node: commands.Command | None = command
    while node is not None:
        for check in node.checks:
            found = permission_requirement(check)
            if found is not None:
                subject, labels = found
                permissions.setdefault(subject, set()).update(labels)
            else:
                text = describe_check(check)
                if text and text not in lines:
                    lines.append(text)
        node = node.parent  # type: ignore[assignment]

    for subject, labels in permissions.items():
        if labels:
            lines.insert(
                0,
                f"{subject} {human_join([f'**{label}**' for label in sorted(labels)], final='and')}",
            )

    lines.extend(text for text in (describe_cooldown(command), describe_concurrency(command)) if text)
    return lines


def argument_lines(command: commands.Command) -> list[str]:
    lines: list[str] = []
    for name, parameter in command.clean_params.items():
        if flag_converter_of(parameter.annotation) is not None:
            continue

        label = f"`{parameter.displayed_name or name}`"
        if parameter.required:
            status = "required"
        elif parameter.displayed_default:
            status = f"optional, defaults to `{parameter.displayed_default}`"
        else:
            status = "optional"
        description = parameter.description
        lines.append(f"{label} - {description} ({status})" if description else f"{label} ({status})")
    return lines


def is_hidden(command: commands.Command) -> bool:
    node: commands.Command | None = command
    while node is not None and False is False:  # noqa: PLR0133
        if node.hidden:
            return True
        node = node.parent  # type: ignore[assignment]
    return False


def source_search_url(query: str) -> str:
    return "https://github.com/search?type=code&q=" + urllib.parse.quote_plus(f"repo:{REPO_SLUG} {query}")


def subcommands_of(command: commands.Command, *, include_hidden: bool = False) -> list[commands.Command]:
    if not isinstance(command, commands.Group):
        return []
    return sorted(
        (child for child in command.commands if include_hidden or not child.hidden),
        key=lambda child: child.name,
    )


class HelpView[BotT: commands.Bot | commands.AutoShardedBot](BaseLayoutView):
    """The interactive help menu: a home page, one page per category and one per command."""

    def __init__(
        self,
        help_command: Help,
        categories: list[Category],
        *,
        include_hidden: bool = False,
    ) -> None:
        super().__init__(help_command.context.author, timeout=180)
        self.help_command: Help[BotT] = help_command
        self.ctx: commands.Context[BotT] = help_command.context
        self.categories = categories
        self.include_hidden = include_hidden
        self.revealed: Category | None = None
        self.category: Category | None = None
        self.command: commands.Command | None = None
        self.page = 0
        self.sub_page = 0

        self.container = discord.ui.Container(accent_colour=discord.Colour.blurple())
        self.add_item(self.container)

    @property
    def prefix(self) -> str:
        return self.ctx.clean_prefix

    def category_for(self, command: commands.Command) -> Category | None:
        root = command.root_parent or command
        if root.cog is None:
            return None
        name = category_name(root.cog)
        if self.revealed is not None and self.revealed.name == name:
            return self.revealed
        return next(
            (category for category in self.categories if category.name == name),
            None,
        )

    async def show_home(self) -> None:
        self.category = None
        self.command = None
        self.page = 0
        await asyncio.to_thread(self.render)

    async def show_category(self, category: Category, *, page: int = 0) -> None:
        self.category = category
        self.command = None
        self.page = page
        await asyncio.to_thread(self.render)

    async def show_command(self, command: commands.Command, *, sub_page: int = 0) -> None:
        self.category = self.category_for(command)
        self.command = command
        self.sub_page = sub_page
        await asyncio.to_thread(self.render)

    def subcommand_page(self, command: commands.Command) -> tuple[list[commands.Command], int, int]:
        """Return ``(subcommands on this page, total subcommands, page count)`` and clamp ``sub_page``."""
        children = subcommands_of(command, include_hidden=self.include_hidden)
        pages = max(1, -(-len(children) // COMMANDS_PER_PAGE))
        self.sub_page = min(self.sub_page, pages - 1)
        start = self.sub_page * COMMANDS_PER_PAGE
        return children[start : start + COMMANDS_PER_PAGE], len(children), pages

    async def edit(self, interaction: discord.Interaction[BotT]) -> None:
        await interaction.response.edit_message(view=self)

    async def close_help(self, interaction: discord.Interaction[BotT]) -> None:
        self.stop()
        if self.message is not None:
            with contextlib.suppress(discord.HTTPException):
                await self.message.delete(delay=0)
        elif interaction.response.is_done():
            with contextlib.suppress(discord.HTTPException):
                await interaction.delete_original_response()

    def page_controls(
        self,
        current_index: int,
        total_pages: int,
        change_page: Callable[[int], Awaitable[None]],
        *,
        quit_button: discord.ui.Button | None = None,
    ) -> PaginationControls:
        async def change(interaction: discord.Interaction[BotT], index: int) -> None:
            await change_page(index)
            await self.edit(interaction)

        async def first(interaction: discord.Interaction[BotT]) -> None:
            await change(interaction, 0)

        async def previous(interaction: discord.Interaction[BotT]) -> None:
            await change(interaction, current_index - 1)

        async def following(interaction: discord.Interaction[BotT]) -> None:
            await change(interaction, current_index + 1)

        async def last(interaction: discord.Interaction[BotT]) -> None:
            await change(interaction, total_pages - 1)

        async def goto(interaction: discord.Interaction[BotT]) -> None:
            modal = GotoPageModal(max_page=total_pages, current_page=current_index + 1)

            async def on_submit(interaction: discord.Interaction[BotT]) -> None:
                value = modal.page_input.value
                if value is None:
                    return
                try:
                    page_number = int(value.strip())
                except ValueError:
                    await interaction.response.send_message("Invalid page number. Please enter a valid integer.", ephemeral=True)
                    return
                if not 1 <= page_number <= total_pages:
                    await interaction.response.send_message(f"Page number must be between 1 and {total_pages}.", ephemeral=True)
                    return
                await change(interaction, page_number - 1)

            modal.on_submit = on_submit
            await interaction.response.send_modal(modal)

        return PaginationControls(
            callbacks={
                "first": first,
                "previous": previous,
                "next": following,
                "last": last,
                "skip": goto,
                "quit": self.close_help,
            },
            current_index=current_index,
            total_pages=total_pages,
            buttons={"quit": quit_button} if quit_button is not None else None,
        )

    def render(self) -> None:
        self.container.clear_items()
        if self.command is not None:
            self.render_command(self.command)
        elif self.category is not None:
            self.render_category(self.category)
        else:
            self.render_home()

    def button(
        self,
        label: str,
        handler: ButtonHandler,
        *,
        emoji: str | None = None,
        style: discord.ButtonStyle = discord.ButtonStyle.secondary,
        disabled: bool = False,
    ):
        button = discord.ui.Button(label=label, emoji=emoji, style=style, disabled=disabled)
        button.callback = handler
        return button

    def home_button(self) -> discord.ui.Button:
        async def go_home(interaction: discord.Interaction[BotT]) -> None:
            await self.show_home()
            await self.edit(interaction)

        return self.button(
            "Home",
            go_home,
            emoji="\N{HOUSE BUILDING}",
            style=discord.ButtonStyle.primary,
        )

    def header(self, lines: str, *, close_as_quit: bool = False) -> discord.ui.Button | None:
        bot_name = self.ctx.bot.user.name if self.ctx.bot.user is not None else "Bot"
        header = discord.ui.TextDisplay(f"## {bot_name} Help\n-# {lines}")
        close_button = discord.ui.Button(style=discord.ButtonStyle.danger, emoji="\N{NEGATIVE SQUARED CROSS MARK}")
        close_button.callback = self.close_help
        if close_as_quit:
            self.container.add_item(header)
            return close_button
        self.container.add_item(discord.ui.Section(header, accessory=close_button))
        return None

    def category_selects(self) -> None:
        for chunk in itertools.batched(self.categories, SELECT_LIMIT, strict=False):
            options = [
                discord.SelectOption(
                    label=category.name[:100],
                    value=category.name,
                    description=truncate(category.description, 100) or None,
                    emoji=category.emoji,
                    default=self.category is not None and category.name == self.category.name,
                )
                for category in chunk
            ]
            placeholder = (
                f"Categories {chunk[0].name[0].upper()}\N{EN DASH}{chunk[-1].name[0].upper()}"
                if len(self.categories) > SELECT_LIMIT
                else "Pick a category"
            )
            select = discord.ui.Select(placeholder=placeholder, options=options)

            async def pick(
                interaction: discord.Interaction[BotT],
                select: discord.ui.Select = select,
            ) -> None:
                chosen = next(
                    (category for category in self.categories if category.name == select.values[0]),
                    None,
                )
                if chosen is not None:
                    await self.show_category(chosen)
                await self.edit(interaction)

            select.callback = pick
            self.container.add_item(discord.ui.ActionRow(select))

    def render_home(self) -> None:
        total = sum(category.total for category in self.categories)
        self.header(
            f"`{self.prefix}help <command>` explains a command"
            + DOT
            + f"`{self.prefix}help <category>` lists a category"
            + DOT
            + f"{total} commands in {len(self.categories)} categories"
        )
        self.category_selects()
        self.container.add_item(discord.ui.Separator())

        overview = "\n".join(f"{category.emoji} **{category.name}** - {category.description or 'No description.'}" for category in self.categories)
        self.container.add_item(discord.ui.TextDisplay(truncate(overview, MAX_TEXT // 2)))
        self.container.add_item(discord.ui.Separator())
        self.container.add_item(discord.ui.TextDisplay(f"### Reading usage\n{USAGE_LEGEND}"))

        footer = [f"Made by <@{BOT_OWNER_ID}>"]
        started_at: datetime | None = None
        if hasattr(self.ctx.bot, "started_at"):
            started_at = self.ctx.bot.started_at  # pyright: ignore[reportAttributeAccessIssue]
        if started_at:
            footer.append(f"online since {discord.utils.format_dt(started_at, 'R')}")

        self.container.add_item(discord.ui.TextDisplay("-# " + DOT.join(footer)))
        commits = self.help_command.recent_commits(seperator="\n")
        if commits:
            self.container.add_item(discord.ui.TextDisplay(f"### Recent commits\n{commits}"))

    def render_category(self, category: Category) -> None:
        pages = max(1, -(-len(category.commands) // COMMANDS_PER_PAGE))
        self.page = min(self.page, pages - 1)
        shown = category.commands[self.page * COMMANDS_PER_PAGE : (self.page + 1) * COMMANDS_PER_PAGE]

        close_button = self.header(
            f"`{self.prefix}help <command>` explains a command" + DOT + f"{category.total} commands in this category",
            close_as_quit=True,
        )
        self.category_selects()
        self.container.add_item(discord.ui.Separator())

        lines = [
            f"## {category.emoji} {category.name}",
            f"-# {category.description}" if category.description else "",
        ]
        for command in shown:
            extra = f" (+{count_commands(command, include_hidden=self.include_hidden) - 1})" if isinstance(command, commands.Group) else ""
            lines.append(f"`{self.prefix}{command.qualified_name}`{extra} - {command.short_doc or 'No description.'}")
        self.container.add_item(discord.ui.TextDisplay(truncate("\n".join(line for line in lines if line), MAX_TEXT)))

        options = [
            discord.SelectOption(
                label=command.qualified_name[:100],
                value=str(index),
                description=truncate(command.short_doc, 100) or None,
            )
            for index, command in enumerate(shown)
        ]
        select = discord.ui.Select(placeholder="Pick a command for details", options=options)

        async def pick(interaction: discord.Interaction[BotT]) -> None:
            await self.show_command(shown[int(select.values[0])])
            await self.edit(interaction)

        select.callback = pick
        self.container.add_item(discord.ui.ActionRow(select))

        async def change_category_page(index: int) -> None:
            await self.show_category(category, page=index)

        self.page_controls(self.page, pages, change_category_page, quit_button=close_button).add_to(self.container)
        self.container.add_item(discord.ui.ActionRow(self.home_button()))

    def command_text(self, command: commands.Command) -> str:
        sections: list[str] = []
        meta = [self.category.name if self.category else "Uncategorised"]
        if isinstance(command, commands.HybridCommand | commands.HybridGroup):
            meta.append(f"also `/{command.qualified_name}`")
        sections.append(f"## {self.prefix}{command.qualified_name}\n-# {DOT.join(meta)}")
        sections.append(f"### Usage\n`{self.help_command.get_command_signature(command)}`")

        arguments = argument_lines(command)
        if arguments:
            sections.append("### Arguments\n" + "\n".join(arguments))

        flags = flag_section(command)
        if flags:
            sections.append(flags)

        needs = requirements(command)
        sections.append("### Requirements\n" + ("\n".join(f"\N{BULLET} {line}" for line in needs) if needs else "No special permissions."))
        if command.aliases:
            sections.append("### Aliases\n" + ", ".join(f"`{alias}`" for alias in command.aliases))

        examples = command.extras.get("examples")
        if isinstance(examples, list | tuple) and examples:
            sections.append("### Examples\n" + "\n".join(f"`{self.prefix}{example}`" for example in examples))

        shown, total, pages = self.subcommand_page(command)
        if shown:
            title = f"### Subcommands ({total})" if pages == 1 else f"### Subcommands (page {self.sub_page + 1} of {pages}, {total} total)"
            sections.append(title + "\n" + "\n".join(f"`{child.name}` - {child.short_doc or 'No description.'}" for child in shown))

        # The description gets whatever room the structured sections leave.
        reserved = sum(len(section) + 1 for section in sections)
        description = truncate(
            (command.help or command.short_doc or "No description.").strip(),
            max(200, MAX_TEXT - reserved),
        )
        sections.insert(1, description)
        return "\n".join(sections)

    def render_command(self, command: commands.Command) -> None:
        self.container.add_item(discord.ui.TextDisplay(self.command_text(command)))
        self.container.add_item(discord.ui.Separator())

        shown, _, pages = self.subcommand_page(command)
        if shown:
            options = [
                discord.SelectOption(
                    label=child.name[:100],
                    value=str(index),
                    description=truncate(child.short_doc, 100) or None,
                )
                for index, child in enumerate(shown)
            ]
            select = discord.ui.Select(placeholder="Open a subcommand", options=options)

            async def pick(interaction: discord.Interaction[BotT]) -> None:
                await self.show_command(shown[int(select.values[0])])
                await self.edit(interaction)

            select.callback = pick
            self.container.add_item(discord.ui.ActionRow(select))

            if pages > 1:

                async def change_subcommand_page(index: int) -> None:
                    self.sub_page = index
                    await asyncio.to_thread(self.render)

                self.page_controls(self.sub_page, pages, change_subcommand_page).add_to(self.container)

        async def back(interaction: discord.Interaction[BotT]) -> None:
            if command.parent is not None:
                siblings = subcommands_of(command.parent, include_hidden=self.include_hidden)  # type: ignore[arg-type]
                index = siblings.index(command) if command in siblings else 0
                await self.show_command(command.parent, sub_page=index // COMMANDS_PER_PAGE)  # type: ignore[arg-type]
            elif self.category is not None:
                await self.show_category(self.category)
            else:
                await self.show_home()
            await self.edit(interaction)

        back_label = (
            f"Back to {command.full_parent_name}" if command.parent is not None else f"Back to {self.category.name}" if self.category else "Back"
        )
        self.container.add_item(
            discord.ui.ActionRow(
                self.button(back_label, back, emoji="\N{BLACK LEFT-POINTING TRIANGLE}"),
                self.home_button(),
            )
        )


class HiddenNoticeView[BotT: commands.Bot | commands.AutoShardedBot](BaseLayoutView):
    """Tells the invoker that something hidden exists, with a button that reveals its help after all."""

    def __init__(
        self,
        help_command: Help[BotT],
        *,
        body: str,
        title: str,
        command: commands.Command | None,
        cog: commands.Cog | None,
    ) -> None:
        super().__init__(help_command.context.author, timeout=180)
        self.help_command = help_command
        self.command = command
        self.cog = cog

        button = discord.ui.Button(
            label="Show help anyway",
            style=discord.ButtonStyle.secondary,
            emoji="\N{EYES}",
        )
        button.callback = self.reveal
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(f"### {title}\n{body}"),
                discord.ui.ActionRow(button),
                accent_colour=discord.Colour.blurple(),
            )
        )

    async def reveal(self, interaction: discord.Interaction[BotT]) -> None:
        """Swap in the full help for the hidden target only; menus and the front page stay visible-only."""
        view = await self.help_command.view(include_hidden=True)
        if self.cog is not None:
            view.revealed = await self.help_command.hidden_category(self.cog)
        if self.command is not None:
            if self.command.cog is not None:
                view.revealed = await self.help_command.hidden_category(self.command.cog)
            await view.show_command(self.command)
        elif view.revealed is not None:
            await view.show_category(view.revealed)
        else:
            await view.show_home()
        view.message = interaction.message
        self.stop()
        await interaction.response.edit_message(view=view)


class Help[BotT: commands.Bot | commands.AutoShardedBot](commands.HelpCommand):
    context: commands.Context[BotT]

    def __init__(self) -> None:
        super().__init__(
            command_attrs={
                "help": "Browse every command by category, or look one up by name.",
                "aliases": ["h", "commands"],
                "hidden": True,
            }
        )

    def get_command_signature(self, command: commands.Command) -> str:
        return f"{self.context.clean_prefix}{command.qualified_name} {command.signature}".strip()

    def recent_commits(self, seperator: str = ", ") -> str | None:
        if not Path(".git").is_dir():
            return None
        try:
            repo = pygit2.Repository(".git")
            commits = itertools.islice(repo.walk(repo.head.target), COMMIT_COUNT)
            return seperator.join(self.format_commit(commit) for commit in commits) or None
        except pygit2.GitError:
            return None

    @staticmethod
    def format_commit(commit: pygit2.Commit) -> str:
        summary = truncate(commit.message.partition("\n")[0], COMMIT_SUMMARY_LIMIT)
        when = arrow.Arrow.fromtimestamp(commit.commit_time).datetime
        return f"[`{str(commit.id)[:7]}`]({REPO_URL}/commit/{commit.id}) {summary} ({discord.utils.format_dt(when, 'R')})"

    async def categories(self) -> list[Category]:
        mapping = self.get_bot_mapping()
        filtered = {cog: await self.filter_commands(cog_commands, sort=True) for cog, cog_commands in mapping.items()}
        return build_categories(filtered)

    async def hidden_category(self, cog: commands.Cog) -> Category | None:
        """A category for one cog with its hidden commands included, kept out of the menus."""
        previous = self.show_hidden
        self.show_hidden = True
        try:
            cog_commands = await self.filter_commands(cog.get_commands(), sort=True)
        finally:
            self.show_hidden = previous
        categories = build_categories({cog: cog_commands})
        return categories[0] if categories else None

    async def view(self, *, include_hidden: bool = False) -> HelpView[BotT]:
        """The menus always list visible categories only; ``include_hidden`` only affects subcommand listings."""
        return HelpView(self, await self.categories(), include_hidden=include_hidden)

    async def reply(self, view: HelpView) -> None:
        view.message = await self.context.reply(view=view)

    @override
    async def command_callback(self, ctx: commands.Context[BotT], /, *, command: str | None = None) -> None:
        if command is not None:
            view = await self.view()
            wanted = command.casefold()
            category = next(
                (category for category in view.categories if category.name.casefold() == wanted),
                None,
            )
            if category is not None:
                await view.show_category(category)
                await self.reply(view)
                return
        await super().command_callback(ctx, command=command)

    @override
    async def send_bot_help(self, _mapping: Mapping[commands.Cog | None, list[commands.Command]]) -> None:
        view = await self.view()
        await view.show_home()
        await self.reply(view)

    async def send_hidden_notice(
        self,
        name: str,
        *,
        command: commands.Command | None = None,
        cog: commands.Cog | None = None,
    ) -> None:
        """Hidden commands and categories are acknowledged but not documented, unless the invoker insists."""
        category = cog is not None
        label = f"**{name}**" if category else f"`{self.context.clean_prefix}{name}`"
        body = (
            f"{label} exists, but it is hidden and Bot does not document hidden {'categories' if category else 'commands'}.\n"
            f"The source code is public: [browse the repository]({REPO_URL}) or [search for it]({source_search_url(name)})."
        )
        view = HiddenNoticeView(
            self,
            body=body,
            title="Hidden category" if category else "Hidden command",
            command=command,
            cog=cog,
        )
        view.message = await self.context.reply(view=view)

    async def send_cog_help(self, cog: commands.Cog) -> None:
        if not any(not command.hidden for command in cog.get_commands()):
            await self.send_hidden_notice(cog.qualified_name, cog=cog)
            return

        view = await self.view()
        name = category_name(cog)
        category = next(
            (category for category in view.categories if category.name == name),
            None,
        )
        if category is None:
            await self.send_error_message(f"There is nothing you can use in **{cog.qualified_name}**.")
            return
        await view.show_category(category)
        await self.reply(view)

    async def send_group_help(self, group: commands.Group) -> None:
        await self.send_command_help(group)

    async def send_command_help(self, command: commands.Command) -> None:
        if is_hidden(command):
            await self.send_hidden_notice(command.qualified_name, command=command)
            return

        view = await self.view()
        await view.show_command(command)
        await self.reply(view)

    def suggestions(self, query: str) -> str:
        bot = self.context.bot
        names = [command.qualified_name for command in bot.walk_commands() if not is_hidden(command)]
        names += [category_name(cog) for cog in bot.cogs.values() if any(not command.hidden for command in cog.get_commands())]

        matches = process.extract(
            query,
            dict.fromkeys(names),
            processor=str.casefold,
            scorer=fuzz.WRatio,
            limit=SUGGESTION_COUNT,
            score_cutoff=60,
        )
        if not matches:
            return ""

        prefix = self.context.clean_prefix
        return "\nDid you mean " + human_join([f"`{prefix}help {name}`" for name, _score, _idx in matches]) + "?"

    @override
    def command_not_found(self, string: str, /) -> str:
        return f"No command or category called **{discord.utils.escape_markdown(string)}**.{self.suggestions(string)}"

    @override
    def subcommand_not_found(self, command: commands.Command[Any, ..., Any], string: str, /) -> str:
        if isinstance(command, commands.Group) and command.commands:
            return f"**{command.qualified_name}** has no subcommand called **{discord.utils.escape_markdown(string)}**.{self.suggestions(f'{command.qualified_name} {string}')}"
        return f"**{command.qualified_name}** has no subcommands."

    async def send_error_message(self, error: str) -> None:
        await self.context.reply(view=NoticeLayout.error(error, title="Help"))
