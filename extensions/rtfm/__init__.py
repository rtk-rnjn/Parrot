# extensions/rtfm/__init__.py

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import functools
import hashlib
import html
import inspect
import json
import logging
import os
import re
import unicodedata
import urllib.parse
from html import unescape
from types import CoroutineType
from typing import TYPE_CHECKING, Annotated, Any, Literal, overload
from urllib.parse import quote_plus, urljoin

import aiohttp
import discord
import rapidfuzz
from bs4 import BeautifulSoup, Tag
from bs4.element import NavigableString
from discord.ext import commands, tasks

__lazy_modules__ = {"jishaku.codeblocks"}

import re2
from jishaku.codeblocks import Codeblock

from core.utils import PaginationView, truncate
from core.utils.pastebin_client import Paste, PastebinError

from .arch import Arch
from .cheat_sh import CheatSheet
from .constants import (
    MINIMUM_CERTAINTY,
    REAL_PYTHON_BASE_URL,
    REAL_PYTHON_ROOT_API,
    REAL_PYTHON_SEARCH_URL,
    STACKOVERFLOW_BASE_API,
    STACKOVERFLOW_PARAMS,
    STACKOVERFLOW_SEARCH_URL,
    WTF_PYTHON_BASE_URL,
    WTF_PYTHON_RAW_URL,
)
from .docs import Docs
from .docs.syntax import Syntax
from .github import GitHub
from .hacker_news import HackerNews
from .javascript import JavaScript
from .kontests import Kontests
from .packages import Packages
from .python import Python
from .rust import Rust
from .stats import CodingStats
from .used import build_embeds, execute_run, parse_man_page

MAX_LINES_COUNT = 2
MAX_MATCHES_COUNT = 15

if TYPE_CHECKING:
    from typing import Protocol

    from core import Bot

    class CogProtocol(Protocol):
        def __init__(self, bot: Bot) -> None: ...
        async def cog_load(self) -> None: ...
        async def cog_unload(self) -> None: ...


_log = logging.getLogger(__name__)
HTTP_OK = 200
EMBED_FIELD_LIMIT = 1024
MIN_TUTORIAL_SCORE = 50
DISCORD_MESSAGE_LIMIT = 2000

DEPENDENCIES: list[type[CogProtocol]] = [
    CodingStats,
    Packages,
    GitHub,
    Docs,
    Kontests,
    Syntax,
    Python,
    JavaScript,
    Rust,
    HackerNews,
    Arch,
]


class CodeExecutionFlags(commands.FlagConverter, prefix="--", delimiter=" ", case_insensitive=True):
    codeblock: Codeblock = commands.flag(description="The code block to run.", positional=True, aliases=["code"])
    language: str | None = commands.flag(
        description="The programming language to use.",
        default=None,
        aliases=["lang", "l"],
    )

    inputs: str | None = commands.flag(description="The input to provide to the program.", aliases=["input"])
    compiler_flags: str | None = commands.flag(
        description="Compiler flags to use.",
        aliases=["compiler_flag", "cflags", "cflag"],
    )
    command_line_options: str | None = commands.flag(
        description="Command line options to use.",
        aliases=["command_line_option", "options", "option"],
    )
    args: str | None = commands.flag(
        description="Arguments to pass to the program.",
        aliases=["arg", "arguments", "argument"],
    )
    show_stats: bool = commands.flag(
        description="Whether to show execution stats (time, memory, exit code).",
        default=True,
        aliases=["stats", "stat", "show_stat"],
    )


