from __future__ import annotations

from collections.abc import Callable
from types import CoroutineType
from typing import TYPE_CHECKING, Any, Self, cast

import discord
from discord.ext import commands

from .views import BaseLayoutView, BaseView

if TYPE_CHECKING:
    from typing import Protocol

    class ButtonCallback[Bot: commands.Bot | commands.AutoShardedBot](Protocol):
        async def __call__(self, interaction: discord.Interaction[Bot]) -> None: ...

type LayoutItem = discord.ui.Item[discord.ui.LayoutView]


class GotoPageModal(discord.ui.Modal, title="Go to Page"):
    def __init__(self, *, max_page: int, current_page: int) -> None:
        super().__init__()

        self.page_input = discord.ui.TextInput[Self](
            label="Page Number",
            placeholder=f"Enter a page number between 1 and {max_page} (inclusive)",
            required=True,
            default=str(current_page),
            max_length=len(str(max_page)),
            min_length=1,
        )
        self.add_item(self.page_input)


class PaginationControls[Bot: commands.Bot | commands.AutoShardedBot, ViewT: discord.ui.View | discord.ui.LayoutView]:
    def __init__(
        self,
        *,
        callbacks: dict[str, ButtonCallback[Bot]],
        current_index: int,
        total_pages: int,
        hide_skip_button: bool = False,
        hide_quit_button: bool = False,
        buttons: dict[str, discord.ui.Button[ViewT]] | None = None,
    ) -> None:
        self.buttons = buttons or {}
        self.first_button = self._button(
            "first", emoji="\N{BLACK LEFT-POINTING DOUBLE TRIANGLE}", style=discord.ButtonStyle.secondary, callbacks=callbacks
        )
        self.previous_button = self._button("previous", label="…", style=discord.ButtonStyle.primary, callbacks=callbacks)
        self.current_button = self._button("current", label="1 / 1", style=discord.ButtonStyle.secondary, callbacks=callbacks)
        self.next_button = self._button("next", label="…", style=discord.ButtonStyle.primary, callbacks=callbacks)
        self.last_button = self._button(
            "last", emoji="\N{BLACK RIGHT-POINTING DOUBLE TRIANGLE}", style=discord.ButtonStyle.secondary, callbacks=callbacks
        )
        self.skip_button = (
            self._button("skip", label="Go to Page", style=discord.ButtonStyle.primary, callbacks=callbacks) if not hide_skip_button else None
        )
        self.quit_button = (
            self._button("quit", label="Quit Pagination", style=discord.ButtonStyle.danger, callbacks=callbacks) if not hide_quit_button else None
        )
        self.update(current_index, total_pages)

    def _button(
        self,
        name: str,
        *,
        style: discord.ButtonStyle,
        callbacks: dict[str, ButtonCallback[Bot]],
        label: str | None = None,
        emoji: str | None = None,
    ) -> discord.ui.Button[ViewT]:
        button = self.buttons.get(name)
        if button is None:
            button = discord.ui.Button[ViewT](label=label, emoji=emoji, style=style)
            if name in callbacks:
                button.callback = callbacks[name]
        else:
            button.label = label
            button.emoji = emoji
            button.style = style
        return button

    def update(self, current_index: int, total_pages: int) -> None:
        self.first_button.disabled = current_index == 0
        self.previous_button.label = str(current_index) if current_index > 0 else "…"
        self.previous_button.disabled = current_index == 0
        self.current_button.label = f"{current_index + 1} / {total_pages}"
        self.current_button.disabled = True
        self.next_button.label = str(current_index + 2) if current_index < total_pages - 1 else "…"
        self.next_button.disabled = current_index >= total_pages - 1
        self.last_button.disabled = current_index >= total_pages - 1
        if self.skip_button is not None:
            self.skip_button.disabled = total_pages <= 1

    def add_to(self, view: discord.ui.View | discord.ui.LayoutView | discord.ui.Container[discord.ui.LayoutView]) -> None:
        buttons = (self.first_button, self.previous_button, self.current_button, self.next_button, self.last_button)
        additional = [button for button in (self.skip_button, self.quit_button) if button is not None]

        if isinstance(view, discord.ui.LayoutView | discord.ui.Container):
            # In this branch the buttons belong to a LayoutView, which ViewT can't express.
            view.add_item(discord.ui.ActionRow(*cast("tuple[discord.ui.Button[discord.ui.LayoutView], ...]", buttons)))
            if additional:
                view.add_item(discord.ui.ActionRow(*cast("list[discord.ui.Button[discord.ui.LayoutView]]", additional)))
            return

        for button in buttons:
            button.row = 0
            if not any(item is button for item in view.children):
                view.add_item(button)
        for button in additional:
            button.row = 1
            if not any(item is button for item in view.children):
                view.add_item(button)


