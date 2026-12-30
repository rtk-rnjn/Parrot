from __future__ import annotations

import datetime as dt
import html
import logging
import re
from typing import TYPE_CHECKING, Literal, NamedTuple, NotRequired, TypedDict
from urllib.parse import urlparse

import discord
from discord.ext import commands

from core.utils import NoticeLayout, format_count, truncate

if TYPE_CHECKING:
    from core import Bot

_log = logging.getLogger(__name__)


class NewsItem(TypedDict):
    id: int
    type: str
    title: str
    score: int
    descendants: int
    time: int
    url: NotRequired[str]
    by: NotRequired[str]


class StoryItem(NewsItem):
    text: NotRequired[str]
    kids: NotRequired[list[int]]


class CommentItem(NewsItem):
    text: str
    parent: int
    kids: NotRequired[list[int]]


class UserItem(TypedDict):
    id: str
    created: int
    karma: int
    about: NotRequired[str]


API_URL = "https://hacker-news.firebaseio.com/v0"
ALGOLIA_URL = "https://hn.algolia.com/api/v1"
SITE_URL = "https://news.ycombinator.com"

HN_COLOUR = discord.Colour(0xFF6600)
NO_MENTIONS = discord.AllowedMentions.none()


class Feed(NamedTuple):
    endpoint: str
    title: str
    emoji: str
    description: str


FEEDS: dict[str, Feed] = {
    "top": Feed(
        "topstories",
        "Top stories",
        "\N{FIRE}",
        "What's on the front page right now",
    ),
    "new": Feed("newstories", "New", "\N{SQUARED NEW}", "The newest submissions"),
    "best": Feed("beststories", "Best", "\N{TROPHY}", "Highest-voted recent stories"),
    "ask": Feed(
        "askstories",
        "Ask HN",
        "\N{BLACK QUESTION MARK ORNAMENT}",
        "Questions for the community",
    ),
    "show": Feed("showstories", "Show HN", "\N{EYES}", "Projects people have made"),
    "jobs": Feed("jobstories", "Jobs", "\N{BRIEFCASE}", "Jobs from YC companies"),
}

PAGE_SIZE = 5
MAX_STORIES = 30
COMMENT_PREVIEW = 3
VIEW_TIMEOUT = 300
FEED_TTL = 300
ITEM_TTL = 300
USER_TTL = 600
MAX_CACHE_ENTRIES = 2000
MAX_BUTTON_URL = 512

USERNAME_RE = re.compile(r"[A-Za-z0-9_-]{2,15}")
ITEM_ID_RE = re.compile(r"[?&]id=(\d+)")


def item_url(item_id: int) -> str:
    return f"{SITE_URL}/item?id={item_id}"


def user_url(username: str) -> str:
    return f"{SITE_URL}/user?id={username}"


def parse_item_id(argument: str) -> int:
    """Accept a bare item ID or a news.ycombinator.com item link."""
    argument = argument.strip().strip("<>")
    if argument.isdecimal():
        return int(argument)
    parsed = urlparse(argument)
    if parsed.hostname == "news.ycombinator.com" and parsed.path == "/item":
        item_id_match = ITEM_ID_RE.search(argument)
        if item_id_match:
            return int(item_id_match[1])
    msg = "Give me an item ID or a `news.ycombinator.com/item?id=...` link."
    raise commands.BadArgument(msg)


def _escape(text: str) -> str:
    """Escape markdown and mentions in text that comes from Hacker News."""
    text = re.sub(r"([\\*_~|`\[\]])", r"\\\1", text)
    return discord.utils.escape_mentions(text)


def _clean(text: str, limit: int) -> str:
    return _escape(truncate(html.unescape(text), limit))


def _safe_url(url: str) -> str:
    """Make a URL safe to put inside ``[label](url)``."""
    return url.replace(" ", "%20").replace("(", "%28").replace(")", "%29")


def _is_http(url: str) -> bool:
    return url.startswith(("http://", "https://"))


def _timestamp(
    item: NewsItem,
    style: Literal["f", "F", "d", "D", "t", "T", "s", "S", "R"] = "R",
) -> str:
    moment = dt.datetime.fromtimestamp(item["time"], dt.UTC)
    return discord.utils.format_dt(moment, style=style)


_PRE_RE = re.compile(r"<pre>\s*<code>(.*?)</code>\s*</pre>", re.DOTALL | re.IGNORECASE)
_ANCHOR_RE = re.compile(r"<a\s+[^>]*?href=\"([^\"]+)\"[^>]*>(.*?)</a>", re.DOTALL | re.IGNORECASE)
_ITALIC_RE = re.compile(r"<i>(.*?)</i>", re.DOTALL | re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]+>")


def html_to_markdown(text: str) -> str:
    """Convert the small HTML subset Hacker News uses into Discord markdown."""

    def anchor(match: re.Match[str]) -> str:
        href = html.unescape(match[1])
        label = html.unescape(_TAG_RE.sub("", match[2]))
        if label.startswith(("http://", "https://")) or not label.strip():
            return href
        return f"[{label}]({_safe_url(href)})"

    text = _PRE_RE.sub(lambda m: f"\n```\n{html.unescape(m[1]).strip()}\n```\n", text)
    text = _ANCHOR_RE.sub(anchor, text)
    text = _ITALIC_RE.sub(r"*\1*", text)
    text = re.sub(r"<p>", "\n\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = html.unescape(_TAG_RE.sub("", text))
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return discord.utils.escape_mentions(text)


def _meta(item: NewsItem) -> str:
    """The small grey line under an item: score, comments, author and age."""
    parts: list[str] = []
    if "score" in item:
        parts.append(f"\N{UP-POINTING SMALL RED TRIANGLE} {format_count(item['score'])}")
    if "descendants" in item:
        parts.append(f"\N{SPEECH BALLOON} {format_count(item['descendants'])}")

    by = item.get("by")
    if by is not None:
        parts.append(f"by {_escape(by)}")
    parts.append(_timestamp(item))
    return " \N{MIDDLE DOT} ".join(parts)


def story_text(rank: int, item: NewsItem) -> str:
    title = _clean(item.get("title", "(untitled)"), 200)
    url = item.get("url")
    link = url if url and _is_http(url) else item_url(item["id"])

    heading = f"**{rank}. [{title}]({_safe_url(link)})**"
    if url:
        host = urlparse(url).hostname
        if host:
            heading += f" ({_escape(host.removeprefix('www.'))})"
    return f"{heading}\n-# {_meta(item)}"


async def _user_tzinfo(
    interaction: discord.Interaction[Bot],
) -> dt.tzinfo:
    reminder = getattr(interaction.client, "reminder", None)
    if reminder is None:
        return dt.UTC
    return await reminder.get_tzinfo(interaction.user.id)


async def _network_error(interaction: discord.Interaction[Bot]) -> None:
    """Tell the user the API is unreachable. Only call this after the interaction was deferred."""
    _log.warning("Hacker News API request failed", exc_info=True)
    await interaction.followup.send(
        view=NoticeLayout.error("Couldn't reach Hacker News right now. Try again in a moment."),
        ephemeral=True,
    )