class RunView(discord.ui.View):
    def __init__(self, cog: Developer, author_id: int, command_message: discord.Message, paste: Paste | None) -> None:
        super().__init__(timeout=600)
        self.cog = cog
        self.author_id = author_id
        self.command_message = command_message
        self.message: discord.Message | None = None
        self.paste: Paste | None = None
        self.link: discord.ui.Button | None = None
        self.lock = asyncio.Lock()
        self.cooldown = commands.Cooldown(1, 5)
        self.set_paste(paste)

    def set_paste(self, paste: Paste | None) -> None:
        self.paste = paste
        if self.link:
            self.remove_item(self.link)
            self.link = None
        self.remove_item(self.delete)

        if paste is not None:
            self.link = discord.ui.Button(label="Open full output", url=paste.url)
            self.add_item(self.link)
            if self.cog.bot.pastebin_client and self.cog.bot.pastebin_client.can_delete:
                self.add_item(self.delete)

    async def interaction_check(self, interaction: discord.Interaction[Bot]) -> bool:
        if interaction.user.id == self.author_id:
            return True
        await interaction.response.send_message("Only the person who ran this can use these buttons.", ephemeral=True)
        return False

    @discord.ui.button(label="Rerun", emoji="\N{CLOCKWISE RIGHTWARDS AND LEFTWARDS OPEN CIRCLE ARROWS}", style=discord.ButtonStyle.secondary)
    async def rerun(self, interaction: discord.Interaction[Bot], _: discord.ui.Button) -> None:
        if self.lock.locked():
            await interaction.response.send_message("Still busy, one moment.", ephemeral=True)
            return
        if retry_after := self.cooldown.update_rate_limit():
            await interaction.response.send_message(f"Try again in {retry_after:.0f}s.", ephemeral=True)
            return

        async with self.lock:
            await interaction.response.defer()
            try:
                output, language = await self.cog._rerun_from_message(self.command_message)  # noqa: SLF001
            except discord.NotFound:
                await interaction.followup.send("The original command message was deleted.", ephemeral=True)
                return
            except commands.CommandError as exc:
                await interaction.followup.send(f"\N{WARNING SIGN} {exc}", ephemeral=True)
                return

            content, paste = await self.cog._format_codeblock(output, language, bin_it=True)  # noqa: SLF001
            self.set_paste(paste)
            await interaction.edit_original_response(
                content=content,
                view=self,
                allowed_mentions=discord.AllowedMentions.none(),
            )

    @discord.ui.button(label="Delete paste", emoji="\N{WASTEBASKET}\N{VARIATION SELECTOR-16}", style=discord.ButtonStyle.danger)
    async def delete(self, interaction: discord.Interaction[Bot], _: discord.ui.Button) -> None:
        if self.lock.locked():
            await interaction.response.send_message("Still busy, one moment.", ephemeral=True)
            return

        async with self.lock:
            await interaction.response.defer()
            try:
                async with asyncio.timeout(10):
                    if interaction.client.pastebin_client is not None and self.paste is not None:
                        await interaction.client.pastebin_client.delete_paste(self.paste)
            except PastebinError, TimeoutError:
                _log.warning("Could not delete paste", exc_info=True)
                await interaction.followup.send("Couldn't delete the paste, try again.", ephemeral=True)
                return

            self.set_paste(None)

            if interaction.message is not None:
                body = interaction.message.content.rsplit("\n-# ", 1)[0]
                await interaction.edit_original_response(content=f"{body}\n-# Paste deleted.", view=self)

    async def on_error(self, interaction: discord.Interaction, error: Exception, _: discord.ui.Item) -> None:
        _log.error("Run button failed", exc_info=error)
        send = interaction.followup.send if interaction.response.is_done() else interaction.response.send_message
        await send("Something went wrong.", ephemeral=True)

    async def on_timeout(self) -> None:
        self.rerun.disabled = True
        self.delete.disabled = True

        if self.message:
            with contextlib.suppress(discord.HTTPException):
                await self.message.edit(view=self)