class PaginationMixin[
    PageT: discord.Embed | list[LayoutItem],
    Bot: commands.Bot | commands.AutoShardedBot,
    ViewT: discord.ui.View | discord.ui.LayoutView,
]:
    """Shared pagination behaviour for pagination views."""

    message: discord.Message | None = None
    author: discord.User | discord.Member
    hide_quit_button: bool
    hide_skip_button: bool

    current_index: int
    items: list[PageT]

    def _setup_pagination_buttons(self) -> None:
        self.pagination_controls = PaginationControls[Bot, ViewT](
            callbacks={
                "first": self.first_page_callback,
                "previous": self.previous_page_callback,
                "next": self.next_page_callback,
                "last": self.last_page_callback,
                "skip": self.goto_page_callback,
                "quit": self.quit_pagination_callback,
            },
            current_index=self.current_index,
            total_pages=len(self.items),
            hide_skip_button=self.hide_skip_button,
            hide_quit_button=self.hide_quit_button,
        )
        self.first_button = self.pagination_controls.first_button
        self.previous_button = self.pagination_controls.previous_button
        self.current_button = self.pagination_controls.current_button
        self.next_button = self.pagination_controls.next_button
        self.last_button = self.pagination_controls.last_button
        self.skip_button = self.pagination_controls.skip_button
        self.quit_pagination_button = self.pagination_controls.quit_button

    @property
    def current_page_label(self) -> str:
        return f"{self.current_index + 1} / {len(self.items)}"

    @property
    def previous_page_label(self) -> str:
        return f"{self.current_index}" if self.current_index > 0 else "\N{HORIZONTAL ELLIPSIS}"

    @property
    def next_page_label(self) -> str:
        return f"{self.current_index + 2}" if self.current_index < len(self.items) - 1 else "\N{HORIZONTAL ELLIPSIS}"

    @property
    def _is_first_page(self) -> bool:
        return self.current_index == 0

    @property
    def _is_last_page(self) -> bool:
        return self.current_index == len(self.items) - 1

    def _update_pagination_buttons(self) -> None:
        self.pagination_controls.update(self.current_index, len(self.items))

    async def _change_page(self, interaction: discord.Interaction[Bot], index: int) -> None:
        if index == self.current_index:
            return

        self.current_index = index
        await self.update_page(interaction)

    async def previous_page_callback(self, interaction: discord.Interaction[Bot]) -> None:
        if not self._is_first_page:
            await self._change_page(interaction, self.current_index - 1)

    async def next_page_callback(self, interaction: discord.Interaction[Bot]) -> None:
        if not self._is_last_page:
            await self._change_page(interaction, self.current_index + 1)

    async def first_page_callback(self, interaction: discord.Interaction[Bot]) -> None:
        if not self._is_first_page:
            await self._change_page(interaction, 0)

    async def last_page_callback(self, interaction: discord.Interaction[Bot]) -> None:
        if not self._is_last_page:
            await self._change_page(interaction, len(self.items) - 1)

    async def goto_page_callback(self, interaction: discord.Interaction[Bot]) -> None:
        modal = GotoPageModal(max_page=len(self.items), current_page=self.current_index + 1)
        modal.on_submit = self.goto_page_modal_callback(modal)

        await interaction.response.send_modal(modal)

    def goto_page_modal_callback(
        self, modal: GotoPageModal
    ) -> Callable[[discord.Interaction[Bot]], CoroutineType[Any, Any, None]]:
        async def callback(interaction: discord.Interaction[Bot]) -> None:
            value = modal.page_input.value

            try:
                page_number = int(value.strip())
            except ValueError:
                await interaction.response.send_message(
                    "Invalid page number. Please enter a valid integer.",
                    ephemeral=True,
                )
                return

            if not 1 <= page_number <= len(self.items):
                await interaction.response.send_message(
                    f"Page number must be between 1 and {len(self.items)}.",
                    ephemeral=True,
                )
                return

            await self._change_page(interaction, page_number - 1)

        return callback

    async def quit_pagination_callback(self, interaction: discord.Interaction[Bot]) -> None:
        assert isinstance(self, discord.ui.View | discord.ui.LayoutView), "PaginationMixin must be used with a View or LayoutView."

        await interaction.response.defer()
        if interaction.message is not None:
            await interaction.message.delete(delay=0)
        self.stop()

    async def update_page(self, interaction: discord.Interaction[Bot]) -> None:
        raise NotImplementedError

    async def append_page(self, item: PageT) -> None:
        if TYPE_CHECKING:
            assert isinstance(self, discord.ui.View | discord.ui.LayoutView), "PaginationMixin must be used with a View or LayoutView."

        self.items.append(item)
        self._update_pagination_buttons()

        if hasattr(self, "message") and self.message is not None:
            await self.message.edit(view=self)

    async def pop_page(self, index: int | None) -> None:
        if TYPE_CHECKING:
            assert isinstance(self, discord.ui.View | discord.ui.LayoutView), "PaginationMixin must be used with a View or LayoutView."

        if index is None:
            index = self.current_index

        if not 0 <= index < len(self.items):
            msg = "Page index out of range."
            raise IndexError(msg)

        self.items.pop(index)

        if self.current_index >= len(self.items):
            self.current_index = max(0, len(self.items) - 1)

        self._update_pagination_buttons()

        if hasattr(self, "message") and self.message is not None:
            await self.message.edit(view=self)

    async def start(self, ctx: commands.Context[Bot], **kwargs: Any) -> discord.Message:
        current_page = self.items[self.current_index]

        if isinstance(current_page, discord.Embed) and isinstance(self, discord.ui.View):
            self.message = await ctx.reply(embed=current_page, view=self, **kwargs)

        elif isinstance(self, discord.ui.LayoutView):
            self.message = await ctx.reply(view=self, **kwargs)

        else:
            error_message = f"{type(self).__name__} must be used with a discord.ui.View for embeds or a discord.ui.LayoutView for items."
            raise TypeError(error_message)

        return self.message


