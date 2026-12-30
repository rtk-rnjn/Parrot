from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING

import aiohttp
import discord
from discord.ext import commands

from core.utils import BaseLayoutView, NoticeLayout, format_count, truncate
from core.utils.date import HumanDate
from core.utils.paginator import PaginationLayout

from .client import HackerNewsClient
from .utils import (
    COMMENT_PREVIEW,
    FEEDS,
    HN_COLOUR,
    MAX_BUTTON_URL,
    NO_MENTIONS,
    PAGE_SIZE,
    USERNAME_RE,
    VIEW_TIMEOUT,
    CommentItem,
    NewsItem,
    StoryItem,
    _clean,
    _escape,
    _is_http,
    _meta,
    _network_error,
    _safe_url,
    _timestamp,
    _user_tzinfo,
    html_to_markdown,
    item_url,
    parse_item_id,
    story_text,
    user_url,
)

if TYPE_CHECKING:
    from core import Bot


class SearchModal(discord.ui.Modal, title="Search Hacker News"):
    query = discord.ui.TextInput(
        label="Search for",
        placeholder="e.g. rust async runtime",
        max_length=100,
    )
    since = discord.ui.TextInput(
        label="Posted since (optional)",
        placeholder="e.g. 1 January 2024, 2024-06-01 or May '25",
        required=False,
        max_length=40,
    )

    def __init__(self, hub: HackerNewsHub) -> None:
        super().__init__()
        self.hub = hub

    async def on_submit(self, interaction: discord.Interaction[Bot]) -> None:
        await self.hub.search(interaction, self.query.value, self.since.value)


class ItemModal(discord.ui.Modal, title="Open an item"):
    target = discord.ui.TextInput(
        label="Item ID or link",
        placeholder="8863 or news.ycombinator.com/item?id=8863",
        max_length=200,
    )

    def __init__(self, hub: HackerNewsHub) -> None:
        super().__init__()
        self.hub = hub

    async def on_submit(self, interaction: discord.Interaction[Bot]) -> None:
        try:
            item_id = parse_item_id(self.target.value)
        except commands.BadArgument as error:
            await interaction.response.send_message(view=NoticeLayout.error(str(error)), ephemeral=True)
            return
        await self.hub.open_item(interaction, item_id)


class UserModal(discord.ui.Modal, title="Look up a user"):
    username = discord.ui.TextInput(
        label="Username (case-sensitive)",
        placeholder="e.g. pg",
        min_length=2,
        max_length=15,
    )

    def __init__(self, hub: HackerNewsHub) -> None:
        super().__init__()
        self.hub = hub

    async def on_submit(self, interaction: discord.Interaction[Bot]) -> None:
        name = self.username.value.strip()
        if not USERNAME_RE.fullmatch(name):
            await interaction.response.send_message(
                view=NoticeLayout.error("That isn't a valid Hacker News username."),
                ephemeral=True,
            )
            return
        await self.hub.lookup_user(interaction, name)


class ItemView[Item: NewsItem | StoryItem | CommentItem](BaseLayoutView):
    """A single story, job, poll or comment."""

    def __init__(
        self,
        author: discord.Member | discord.User,
        client: HackerNewsClient,
        item: Item,
    ) -> None:
        super().__init__(author, timeout=VIEW_TIMEOUT)
        self.client = client
        self.item = item

        kind = item.get("type", "story")
        discussion = item_url(item["id"])
        url = item.get("url")

        if kind == "comment":
            heading = f"### Comment by {_escape(item.get('by', 'unknown'))}"
        else:
            title = _clean(item.get("title", "(untitled)"), 250)
            link = url if url and _is_http(url) else discussion
            heading = f"### [{title}]({_safe_url(link)})"

        container = discord.ui.Container[ItemView](
            discord.ui.TextDisplay(f"{heading}\n-# {_meta(item)}"),
            accent_colour=HN_COLOUR,
        )

        item_text = item.get("text")
        if item_text:
            container.add_item(discord.ui.Separator())
            container.add_item(discord.ui.TextDisplay(truncate(html_to_markdown(item_text), 1800)))

        buttons: list[discord.ui.Button] = []
        if url and _is_http(url) and len(url) <= MAX_BUTTON_URL:
            buttons.append(discord.ui.Button(label="Article", url=url))
        buttons.append(
            discord.ui.Button(
                label="View on HN" if kind == "comment" else "Discussion",
                url=discussion,
            )
        )
        if kind == "comment" and item.get("parent"):
            buttons.append(discord.ui.Button(label="Parent", url=item_url(item["parent"])))  # pyright: ignore[reportGeneralTypeIssues]
        if item.get("kids"):
            replies = discord.ui.Button(
                label="Replies" if kind == "comment" else "Top comments",
                emoji="\N{SPEECH BALLOON}",
                style=discord.ButtonStyle.secondary,
            )
            replies.callback = self.show_comments
            buttons.append(replies)

        container.add_item(discord.ui.Separator())
        container.add_item(discord.ui.ActionRow(*buttons))
        self.add_item(container)

    async def show_comments(self, interaction: discord.Interaction[Bot]) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)

        try:
            comments = await self.client.items(self.item.get("kids", [])[:COMMENT_PREVIEW])
        except (aiohttp.ClientError, TimeoutError):
            await _network_error(interaction)
            return

        if not comments:
            await interaction.followup.send(
                view=NoticeLayout.info("There's nothing here yet."),
                ephemeral=True,
            )
            return

        blocks = [
            f"**{_escape(comment.get('by', 'unknown'))}** \N{MIDDLE DOT} {_timestamp(comment)}\n{truncate(html_to_markdown(comment.get('text', '')), 600)}"
            for comment in comments
        ]
        await interaction.followup.send(
            view=NoticeLayout.info(
                "\n\n".join(blocks),
                title="Replies" if self.item.get("type") == "comment" else "Top comments",
            ),
            ephemeral=True,
            allowed_mentions=NO_MENTIONS,
        )