class Developer(*DEPENDENCIES, commands.Cog):
    """To test code and check docs."""

    help_emoji = "\N{PERSONAL COMPUTER}"

    def __init__(self, bot: Bot) -> None:
        for cog in DEPENDENCIES:
            cog.__init__(self, bot)

        self.bot = bot
        self.algos = sorted([h for h in hashlib.algorithms_available if h.islower()])
        self.wtf_section_links: dict[str, str] = {}

        self.cheat_repository = CheatSheet(self.bot)
        self.github_access_token = os.getenv("GITHUB_PERSONAL_ACCESS_TOKEN")

        _log.debug("Cog loaded: %s", self.__class__.__name__)

    @tasks.loop(minutes=60)
    async def fetch_readme(self) -> None:
        """Gets the content of README.md from the WTF Python Repository."""
        resp = await self.bot.http_session.get(f"{WTF_PYTHON_RAW_URL}README.md")
        if resp.status == HTTP_OK:
            raw = await resp.text()
            self.parse_readme(raw)

    def parse_readme(self, data: str) -> None:
        # Match the start of examples, until the end of the table of contents (toc)
        example_section_match = re.search(
            r"\[\N{EYES} Examples\]\(#-examples\)\n([\w\W]*)<!-- tocstop -->",
            data,
        )
        if not example_section_match:
            return
        table_of_contents = example_section_match[0].split("\n")

        for header in list(map(str.strip, table_of_contents)):
            example_section_match = re.search(r"\[\N{BLACK RIGHT-POINTING TRIANGLE} (.*)\]\((.*)\)", header)
            if example_section_match:
                hyper_link = example_section_match[0].split("(")[1].replace(")", "")
                self.wtf_section_links[example_section_match[0]] = f"{WTF_PYTHON_BASE_URL}/{hyper_link}"

    def wtf_fuzzy_match_header(self, query: str) -> str | None:
        data = rapidfuzz.process.extractOne(query, self.wtf_section_links.keys())
        if data is None:
            return None
        match, certainty, _ = data
        return match if certainty > MINIMUM_CERTAINTY else None

    def get_content(self, tag: BeautifulSoup | Tag | None):
        """Returns content between two h2 tags."""
        if tag is None:
            return ""

        bssiblings = tag.next_siblings
        siblings = []
        for elem in bssiblings:
            # get only tag elements, before the next h2
            # Putting away the comments, we know there's
            # at least one after it.
            if type(elem) is NavigableString:
                continue
            # It's a tag
            if isinstance(elem, Tag) and elem.name == "h2":
                break
            siblings.append(elem.text)
        content = "\n".join(siblings)
        if len(content) >= EMBED_FIELD_LIMIT:
            content = f"{content[:1021]}..."

        return re.sub(r" +", " ", content)

    def _prepare_run(self, flags: CodeExecutionFlags) -> tuple[functools.partial[CoroutineType[Any, Any, str]], str]:
        codeblock = flags.codeblock
        language = flags.language or codeblock.language

        if language is None:
            raise commands.MissingRequiredArgument(commands.Parameter(name="language", kind=inspect.Parameter.POSITIONAL_ONLY))

        execute = functools.partial(
            execute_run,
            self.bot.http_session,
            language=language,
            code=codeblock.content,
            inputs=flags.inputs or "",
            compiler_flags=flags.compiler_flags.split(" ") if flags.compiler_flags else [],
            command_line_options=flags.command_line_options.split(" ") if flags.command_line_options else [],
            args=flags.args.split(" ") if flags.args else [],
            show_stats=flags.show_stats,
        )
        return execute, language

    async def _rerun_from_message(self, message: discord.Message) -> tuple[str, str]:
        fresh = await message.channel.fetch_message(message.id)

        ctx = await self.bot.get_context(fresh)
        if ctx.command is None or ctx.command.qualified_name != self.run.qualified_name:
            msg = "The edited message no longer runs this command."
            raise commands.CommandError(msg)

        await ctx.command.can_run(ctx)

        ctx.view.skip_ws()
        flags = await CodeExecutionFlags.convert(ctx, ctx.view.read_rest())
        execute, language = self._prepare_run(flags)
        return await execute(), language

    @commands.command(
        extras={
            "examples": [
                "run print(1 + 1) --lang python",
                "run console.log(1 + 1) --lang javascript",
            ]
        }
    )
    async def run(
        self,
        ctx: commands.Context[Bot],
        *,
        flags: CodeExecutionFlags = commands.parameter(description="Flags for code execution."),  # noqa: B008
    ) -> discord.Message | None:
        """Runs code in a code block with the specified language and flags."""
        if flags.language and flags.codeblock.language and flags.language != flags.codeblock.language:
            await ctx.reply("\N{WARNING SIGN} The language specified in the code block does not match the language flag. Using the language flag.")

        execute, language = self._prepare_run(flags)

        async with ctx.typing():
            output = await execute()
            content, paste = await self._format_codeblock(output, language, bin_it=True)

        if paste is not None:
            view = RunView(self, ctx.author.id, ctx.message, paste)
            view.message = await ctx.reply(content, view=view, allowed_mentions=discord.AllowedMentions.none())
            return view.message

        return None

    @commands.command(extras={"examples": ["man printf", "man git-commit"]})
    async def man(
        self,
        ctx: commands.Context[Bot],
        *,
        page: str = commands.parameter(description="The manual page to get."),
    ) -> discord.Message | None:
        """Returns the manual's page for a (mostly Debian) linux command."""
        url = f"https://man.cx/{urllib.parse.quote(page.strip(), safe='()')}"

        async with ctx.typing():
            response = await self.bot.http_session.get(url)
            if response.status != HTTP_OK:
                return await ctx.reply(f"An error occurred (status code: {response.status}). Retry later.")
            html = await response.text()

            parsed = await asyncio.to_thread(parse_man_page, html)  # big pages are CPU-heavy

        if parsed is None:
            return await ctx.reply(f"No manual entry for `{page}`. (Debian)")

        view = PaginationView(author=ctx.author, items=build_embeds(parsed, url))
        return await view.start(ctx, allowed_mentions=discord.AllowedMentions.none())

    @commands.command(extras={"examples": ["ascii Hello"]})
    async def ascii(
        self,
        ctx: commands.Context[Bot],
        *,
        text: str = commands.parameter(description="The text to convert."),
    ) -> discord.Message:
        """Returns number representation of characters in text."""
        return await ctx.reply(" ".join([str(ord(letter)) for letter in text]))

    @commands.command(extras={"examples": ["unascii 72 101 108 108 111"]})
    async def unascii(
        self,
        ctx: commands.Context[Bot],
        *,
        text: str = commands.parameter(description="The char codes to convert."),
    ) -> discord.Message:
        """Reforms string from char codes."""
        try:
            codes = [chr(int(i)) for i in text.split(" ")]

            return await ctx.reply("".join(codes))
        except ValueError as e:
            error_message = "Invalid character code(s) provided."
            raise commands.BadArgument(error_message) from e

    @commands.command(extras={"examples": ["byteconvert 1024 o", "byteconvert 2 gio"]})
    async def byteconvert(
        self,
        ctx: commands.Context[Bot],
        value: int = commands.parameter(description="The value to convert."),
        unit: Literal["o", "kio", "mio", "gio", "tio", "pio", "eio", "zio", "yio"] = commands.parameter(
            description="The unit of the given value.", default="mio"
        ),
    ) -> discord.Message:
        """Shows byte conversions of given value."""
        units = ("o", "kio", "mio", "gio", "tio", "pio", "eio", "zio", "yio")

        emb = discord.Embed(title="Binary conversions")
        index = units.index(unit)

        for i, u in enumerate(units):
            result = round(value / 2 ** ((i - index) * 10), 14)
            emb.add_field(name=u, value=result)

        return await ctx.reply(embed=emb)

    @commands.command(
        name="hash",
        extras={"examples": ["hash sha256 hello world", "hash blake2b Discord"]},
    )
    async def _hash(
        self,
        ctx: commands.Context[Bot],
        algorithm: str = commands.parameter(description="The hashing algorithm to use."),
        *,
        text: str = commands.parameter(description="The text to hash."),
    ) -> discord.Message:
        """Hashes text with a given algorithm UTF-8, returns under hexadecimal form.

        Available algorithms:
        - `md5`
        - `sha1`
        - `sha224`
        - `sha256`
        - `sha384`
        - `sha512`
        - `blake2b`
        - `blake2s`
        """
        algo = algorithm.lower()

        if algo not in self.algos:
            error_message = f"Algorithm `{algorithm}` not found. Available algorithms: `{', '.join(self.algos)}`."
            raise commands.BadArgument(error_message)

        try:
            # Guaranteed one
            hash_object = getattr(hashlib, algo)(text.encode("utf-8"))
        except AttributeError:
            # Available
            hash_object = hashlib.new(algo, text.encode("utf-8"))

        emb = discord.Embed(title=f"{algorithm} hash", description=hash_object.hexdigest()).set_footer(text=f"Invoked by {ctx.message.author!s}")

        return await ctx.reply(embed=emb)

    @commands.command(extras={"examples": ["charinfo A♥"]})
    async def charinfo(
        self,
        ctx: commands.Context[Bot],
        *,
        characters: str = commands.parameter(description="The characters to get information about."),
    ) -> discord.Message:
        """Shows you information about a number of characters.

        Only up to 25 characters at a time.
        """

        def to_string(c: str) -> str:
            digit = f"{ord(c):x}"
            name = unicodedata.name(c, "Name not found.")
            return f"`\\U{digit:>08}`: {name} - {c} - <http://www.fileformat.info/info/unicode/char/{digit}>"

        msg = "\n".join(map(to_string, characters))
        if len(msg) > DISCORD_MESSAGE_LIMIT:
            return await ctx.reply("Output too long to display.")
        return await ctx.reply(msg)

    @commands.command(
        aliases=["rp"],
        extras={
            "examples": [
                "realpython asyncio task group",
                "realpython list comprehension",
            ]
        },
    )
    @commands.cooldown(1, 10, commands.cooldowns.BucketType.user)
    async def realpython(
        self,
        ctx: commands.Context[Bot],
        *,
        query: str = commands.parameter(description="The search terms to look for."),
    ) -> discord.Message:
        """Send some articles from RealPython that match the search terms."""
        max_description_length = 150

        if not query.strip():
            return await ctx.reply(
                embed=discord.Embed(
                    title="Real Python",
                    url=REAL_PYTHON_BASE_URL,
                    description="Learn Python with tutorials, courses and learning paths.",
                    color=ctx.author.color,
                ),
                mention_author=False,
            )

        params = {"q": query, "limit": 5, "kinds": "article"}
        try:
            response = await self.bot.http_session.get(
                REAL_PYTHON_ROOT_API,
                params=params,
                timeout=aiohttp.ClientTimeout(total=10),
            )
            response.raise_for_status()
            data = await response.json(loads=discord.utils._from_json)  # noqa: SLF001
        except aiohttp.ClientError, TimeoutError:
            return await ctx.reply(
                embed=discord.Embed(
                    title="Error while searching Real Python",
                    description="There was an error while trying to reach Real Python. Please try again shortly.",
                    color=ctx.author.color,
                ),
                mention_author=False,
            )

        articles = data.get("results", [])
        if not articles:
            return await ctx.reply(
                embed=discord.Embed(
                    title=f"No articles found for '{query}'",
                    color=ctx.author.color,
                ),
                mention_author=False,
            )

        total = data.get("total", len(articles))
        embed = discord.Embed(
            title="Search results - Real Python",
            url=REAL_PYTHON_SEARCH_URL.format(query=quote_plus(query)),
            description="Here is the result:" if len(articles) == 1 else f"Here are the top {len(articles)} results:",
            color=ctx.author.color,
        )

        for article in articles:
            link = urljoin(REAL_PYTHON_BASE_URL, article["url"])
            description = truncate(article.get("description") or "", max_description_length)
            embed.add_field(
                name=truncate(article["title"], 256),
                value=f"{description}\n{link}" if description else link,
                inline=False,
            )

        embed.set_footer(text=f"Showing {len(articles)} of {total} matches. Click the links to read more.")
        return await ctx.reply(embed=embed, mention_author=False)

    @commands.command(
        aliases=["so"],
        extras={
            "examples": [
                "stackoverflow python asyncio task group",
                "stackoverflow discord.py command cooldown",
            ]
        },
    )
    @commands.cooldown(1, 15, commands.cooldowns.BucketType.user)
    async def stackoverflow(
        self,
        ctx: commands.Context[Bot],
        *,
        query: str = commands.parameter(description="The search terms to look for."),
    ) -> discord.Message:
        """Sends the top 5 results of a search query from stackoverflow."""
        params = {**STACKOVERFLOW_PARAMS, "q": query}
        response = await self.bot.http_session.get(url=STACKOVERFLOW_BASE_API, params=params)
        if response.status == HTTP_OK:
            data = await response.json(loads=discord.utils._from_json)  # noqa: SLF001
        else:
            return await ctx.reply(
                embed=discord.Embed(
                    title="Error in fetching results from Stackoverflow",
                    description=(
                        "Sorry, there was en error while trying to fetch data from the Stackoverflow website. Please try again in some time"
                    ),
                    color=ctx.author.color,
                )
            )

        if not data["items"]:
            no_search_result = discord.Embed(
                title=f"No search results found for {query}",
                color=ctx.author.color,
            )
            return await ctx.reply(embed=no_search_result)

        top5 = data["items"][:5]
        encoded_search_query = quote_plus(query)
        embed = discord.Embed(
            title="Search results - Stackoverflow",
            url=STACKOVERFLOW_SEARCH_URL.format(query=encoded_search_query),
            description=f"Here are the top {len(top5)} results:",
            color=ctx.author.color,
        )
        for item in top5:
            embed.add_field(
                name=unescape(item["title"]),
                value=(
                    f"[\N{UPWARDS BLACK ARROW} {item['score']}  \N{EYES} {item['view_count']}  \N{PAGE FACING UP} {item['answer_count']}  \N{ADMISSION TICKETS} {', '.join(item['tags'][:3])}]({item['link']})"
                ),
                inline=False,
            )
        embed.set_footer(text="View the original link for more results.")
        try:
            return await ctx.reply(embed=embed)
        except discord.HTTPException:
            search_query_too_long = discord.Embed(
                title="Your search query is too long, please try shortening your search query",
                color=ctx.author.color,
            )
            return await ctx.reply(embed=search_query_too_long)

    @commands.group(
        name="cheat",
        aliases=["cht.sh", "cheatsheet", "cheat-sheet", "cht"],
        extras={"examples": ["cheat python list comprehension", "cheat tar"]},
    )
    async def cheat_sh(self, ctx: commands.Context[Bot], *search_terms: str) -> discord.Message:
        """Search cheat.sh.

        `cheat tar`                       UNIX/Linux command
        `cheat python reverse a list`     language + query (also `python/lambda`)
        `cheat reverse a list`            language omitted -> python

        Flags: `-q` hide comments, `-n 2` pick the 2nd alternative answer.
        """
        return await self.cheat_repository.cheat_sheet(ctx, *search_terms)

    @cheat_sh.command(
        name="search",
        aliases=["find", "s"],
        extras={
            "examples": [
                "cheat search snapshot",
                "cheat search python currying",
            ]
        },
    )
    async def cheat_search(self, ctx: commands.Context, *terms: str) -> None:
        """Keyword search: `cheat search snapshot` or `cheat search python currying`."""
        return await self.cheat_repository.search(ctx, *terms)

    @cheat_sh.command(
        name="list",
        aliases=["ls", "topics"],
        extras={"examples": ["cheat list", "cheat list go"]},
    )
    async def cheat_list(
        self,
        ctx: commands.Context,
        language: str | None = commands.parameter(default=None, description="Only list topics for this language"),
    ) -> None:
        """List all topics (`cheat list`) or the topics of one language (`cheat list go`)."""
        return await self.cheat_repository.list(ctx, language)

    @cheat_sh.command(
        name="learn",
        aliases=["tutorial"],
        extras={"examples": ["cheat learn rust"]},
    )
    async def cheat_learn(
        self,
        ctx: commands.Context,
        language: str = commands.parameter(description="The language to learn"),
    ) -> None:
        """Learn X in Y minutes for a language: `cheat learn rust`."""
        await self.cheat_repository.lang_page(":learn", "learn")(ctx, language)

    @cheat_sh.command(name="hello", extras={"examples": ["cheat hello kotlin"]})
    async def cheat_hello(
        self,
        ctx: commands.Context,
        language: str = commands.parameter(description="The language to get started with"),
    ) -> None:
        """How to get started + Hello World: `cheat hello kotlin`."""
        await self.cheat_repository.lang_page("hello", "hello world")(ctx, language)

    @cheat_sh.command(
        name="oneliners",
        aliases=["1line", "oneliner"],
        extras={"examples": ["cheat oneliners perl"]},
    )
    async def cheat_oneliners(
        self,
        ctx: commands.Context,
        language: str = commands.parameter(description="The language whose one-liners to show"),
    ) -> None:
        """One-liners (perl, python, js): `cheat oneliners perl`."""
        await self.cheat_repository.lang_page("1line", "one-liners")(ctx, language)

    @cheat_sh.command(
        name="random",
        aliases=["rand"],
        extras={"examples": ["cheat random", "cheat random python"]},
    )
    async def cheat_random(
        self,
        ctx: commands.Context,
        language: str | None = commands.parameter(default=None, description="Only pick from this language"),
    ) -> None:
        """A random cheat sheet, optionally within a language."""
        await self.cheat_repository.random(ctx, language)

    @cheat_sh.command(
        name="languages",
        aliases=["langs", "language"],
        extras={"examples": ["cheat languages"]},
    )
    async def cheat_languages(self, ctx: commands.Context) -> None:
        """Show supported languages/topics and their aliases."""
        await self.cheat_repository.languages(ctx)

    @commands.command(
        aliases=["wtfp"],
        extras={
            "examples": [
                "wtfpython strange comparisons",
                "wtfpython tuple unpacking",
            ]
        },
    )
    async def wtfpython(
        self,
        ctx: commands.Context[Bot],
        *,
        query: str | None = commands.parameter(description="The search terms to look for.", default=None),
    ) -> discord.Message:
        """Search WTF Python repository.
        Gets the link of the fuzzy matched query from https://github.com/satwikkansal/wtfpython.
        """
        if query is None:
            no_query_embed = discord.Embed(
                title="WTF Python?!",
                colour=ctx.author.color,
                description="A repository filled with suprising snippets that can make you say WTF?!",
                url=WTF_PYTHON_BASE_URL,
            )
            return await ctx.reply(embed=no_query_embed)

        fuzzy_match_result = self.wtf_fuzzy_match_header(query)

        if fuzzy_match_result is None:
            error_message = "No matching section found for the given query."
            raise commands.BadArgument(error_message)

        embed = discord.Embed(
            title="WTF Python?!",
            colour=ctx.author.color,
            description=f"""Search result for '{query}': {fuzzy_match_result.split("]")[0].replace("[", "")}
            [Go to Repository Section]({self.wtf_section_links[fuzzy_match_result]})""",
        )
        return await ctx.reply(embed=embed)

    @overload
    async def _format_codeblock(self, content: str, lang: str = "", *, bin_it: Literal[True]) -> tuple[str, Paste | None]: ...

    @overload
    async def _format_codeblock(self, content: str, lang: str = "", *, bin_it: Literal[False]) -> str: ...

    async def _format_codeblock(self, content: str, lang: str = "", *, bin_it: bool = False) -> tuple[str, Paste | None] | str:
        """Return (message text, Paste or None), within Discord's 2000-char limit."""
        opening = f"```{lang}\n"
        closing = "\n```"
        suffix = "\n... [Output Truncated]"

        escaped = re.sub(r"`+", lambda m: "`\u200b".join(m.group()), content)
        limit = DISCORD_MESSAGE_LIMIT - len(opening) - len(closing)

        if len(escaped) <= limit:
            if bin_it:
                return f"{opening}{escaped}{closing}", None

            return f"{opening}{escaped}{closing}"

        paste = None
        footer = ""
        pastebin_client = self.bot.pastebin_client
        if bin_it and pastebin_client:
            try:
                async with asyncio.timeout(10):
                    paste = await pastebin_client.create_paste(
                        content,
                        title="Command output",
                        syntax="text",
                    )
            except PastebinError, TimeoutError:
                _log.warning("Could not upload output to Pastebin", exc_info=True)
                footer = "\n-# Couldn't upload the full output."
            else:
                if paste.expires_at:
                    when = discord.utils.format_dt(paste.expires_at, "R")
                    footer = f"\n-# Full output expires {when}"
                else:
                    footer = "\n-# Full output never expires"

        body = escaped[: limit - len(footer) - len(suffix)] + suffix
        codeblock = f"{opening}{body}{closing}{footer}"
        if bin_it and pastebin_client and paste:
            return codeblock, paste
        return codeblock

    @staticmethod
    def _int_to_base(n: int, base: int) -> str:
        """Converts a base-10 integer to any base between 2 and 36."""
        if n == 0:
            return "0"
        digits = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        sign = "-" if n < 0 else ""
        n = abs(n)
        result = []
        while n:
            result.append(digits[n % base])
            n //= base
        return sign + "".join(reversed(result))

    @staticmethod
    def _clean_json_input(text: str) -> str:
        """Strips surrounding markdown codeblocks if a user pasted formatted JSON."""
        text = text.strip()
        if text.startswith("```") and text.endswith("```"):
            lines = text.splitlines()
            if len(lines) >= MAX_LINES_COUNT:
                return "\n".join(lines[1:-1]).strip()
        return text

    async def cog_unload(self) -> None:
        """Unload the cog and cancel the task."""
        if self.fetch_readme.is_running():
            self.fetch_readme.cancel()

        for cog in DEPENDENCIES:
            await cog.cog_unload(self)

    @commands.group(
        name="base64",
        invoke_without_command=True,
        extras={"examples": ["base64 encode hello world", "base64 decode aGVsbG8="]},
    )
    async def base64_group(self, ctx: commands.Context[Bot]) -> None:
        """Encode or decode Base64 strings."""
        if ctx.invoked_subcommand is None:
            await ctx.send_help(ctx.command)

    @base64_group.command(name="encode", extras={"examples": ["base64 encode hello world"]})
    async def base64_encode(
        self,
        ctx: commands.Context[Bot],
        *,
        text: str = commands.parameter(description="The text to encode into Base64"),
    ) -> None:
        """Encode plain text into Base64."""
        encoded = base64.b64encode(text.encode("utf-8")).decode("utf-8")
        await ctx.reply(await self._format_codeblock(encoded, bin_it=False))

    @base64_group.command(name="decode", extras={"examples": ["base64 decode aGVsbG8="]})
    async def base64_decode(
        self,
        ctx: commands.Context[Bot],
        *,
        text: str = commands.parameter(description="The Base64 string to decode"),
    ) -> None:
        """Decode a Base64 string into plain text."""
        try:
            # Handle missing padding automatically
            padded = text.strip() + "=" * (-len(text.strip()) % 4)
            decoded = base64.b64decode(padded).decode("utf-8")
            await ctx.reply(await self._format_codeblock(decoded, bin_it=False))
        except (binascii.Error, UnicodeDecodeError) as e:
            await ctx.reply(f"Failed to decode Base64: `{e}`", ephemeral=True)

    @commands.group(
        name="url",
        invoke_without_command=True,
        extras={"examples": ["url encode hello world", "url decode hello%20world"]},
    )
    async def url_group(self, ctx: commands.Context[Bot]) -> None:
        """Encode or decode URL components."""
        if ctx.invoked_subcommand is None:
            await ctx.send_help(ctx.command)

    @url_group.command(name="encode", extras={"examples": ["url encode hello world"]})
    async def url_encode(
        self,
        ctx: commands.Context[Bot],
        *,
        text: str = commands.parameter(description="The string to URL-encode"),
    ) -> None:
        """Percent-encode a string for safe inclusion in URLs."""
        encoded = urllib.parse.quote(text, safe="")
        await ctx.reply(await self._format_codeblock(encoded, bin_it=False))

    @url_group.command(name="decode", extras={"examples": ["url decode hello%20world"]})
    async def url_decode(
        self,
        ctx: commands.Context[Bot],
        *,
        text: str = commands.parameter(description="The URL-encoded string to decode"),
    ) -> None:
        """Decode a percent-encoded URL component."""
        decoded = urllib.parse.unquote(text)
        await ctx.reply(await self._format_codeblock(decoded, bin_it=False))

    @commands.command(
        name="json",
        extras={"examples": ["json [1, 2, 3]", 'json {"ok": true}']},
    )
    async def json_cmd(
        self,
        ctx: commands.Context[Bot],
        *,
        text: str = commands.parameter(description="The JSON string to validate and format"),
    ) -> None:
        """Validate and pretty-print JSON."""
        cleaned = self._clean_json_input(text)
        try:
            parsed = discord.utils._from_json(cleaned)  # noqa: SLF001
            formatted = json.dumps(parsed, indent=2, ensure_ascii=False)
            await ctx.reply(await self._format_codeblock(formatted, "json", bin_it=False))
        except json.JSONDecodeError as e:
            await ctx.reply(
                f"**Invalid JSON:** `{e.msg}` at line `{e.lineno}`, column `{e.colno}`.",
                ephemeral=True,
            )

    @commands.command(
        name="regex",
        aliases=["re", "re2"],
        extras={
            "examples": [
                "regex [0-9]+ There are 42 apples",
                "regex ^hello hello there",
            ]
        },
    )
    async def regex_cmd(
        self,
        ctx: commands.Context[Bot],
        pattern: str = commands.parameter(description="The regular expression pattern to test."),
        *,
        text: str = commands.parameter(description="The text to test the regex against."),
    ) -> None:
        """Test a regular expression against a text block.

        This is not a full regex debugger, it uses google's re2 engine which is safe against catastrophic backtracking.
        Read here: <https://github.com/google/re2>
        """

        def _evaluate_regex():
            matches = list(re2.finditer(pattern, text))
            if not matches:
                return None
            lines = []
            for idx, m in enumerate(matches[:15], 1):
                line = f"{idx}. Match: {m.group(0)!r} (Span: {m.start()}-{m.end()})"
                if m.groups():
                    line += f" | Groups: {m.groups()}"
                if m.groupdict():
                    line += f" | Named: {m.groupdict()}"
                lines.append(line)
            if len(matches) > MAX_MATCHES_COUNT:
                lines.append(f"... and {len(matches) - 15} more matches.")
            return len(matches), "\n".join(lines)

        try:
            # Run with a strict timeout in a separate thread to mitigate catastrophic backtracking (ReDoS)
            result = await asyncio.wait_for(asyncio.to_thread(_evaluate_regex), timeout=2.0)
        except re.error as e:
            await ctx.reply(f"**Invalid Regex Pattern:** `{e}`", ephemeral=True)
            return
        except TimeoutError:
            await ctx.reply(
                "**Timeout:** Regex evaluation took too long (possible catastrophic backtracking).",
                ephemeral=True,
            )
            return

        if result is None:
            await ctx.reply("No matches found.")
        else:
            count, output = result
            await ctx.reply(f"Found **{count}** match(es):\n{self._format_codeblock(output, 'python', bin_it=False)}")

    @commands.command(name="base", extras={"examples": ["base FF 16 2", "base 1010 2 10"]})
    async def base_cmd(
        self,
        ctx: commands.Context[Bot],
        number: str,
        from_base: Annotated[int, commands.Range[int, 2, 36]] = commands.parameter(description="Source base (2-36)", displayed_name="from"),
        to_base: Annotated[int, commands.Range[int, 2, 36]] = commands.parameter(description="Target base (2-36)", displayed_name="to"),
    ) -> None:
        """Convert a number between bases (supports bases 2 through 36)."""
        try:
            clean_num = number.strip().replace("_", "")
            decimal_val = int(clean_num, from_base)
            converted = self._int_to_base(decimal_val, to_base)
            await ctx.reply(f"**Base {from_base}:** `{number}`\n**Base {to_base}:** {self._format_codeblock(converted, bin_it=False)}")
        except ValueError:
            await ctx.reply(
                f"`{number}` is not a valid integer in base **{from_base}**.",
                ephemeral=True,
            )

    @commands.command(
        name="escape",
        extras={"examples": ["escape html <hello>", "escape json hello world"]},
    )
    async def escape_cmd(
        self,
        ctx: commands.Context[Bot],
        fmt: Literal["all", "python", "json", "html"] = commands.parameter(description="The format to escape for (default: all)", default="all"),
        *,
        text: str = commands.parameter(description="The text to escape"),
    ) -> None:
        """Escape strings for Python, JSON, or HTML."""
        py_escaped = repr(text)
        json_escaped = json.dumps(text)
        html_escaped = html.escape(text, quote=True)

        if fmt == "python":
            await ctx.reply(await self._format_codeblock(py_escaped, "py", bin_it=False))
        elif fmt == "json":
            await ctx.reply(await self._format_codeblock(json_escaped, "json", bin_it=False))
        elif fmt == "html":
            await ctx.reply(await self._format_codeblock(html_escaped, "html", bin_it=False))
        else:
            output = f"# Python\n{py_escaped}\n\n# JSON\n{json_escaped}\n\n# HTML\n{html_escaped}"
            await ctx.reply(await self._format_codeblock(output, "py", bin_it=False))

    @commands.command(name="unescape", extras={"examples": ["unescape &lt;hello&gt;"]})
    async def unescape_cmd(
        self,
        ctx: commands.Context[Bot],
        *,
        text: str = commands.parameter(description="The escaped string (HTML, JSON, or Python style)"),
    ) -> None:
        """Reverse HTML, JSON, or Python string escaping."""
        raw = text.strip()

        # 1. Try JSON string literal if wrapped in double quotes
        if raw.startswith('"') and raw.endswith('"'):
            try:
                res = json.loads(raw)
                if isinstance(res, str):
                    await ctx.reply(await self._format_codeblock(res, bin_it=False))
                    return
            except json.JSONDecodeError:
                pass

        # 2. Try raw JSON escape sequences (e.g. \n, \t, \uXXXX without outer quotes)
        try:
            escaped_quotes = raw.replace('"', '\\"')
            res = json.loads(f'"{escaped_quotes}"')
            if res != raw:
                await ctx.reply(await self._format_codeblock(res, bin_it=False))
                return
        except json.JSONDecodeError:
            pass

        # 3. Fallback to HTML unescaping (&amp;, &#39;, etc.) and unicode_escape
        res = html.unescape(raw)
        if res == raw and "\\" in raw:
            with contextlib.suppress(json.JSONDecodeError):
                res = raw.encode("utf-8").decode("unicode_escape")

        await ctx.reply(await self._format_codeblock(res, bin_it=False))

    async def cog_load(self) -> None:
        """Load the cog and start the task."""
        if self.fetch_readme.is_running():
            self.fetch_readme.restart()
        else:
            self.fetch_readme.start()

        for cog in DEPENDENCIES:
            await cog.cog_load(self)


async def setup(bot: Bot) -> None:
    await bot.add_cog(Developer(bot))