class PaginationView[Bot: commands.Bot | commands.AutoShardedBot](PaginationMixin[discord.Embed, Bot, discord.ui.View], BaseView):
    def __init__(
        self,
        *,
        author: discord.User | discord.Member,
        items: list[discord.Embed],
        hide_skip_button: bool = False,
        hide_quit_button: bool = False,
        timeout: float | None = None,
    ) -> None:
        super().__init__(author=author, timeout=timeout)

        self.items = items
        self.author = author
        self.current_index = 0

        self.hide_quit_button = hide_quit_button
        self.hide_skip_button = hide_skip_button

        self._setup_pagination_buttons()

        self.pagination_controls.add_to(self)

    async def update_page(self, interaction: discord.Interaction[Bot]) -> None:
        self._update_pagination_buttons()

        await interaction.response.edit_message(embed=self.items[self.current_index], view=self)

    @classmethod
    def from_string_list(
        cls,
        *,
        author: discord.User | discord.Member,
        items: list[str],
        chunk_size: int = 10,
        embed_callback: Callable[[discord.Embed], discord.Embed] | None = None,
        **kwargs: Any,
    ) -> Self:
        if not items:
            msg = "Items list cannot be empty."
            raise ValueError(msg)

        embeds: list[discord.Embed] = []

        for index, chunk in enumerate(discord.utils.as_chunks(items, chunk_size)):
            description = ""
            for i, item in enumerate(chunk, start=index * chunk_size + 1):
                description += f"{i}. {item}\n"

            embed = discord.Embed(description=description)
            if embed_callback is not None:
                embed = embed_callback(embed)
            embeds.append(embed)

        return cls(author=author, items=embeds, **kwargs)


class PaginationLayout[Bot: commands.Bot | commands.AutoShardedBot](PaginationMixin[list[LayoutItem], Bot, discord.ui.LayoutView], BaseLayoutView):
    def __init__(
        self,
        author: discord.User | discord.Member,
        *,
        header: LayoutItem,
        footer: LayoutItem,
        items: list[list[LayoutItem]],
        hide_skip_button: bool = False,
        hide_quit_button: bool = False,
        timeout: float | None = None,
    ) -> None:
        super().__init__(author=author, timeout=timeout)

        if not items:
            msg = "Items list cannot be empty."
            raise ValueError(msg)

        self.author = author
        self.hide_skip_button = hide_skip_button
        self.hide_quit_button = hide_quit_button

        self.header = header
        self.footer = footer
        self.items = items
        self.current_index = 0

        self._setup_pagination_buttons()

        self.container = discord.ui.Container[discord.ui.LayoutView]()
        self._update_container()

        self.add_item(self.container)
        self.pagination_controls.add_to(self)

    def _update_container(self) -> None:
        self.container.clear_items()
        self.container.add_item(self.header)
        self.container.add_item(discord.ui.Separator())

        for item in self.items[self.current_index]:
            self.container.add_item(item)

        self.container.add_item(discord.ui.Separator())
        self.container.add_item(self.footer)

    async def update_page(self, interaction: discord.Interaction[Bot]) -> None:
        self._update_container()
        self._update_pagination_buttons()

        await interaction.response.edit_message(view=self)