class HackerNewsHub(PaginationLayout):
    """The whole Hacker News experience in one message.

    A feed select, a paged story list, and buttons that open modals for search, items and users.
    Story pages use the shared paginator; this class only swaps the pages when the content changes.
    """

    def __init__(self, author: discord.Member | discord.User, client: HackerNewsClient) -> None:
        super().__init__(
            author,
            header=discord.ui.TextDisplay("### Hacker News"),
            footer=discord.ui.TextDisplay("-# Data from the Hacker News API \N{MIDDLE DOT} cached for 5 minutes"),
            items=[[discord.ui.TextDisplay("Loading\N{HORIZONTAL ELLIPSIS}")]],
            timeout=VIEW_TIMEOUT,
            hide_quit_button=True,
            hide_skip_button=True,
        )
        self.client = client

        self.feed_select = discord.ui.Select(
            placeholder="Browse a feed\N{HORIZONTAL ELLIPSIS}",
            options=[
                discord.SelectOption(
                    label=feed.title,
                    value=key,
                    description=feed.description,
                    emoji=feed.emoji,
                )
                for key, feed in FEEDS.items()
            ],
        )
        self.feed_select.callback = self.on_feed_select

        search = discord.ui.Button(
            label="Search",
            emoji="\N{LEFT-POINTING MAGNIFYING GLASS}",
            style=discord.ButtonStyle.primary,
        )
        search.callback = self.on_search_button
        open_item = discord.ui.Button(
            label="Open item",
            emoji="\N{LINK SYMBOL}",
            style=discord.ButtonStyle.secondary,
        )
        open_item.callback = self.on_item_button
        lookup = discord.ui.Button(
            label="User",
            emoji="\N{BUST IN SILHOUETTE}",
            style=discord.ButtonStyle.secondary,
        )
        lookup.callback = self.on_user_button

        self.add_item(discord.ui.ActionRow(self.feed_select))
        self.add_item(discord.ui.ActionRow(search, open_item, lookup))

    def _details_button(self, item_id: int) -> discord.ui.Button:
        button = discord.ui.Button(label="Details", style=discord.ButtonStyle.secondary)

        async def callback(interaction: discord.Interaction[Bot]) -> None:
            await self.open_item(interaction, item_id)

        button.callback = callback
        return button

    def _build_pages(self, stories: list[NewsItem], empty: str) -> list[list[discord.ui.Item]]:
        if not stories:
            return [[discord.ui.TextDisplay(empty)]]

        pages: list[list[discord.ui.Item]] = []
        for start in range(0, len(stories), PAGE_SIZE):
            page: list[discord.ui.Item] = []
            for rank, story in enumerate(stories[start : start + PAGE_SIZE], start=start + 1):
                if page:
                    page.append(discord.ui.Separator())
                page.append(
                    discord.ui.Section(
                        discord.ui.TextDisplay(story_text(rank, story)),
                        accessory=self._details_button(story["id"]),
                    )
                )
            pages.append(page)
        return pages

    def set_stories(
        self,
        header: str,
        stories: list[NewsItem],
        feed: str | None,
        *,
        empty: str = "Nothing to show.",
    ) -> None:
        """Replace what the hub shows. The caller is responsible for editing the message afterwards."""
        assert isinstance(self.header, discord.ui.TextDisplay)

        self.header.content = header
        self.items = self._build_pages(stories, empty)
        self.current_index = 0

        self._update_container()
        self._update_pagination_buttons()
        if self.skip_button is not None:
            self.skip_button.disabled = len(self.items) <= 1

        for option in self.feed_select.options:
            option.default = option.value == feed

    async def on_feed_select(self, interaction: discord.Interaction[Bot]) -> None:
        feed = self.feed_select.values[0]
        await interaction.response.defer()

        try:
            stories = await self.client.stories(feed)
        except (aiohttp.ClientError, TimeoutError):
            await _network_error(interaction)
            return

        self.set_stories(f"### Hacker News \N{MIDDLE DOT} {FEEDS[feed].title}", stories, feed)
        await interaction.edit_original_response(view=self)

    async def on_search_button(self, interaction: discord.Interaction[Bot]) -> None:
        await interaction.response.send_modal(SearchModal(self))

    async def on_item_button(self, interaction: discord.Interaction[Bot]) -> None:
        await interaction.response.send_modal(ItemModal(self))

    async def on_user_button(self, interaction: discord.Interaction[Bot]) -> None:
        await interaction.response.send_modal(UserModal(self))

    async def search(self, interaction: discord.Interaction[Bot], query: str, since_text: str) -> None:
        query = query.strip()

        since: dt.datetime | None = None
        if since_text.strip():
            try:
                since = await self._parse_since(interaction, since_text)
            except commands.BadArgument as error:
                await interaction.response.send_message(view=NoticeLayout.error(str(error)), ephemeral=True)
                return

        await interaction.response.defer()
        try:
            stories = await self.client.search(query, since=since)
        except (aiohttp.ClientError, TimeoutError):
            await _network_error(interaction)
            return

        shown = _escape(truncate(query, 80))
        subtitle = f"Results for **{shown}**"
        if since is not None:
            subtitle += f" since {discord.utils.format_dt(since, style='D')}"

        self.set_stories(
            f"### Hacker News \N{MIDDLE DOT} Search\n-# {subtitle}",
            stories,
            None,
            empty=f"No stories matched **{shown}**.",
        )
        await interaction.edit_original_response(view=self)

    @staticmethod
    async def _parse_since(interaction: discord.Interaction[Bot], text: str) -> dt.datetime:
        parsed = HumanDate(
            text,
            now=interaction.created_at,
            tzinfo=await _user_tzinfo(interaction),
            prefer="past",
        )
        if parsed.remaining:
            leftover = truncate(parsed.remaining.replace("`", "'"), 40)
            msg = f"I didn't understand `{leftover}` after the date."
            raise commands.BadArgument(msg)
        if parsed.datetime > interaction.created_at:
            msg = "That date is in the future."
            raise commands.BadArgument(msg)
        return parsed.datetime

    async def open_item(self, interaction: discord.Interaction[Bot], item_id: int) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)

        try:
            item = await self.client.item(item_id)
        except (aiohttp.ClientError, TimeoutError):
            await _network_error(interaction)
            return

        if item is None or item.get("deleted") or item.get("dead"):
            await interaction.followup.send(
                view=NoticeLayout.warning("I couldn't find that item, or it was deleted."),
                ephemeral=True,
            )
            return

        view = ItemView(interaction.user, self.client, item)
        view.message = await interaction.followup.send(view=view, ephemeral=True, allowed_mentions=NO_MENTIONS, wait=True)

    async def lookup_user(self, interaction: discord.Interaction[Bot], username: str) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)

        try:
            user = await self.client.user(username)
        except (aiohttp.ClientError, TimeoutError):
            await _network_error(interaction)
            return

        if user is None:
            await interaction.followup.send(
                view=NoticeLayout.warning("I couldn't find that user. Usernames are case-sensitive."),
                ephemeral=True,
            )
            return

        created = dt.datetime.fromtimestamp(user["created"], dt.UTC)
        lines = [
            f"**Karma:** {format_count(user.get('karma', 0))}",
            f"**Joined:** {discord.utils.format_dt(created, style='D')} ({discord.utils.format_dt(created, style='R')})",
            f"**Posts and comments:** {format_count(len(user.get('submitted', [])))}",
        ]
        about = user.get("about")
        if about:
            lines.append(f"\n{truncate(html_to_markdown(about), 1000)}")
        lines.append(f"\n[View profile]({user_url(user['id'])})")

        await interaction.followup.send(
            view=NoticeLayout.info("\n".join(lines), title=_escape(user["id"])),
            ephemeral=True,
            allowed_mentions=NO_MENTIONS,
        )
