from __future__ import annotations

import ast
import asyncio
import functools
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, unquote, urljoin, urlsplit

import aiohttp
import discord
from bs4 import BeautifulSoup
from discord.ext import commands
from rapidfuzz import fuzz, process

from core.utils import BaseLayoutView, NoticeLayout, truncate

from ..docs.references import DetailInfo, Entry, PageSite, detail_rust, fetch, load_rust, render_page
from ..docs.syntax import load_mdbook
from ..docs.views import paginate_text
from .knowledge import KNOWLEDGE, RustConcept
from .knowledge.references import COLLECTION_COMPLEXITY, EDITION_SUMMARIES, GOTCHAS, IDIOMS, SYNTAX, RustReference
from .live import (
    RUST_RELEASES,
    Advisory,
    CrateRecord,
    RfcRecord,
    RustLiveError,
    RustRelease,
    latest_release,
    lookup_advisories,
    lookup_crate,
    lookup_vulnerability,
    next_release_date,
    release_for,
    release_notes,
    release_notes_url,
    search_clippy,
    search_keyword,
    search_rfcs,
)

if TYPE_CHECKING:
    from core import Bot

RUST_COLOUR = discord.Colour(0xDEA584)
RUST_BASE_URL = "https://doc.rust-lang.org"
MAX_RESULTS = 8
RESULTS_PER_PAGE = 8
MIN_KNOWLEDGE_MATCH = 60
MIN_ENTRY_MATCH = 45
MIN_BOOK_MATCH = 55
MIN_COMPLEXITY_MATCH = 50
TOKEN = re.compile(r"[\w]+", re.UNICODE)
JS_SEARCH_INDEX = re.compile(r"searchindex(?:-[\w-]+)?\.(?:js|json)$", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class RustBook:
    slug: str
    title: str
    base_url: str
    aliases: tuple[str, ...] = ()
    rustdoc: bool = False


BOOKS: dict[str, RustBook] = {
    "book": RustBook("book", "The Rust Programming Language", f"{RUST_BASE_URL}/book", ("the book", "trpl", "rust book")),
    "rust-by-example": RustBook("rust-by-example", "Rust by Example", f"{RUST_BASE_URL}/rust-by-example", ("rbe", "by example")),
    "reference": RustBook("reference", "The Rust Reference", f"{RUST_BASE_URL}/reference", ("ref", "language reference")),
    "cargo": RustBook("cargo", "The Cargo Book", f"{RUST_BASE_URL}/cargo"),
    "rustc": RustBook("rustc", "The rustc Book", f"{RUST_BASE_URL}/rustc"),
    "rustdoc": RustBook("rustdoc", "The rustdoc Book", f"{RUST_BASE_URL}/rustdoc"),
    "clippy": RustBook("clippy", "The Clippy Book", f"{RUST_BASE_URL}/clippy"),
    "error_codes": RustBook("error_codes", "Rust Error Codes", f"{RUST_BASE_URL}/error_codes", ("errors", "error codes")),
    "style-guide": RustBook("style-guide", "The Rust Style Guide", f"{RUST_BASE_URL}/style-guide", ("style", "style guide")),
    "nomicon": RustBook("nomicon", "The Rustonomicon", f"{RUST_BASE_URL}/nomicon", ("rustonomicon", "unsafe book")),
    "embedded-book": RustBook("embedded-book", "The Embedded Rust Book", f"{RUST_BASE_URL}/embedded-book", ("embedded",)),
    "edition-guide": RustBook("edition-guide", "The Rust Edition Guide", f"{RUST_BASE_URL}/edition-guide", ("editions",)),
    "unstable-book": RustBook("unstable-book", "The Unstable Book", f"{RUST_BASE_URL}/unstable-book", ("unstable", "nightly")),
    "std": RustBook("std", "Rust Standard Library", f"{RUST_BASE_URL}/std", ("standard library",), rustdoc=True),
    "core": RustBook("core", "Rust Core Library", f"{RUST_BASE_URL}/core", rustdoc=True),
    "alloc": RustBook("alloc", "Rust Alloc Library", f"{RUST_BASE_URL}/alloc", rustdoc=True),
    "proc_macro": RustBook("proc_macro", "proc_macro", f"{RUST_BASE_URL}/proc_macro", ("proc-macro",), rustdoc=True),
    "test": RustBook("test", "Rust Test Library", f"{RUST_BASE_URL}/test", rustdoc=True),
}

DEFAULT_BOOKS = ("book", "reference", "rust-by-example")
RUST_PAGE_SITE = PageSite(
    "rust",
    ("main", "section#main-content", "#content", "body"),
    ".nav-wrapper, .nav-chapters, .buttons, .sidetoc, .rightside, .out-of-band",
)


class RustDocsError(Exception):
    """A fetch or parse error that can be shown in the Rust command."""


@dataclass(frozen=True, slots=True)
class RustHit:
    book: RustBook
    title: str
    url: str
    excerpt: str
    role: str | None = None

    @property
    def safe_url(self) -> str | None:
        parsed = urlsplit(self.url)
        if parsed.scheme == "https" and parsed.netloc == "doc.rust-lang.org":
            return self.url
        return None


def _decode_json_parse_payload(source: str) -> Any | None:
    marker = "JSON.parse("
    marker_at = source.find(marker)
    if marker_at < 0:
        return None
    start = marker_at + len(marker)
    while start < len(source) and source[start].isspace():
        start += 1
    quote = source[start] if start < len(source) else ""
    if quote not in ("'", '"'):
        msg = "search index JSON.parse payload was not a string"
        raise ValueError(msg)

    end = start + 1
    while end < len(source):
        if source[end] == "\\":
            end += 2
            continue
        if source[end] == quote:
            break
        end += 1
    if end >= len(source):
        msg = "unterminated search index string"
        raise ValueError(msg)
    return json.loads(ast.literal_eval(source[start : end + 1]))


def _decode_plain_json(source: str) -> Any:
    start = source.find("{")
    if start < 0:
        msg = "search index JSON object was not found"
        raise ValueError(msg)
    data, _end = json.JSONDecoder().raw_decode(source, start)
    return data


def _decode_search_index(source: str) -> dict[str, Any]:
    """Decode mdBook's JSON search payload without evaluating its JavaScript wrapper."""
    data = _decode_json_parse_payload(source)
    if data is None:
        data = _decode_plain_json(source)

    if not isinstance(data, dict):
        msg = "unexpected search index payload"
        raise ValueError(msg)
    return data


def _as_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        return " ".join(part for item in value if (part := _as_text(item)))
    if isinstance(value, dict):
        return " ".join(part for item in value.values() if (part := _as_text(item)))
    return ""


def search_mdbook_index(source: str, book: RustBook, query: str, limit: int = MAX_RESULTS) -> list[RustHit]:
    payload = _decode_search_index(source)
    urls = payload.get("doc_urls")
    index = payload.get("index")
    store = index.get("documentStore") if isinstance(index, dict) else None
    documents = store.get("docs") if isinstance(store, dict) else None
    if not isinstance(urls, list) or not isinstance(documents, dict):
        msg = "mdBook index is missing its document records"
        raise ValueError(msg)

    terms = list(dict.fromkeys(term.casefold() for term in TOKEN.findall(query)))
    if not terms:
        return []

    hits: list[tuple[int, RustHit]] = []
    for doc_id, document in documents.items():
        try:
            url_index = int(doc_id)
            relative_url = urls[url_index]
        except ValueError, IndexError, TypeError:
            continue
        if not isinstance(document, dict) or not isinstance(relative_url, str):
            continue

        url = urljoin(f"{book.base_url}/", relative_url)
        parsed_url = urlsplit(url)
        if parsed_url.scheme != "https" or parsed_url.netloc != "doc.rust-lang.org":
            continue

        title = _as_text(document.get("title"))
        breadcrumbs = _as_text(document.get("breadcrumbs"))
        body = _as_text(document.get("body"))
        title_folded, breadcrumbs_folded, body_folded = title.casefold(), breadcrumbs.casefold(), body.casefold()
        matches = [term for term in terms if term in title_folded or term in breadcrumbs_folded or term in body_folded]
        if not matches:
            continue

        all_terms_match = len(matches) == len(terms)
        score = 30 if all_terms_match else 0
        for term in matches:
            score += min(title_folded.count(term), 5) * 20
            score += min(breadcrumbs_folded.count(term), 5) * 8
            score += min(body_folded.count(term), 12)

        excerpt_source = body or breadcrumbs or title
        excerpt_folded = excerpt_source.casefold()
        match_at = min((pos for term in matches if (pos := excerpt_folded.find(term)) >= 0), default=0)
        excerpt = re.sub(r"\s+", " ", excerpt_source[max(0, match_at - 90) : match_at + 250]).strip()
        fragment = unquote(parsed_url.fragment)
        if not title:
            title = fragment.replace("-", " ").replace("_", " ").capitalize() or book.title
        elif " » " in title:
            title = title.rsplit(" » ", 1)[-1]
        if not excerpt:
            excerpt = breadcrumbs or book.title
        hits.append((score, RustHit(book, title, url, excerpt)))

    hits.sort(key=lambda item: (-item[0], item[1].title.casefold()))
    return [hit for _score, hit in hits[:limit]]


class RustLiveDocs:
    """Fetches book indexes and pages for each command; it keeps no document cache."""

    def __init__(self, session: aiohttp.ClientSession) -> None:
        self.session = session

    async def search_index_source(self, book: RustBook) -> str | None:
        candidates = (
            f"{book.base_url}/searchindex.js",
            f"{book.base_url}/searchindex.json",
        )
        for url in candidates:
            data = await fetch(self.session, url, retries=0)
            if data:
                return data.decode("utf-8", "replace")

        html = await fetch(self.session, f"{book.base_url}/index.html", retries=0)
        if not html:
            return None
        soup = BeautifulSoup(html, "lxml")
        sources = [str(tag.get("src")) for tag in soup.select("script[src]") if JS_SEARCH_INDEX.search(str(tag.get("src")))]
        for source in sources:
            data = await fetch(self.session, urljoin(f"{book.base_url}/", source), retries=0)
            if data:
                return data.decode("utf-8", "replace")
        return None

    async def search_book(self, book: RustBook, query: str, *, limit: int = MAX_RESULTS) -> list[RustHit]:
        if book.rustdoc:
            entries = await load_rust_index(self.session, book)
            return await self.rank_entries(entries, book, query, limit)

        source = await self.search_index_source(book)
        if source:
            try:
                hits = await asyncio.to_thread(search_mdbook_index, source, book, query, limit)
                if hits:
                    return hits
            except ValueError, SyntaxError, TypeError:
                pass

        entries = await load_mdbook(self.session, book.base_url, book.title)
        if not entries:
            msg = f"Could not load the live index for {book.title}."
            raise RustDocsError(msg)
        return await self.rank_entries(entries, book, query, limit)

    async def rank_entries(self, entries: dict[str, Entry], book: RustBook, query: str, limit: int) -> list[RustHit]:
        if not entries:
            return []
        matches = await asyncio.to_thread(process.extract, query, list(entries), scorer=fuzz.WRatio, limit=limit)
        return [
            RustHit(book, name, entries[name].url, entries[name].summary or entries[name].role or book.title, entries[name].role)
            for name, score, _index in matches
            if score >= MIN_ENTRY_MATCH
        ]

    async def chapters(self, book: RustBook) -> list[RustHit]:
        if book.rustdoc:
            entries = await load_rust_index(self.session, book)
        else:
            entries = await load_mdbook(self.session, book.base_url, book.title) or {}
        return [RustHit(book, name, entry.url, entry.summary or entry.role or book.title, entry.role) for name, entry in list(entries.items())[:80]]

    async def detail(self, hit: RustHit) -> DetailInfo | None:
        if hit.book.rustdoc:
            return await detail_rust(self.session, Entry(url=hit.url, role=hit.role, detail="rust"))

        url, _separator, fragment = hit.url.partition("#")
        data = await fetch(self.session, url, retries=1)
        if not data:
            return None
        info = await asyncio.to_thread(render_page, data, url, unquote(fragment), hit.book.title, RUST_PAGE_SITE)
        if info is None and fragment:
            info = await asyncio.to_thread(render_page, data, url, "", hit.book.title, RUST_PAGE_SITE)
        return info

    @staticmethod
    def exact_match[T](query: str, entries: tuple[T, ...], minimum: int = MIN_KNOWLEDGE_MATCH) -> T | None:
        lookup: dict[str, T] = {}
        for item in entries:
            for name in (item.key, item.title, *item.aliases):  # type: ignore[attr-defined]
                lookup[name.casefold()] = item
        exact = lookup.get(query.strip().strip("`").casefold())
        if exact is not None:
            return exact
        match = process.extractOne(query, list(lookup), scorer=fuzz.WRatio)
        return lookup[match[0]] if match and match[1] >= minimum else None

    async def reply_text(self, ctx: commands.Context[Bot], title: str, body: str, *, footer: str | None = None) -> None:
        await ctx.reply(view=NoticeLayout.info(body, title=title, footer=footer), allowed_mentions=discord.AllowedMentions.none())

    @staticmethod
    def safe_external(text: str, limit: int = 800) -> str:
        return discord.utils.escape_mentions(discord.utils.escape_markdown(text, as_needed=True))[:limit]


async def load_rust_index(session: aiohttp.ClientSession, book: RustBook) -> dict[str, Entry]:
    entries = await load_rust(session, book.base_url)
    if not entries:
        msg = f"Could not load the live item index for {book.title}."
        raise RustDocsError(msg)
    return entries


class RustResultsView(BaseLayoutView):
    def __init__(self, cog: Rust, author: discord.User | discord.Member, query: str, hits: list[RustHit]) -> None:
        super().__init__(author, timeout=180)
        self.cog = cog
        self.query = query
        self.hits = hits
        self.page = 0
        self.render()

    def render(self) -> None:
        self.clear_items()
        container = discord.ui.Container(accent_colour=RUST_COLOUR)
        container.add_item(discord.ui.TextDisplay(f"## Rust documentation\n-# Results for `{discord.utils.escape_markdown(self.query)}`"))
        container.add_item(discord.ui.Separator())

        start = self.page * RESULTS_PER_PAGE
        visible = self.hits[start : start + RESULTS_PER_PAGE]
        for hit in visible:
            title = discord.utils.escape_mentions(discord.utils.escape_markdown(hit.title, as_needed=True))
            book_title = discord.utils.escape_mentions(discord.utils.escape_markdown(hit.book.title, as_needed=True))
            excerpt = discord.utils.escape_mentions(discord.utils.escape_markdown(hit.excerpt, as_needed=True))
            description = f"**{title}**\n-# {book_title}"
            if hit.role:
                description += f" · `{discord.utils.escape_markdown(hit.role, as_needed=True)}`"
            description += f"\n{truncate(excerpt, 260)}"
            details = discord.ui.Button(label="Details", style=discord.ButtonStyle.secondary)
            details.callback = functools.partial(self.show_details, hit)
            container.add_item(discord.ui.Section(discord.ui.TextDisplay(description), accessory=details))

        if len(self.hits) > RESULTS_PER_PAGE:
            controls = discord.ui.ActionRow()
            previous = discord.ui.Button(label="Previous", disabled=self.page == 0)
            previous.callback = self.on_previous
            controls.add_item(previous)
            controls.add_item(discord.ui.Button(label=f"{self.page + 1}/{(len(self.hits) - 1) // RESULTS_PER_PAGE + 1}", disabled=True))
            following = discord.ui.Button(label="Next", disabled=start + RESULTS_PER_PAGE >= len(self.hits))
            following.callback = self.on_next
            controls.add_item(following)
            container.add_item(controls)
        self.add_item(container)

    async def show_details(self, hit: RustHit, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        try:
            info = await self.cog.docs.detail(hit)
        except RustDocsError as error:
            await interaction.followup.send(str(error), ephemeral=True)
            return
        if info is None:
            await interaction.followup.send("Could not fetch that Rust documentation page.", ephemeral=True)
            return

        view = RustDetailView(self, hit, info)
        view.message = interaction.message
        self.stop()
        await interaction.edit_original_response(view=view)

    async def on_previous(self, interaction: discord.Interaction) -> None:
        self.page -= 1
        self.render()
        await interaction.response.edit_message(view=self)

    async def on_next(self, interaction: discord.Interaction) -> None:
        self.page += 1
        self.render()
        await interaction.response.edit_message(view=self)

    def rebuild(self) -> RustResultsView:
        return RustResultsView(self.cog, self.author, self.query, self.hits)


class RustDetailView(BaseLayoutView):
    def __init__(self, parent: RustResultsView, hit: RustHit, info: DetailInfo) -> None:
        super().__init__(parent.author, timeout=180)
        self.parent = parent
        self.hit = hit
        self.info = info
        self.section = next(iter(info.sections))
        self.page = 0
        self._pages: dict[str, list[str]] = {}
        self.render()

    def pages(self) -> list[str]:
        if self.section not in self._pages:
            self._pages[self.section] = paginate_text(self.info.sections[self.section], size=1700)
        return self._pages[self.section]

    def render(self) -> None:
        self.clear_items()
        pages = self.pages()
        self.page = max(0, min(self.page, len(pages) - 1))
        title = discord.utils.escape_mentions(discord.utils.escape_markdown(self.info.qualname, as_needed=True))
        book_title = discord.utils.escape_mentions(discord.utils.escape_markdown(self.hit.book.title, as_needed=True))
        container = discord.ui.Container(accent_colour=RUST_COLOUR)
        container.add_item(discord.ui.TextDisplay(f"## {title}\n-# {book_title}"))
        container.add_item(discord.ui.TextDisplay(f"## {title}\n-# {book_title}"))
        metadata = []
        if self.info.stability:
            metadata.append(f"Stability: {self.info.stability}")
        if self.info.version:
            metadata.append(f"Version: {self.info.version}")
        if metadata:
            container.add_item(discord.ui.TextDisplay("\n".join(metadata)))
        if self.info.signature:
            signature = discord.utils.escape_mentions(self.info.signature[:700])
            container.add_item(discord.ui.TextDisplay(f"```rust\n{signature}\n```"))
        container.add_item(discord.ui.Separator())
        container.add_item(discord.ui.TextDisplay(discord.utils.escape_mentions(pages[self.page])))

        if len(self.info.sections) > 1:
            select = discord.ui.Select(
                options=[discord.SelectOption(label=name[:100], value=name, default=name == self.section) for name in list(self.info.sections)[:25]]
            )
            select.callback = functools.partial(self.on_select, select)
            container.add_item(discord.ui.ActionRow(select))

        controls = discord.ui.ActionRow()
        if len(pages) > 1:
            previous = discord.ui.Button(label="Previous", disabled=self.page == 0)
            previous.callback = self.on_previous
            controls.add_item(previous)
            controls.add_item(discord.ui.Button(label=f"{self.page + 1}/{len(pages)}", disabled=True))
            following = discord.ui.Button(label="Next", disabled=self.page == len(pages) - 1)
            following.callback = self.on_next
            controls.add_item(following)
        back = discord.ui.Button(label="Results", style=discord.ButtonStyle.secondary)
        back.callback = self.on_back
        controls.add_item(back)
        if self.hit.safe_url:
            controls.add_item(discord.ui.Button(label="Open docs", url=self.hit.safe_url))
        if self.info.source_url:
            controls.add_item(discord.ui.Button(label="View source", url=self.info.source_url))
        container.add_item(controls)
        self.add_item(container)

    async def refresh(self, interaction: discord.Interaction) -> None:
        self.render()
        await interaction.response.edit_message(view=self)

    async def on_select(self, select: discord.ui.Select, interaction: discord.Interaction) -> None:
        if select.values:
            self.section = select.values[0]
            self.page = 0
        await self.refresh(interaction)

    async def on_previous(self, interaction: discord.Interaction) -> None:
        self.page -= 1
        await self.refresh(interaction)

    async def on_next(self, interaction: discord.Interaction) -> None:
        self.page += 1
        await self.refresh(interaction)

    async def on_back(self, interaction: discord.Interaction) -> None:
        view = self.parent.rebuild()
        view.message = interaction.message
        self.stop()
        await interaction.response.edit_message(view=view)


class RustConceptView(BaseLayoutView):
    def __init__(self, author: discord.User | discord.Member, concept: RustConcept) -> None:
        super().__init__(author, timeout=180)
        self.concept = concept
        container = discord.ui.Container(accent_colour=RUST_COLOUR)
        container.add_item(discord.ui.TextDisplay(f"## {concept.title}\n{concept.summary}"))
        container.add_item(discord.ui.Separator())
        container.add_item(discord.ui.TextDisplay(f"```rust\n{concept.example}\n```"))
        container.add_item(discord.ui.ActionRow(discord.ui.Button(label="Open Rust Book", url=concept.doc_url)))
        self.add_item(container)


class Rust(commands.Cog, command_attrs={"hidden": True}):
    """Rust documentation search, Rust Book references, and a compact concept guide."""

    help_emoji = "\N{CRAB}"

    def __init__(self, bot: Bot) -> None:
        self.bot = bot
        self.docs = RustLiveDocs(bot.http_session)

    @staticmethod
    def resolve_book(query: str) -> RustBook | None:
        lookup = {key.casefold(): book for key, book in BOOKS.items()}
        for book in BOOKS.values():
            lookup[book.title.casefold()] = book
            lookup.update({alias.casefold(): book for alias in book.aliases})
        exact = lookup.get(query.strip().casefold())
        if exact is not None:
            return exact
        match = process.extractOne(query, list(lookup), scorer=fuzz.WRatio)
        if match is None or match[1] < MIN_BOOK_MATCH:
            return None
        return lookup[match[0]]

    @staticmethod
    def book_list() -> str:
        return "\n".join(f"• `{book.slug}` — {book.title}" for book in BOOKS.values())

    async def send_search(self, ctx: commands.Context[Bot], query: str, books: tuple[str, ...] | None = None) -> None:
        selected = tuple(BOOKS[slug] for slug in (books or DEFAULT_BOOKS))
        async with ctx.typing():
            results = await asyncio.gather(
                *(self.docs.search_book(book, query, limit=MAX_RESULTS) for book in selected),
                return_exceptions=True,
            )

        per_book: list[list[RustHit]] = []
        errors: list[str] = []
        for result in results:
            if isinstance(result, Exception):
                errors.append(str(result))
            else:
                per_book.append(result)

        hits = [
            per_book[book_index][result_index]
            for result_index in range(max((len(items) for items in per_book), default=0))
            for book_index in range(len(per_book))
            if result_index < len(per_book[book_index])
        ]

        if not hits and errors:
            error = errors[0] if len(selected) == 1 else "Could not reach the Rust books right now. Try again shortly."
            await ctx.reply(view=NoticeLayout.error(error, title="Rust docs"))
            return
        if not hits:
            await ctx.reply(view=NoticeLayout.info("No matching Rust book section was found.", title="Rust docs"))
            return

        unique: dict[str, RustHit] = {}
        for hit in hits:
            unique.setdefault(hit.url, hit)
        view = RustResultsView(self, ctx.author, query, list(unique.values()))
        message = await ctx.reply(view=view, allowed_mentions=discord.AllowedMentions.none())
        view.message = message

    @commands.group(
        name="rust",
        aliases=["rs", "rustdocs"],
        invoke_without_command=True,
        extras={"examples": ["rust ownership", "rust borrowing", "rust iterators"]},
    )
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def rust(self, ctx: commands.Context[Bot], *, query: str | None = None) -> None:
        """Search the Rust Book, Rust Reference, and Rust by Example."""
        if ctx.invoked_subcommand is not None:
            return
        if not query:
            await ctx.reply(
                view=NoticeLayout.info(
                    "Search the main books with `rust <topic>` or `rust book <book> <topic>`.\n"
                    "Docs and guides: `rust books`, `rust tutorial <topic>`, `rust member <item>`, `rust source <item>`.\n"
                    "Language help: `rust concept`, `rust keyword`, `rust syntax`, `rust gotcha`, `rust idiom`, `rust edition`, `rust complexity`.\n"
                    "Live data: `rust clippy <lint>`, `rust crate <name>`, `rust audit <crate> [version]`, `rust cve <id>`, `rust rfc <query>`, `rust release`, `rust countdown`, `rust changelog`, `rust download`.",
                    title="Rust docs",
                )
            )
            return
        await self.send_search(ctx, query)

    @rust.command(name="search", aliases=["docs", "find"], extras={"examples": ["rust search borrowing", "rust search iterator adapters"]})
    async def rust_search(self, ctx: commands.Context[Bot], *, query: str) -> None:
        """Search the Rust Book, Reference, and Rust by Example."""
        await self.send_search(ctx, query)

    @rust.command(name="books")
    async def rust_books(self, ctx: commands.Context[Bot], *, query: str | None = None) -> None:
        """List Rust books and rustdoc libraries that can be searched."""
        if query:
            matches = await asyncio.to_thread(process.extract, query, list(BOOKS), scorer=fuzz.WRatio, limit=8)
            books = [BOOKS[slug] for slug, score, _index in matches if score >= MIN_ENTRY_MATCH]
            if not books:
                await ctx.reply(view=NoticeLayout.info("No book matched that name.", title="Rust docs"))
                return
            lines = "\n".join(f"• `{book.slug}` — {book.title}" for book in books)
        else:
            lines = self.book_list()
        await ctx.reply(view=NoticeLayout(lines, title="Rust books and libraries", colour=RUST_COLOUR))

    @rust.command(name="book", extras={"examples": ["rust book book ownership", "rust book cargo workspaces", "rust book std Option"]})
    async def rust_book(
        self,
        ctx: commands.Context[Bot],
        book_name: str | None = None,
        *,
        query: str | None = None,
    ) -> None:
        """Search one Rust book or library, such as `rust book nomicon aliasing`."""
        if not book_name:
            await ctx.reply(view=NoticeLayout.info(f"Choose a book name:\n{self.book_list()}", title="Rust docs"))
            return
        book = self.resolve_book(book_name)
        if book is None:
            await ctx.reply(view=NoticeLayout.info(f"I couldn't match `{book_name}` to a Rust book.\n{self.book_list()}", title="Rust docs"))
            return

        if query:
            await self.send_search(ctx, query, (book.slug,))
            return

        async with ctx.typing():
            try:
                hits = await self.docs.chapters(book)
            except RustDocsError as error:
                await ctx.reply(view=NoticeLayout.error(str(error), title="Rust docs"))
                return
        if not hits:
            await ctx.reply(view=NoticeLayout.info(f"No chapters were listed for {book.title}.", title="Rust docs"))
            return
        view = RustResultsView(self, ctx.author, book.title, hits)
        message = await ctx.reply(view=view, allowed_mentions=discord.AllowedMentions.none())
        view.message = message

    @rust.command(name="concept", aliases=["kb", "explain"], extras={"examples": ["rust concept ownership", "rust concept lifetimes"]})
    async def rust_concept(self, ctx: commands.Context[Bot], *, topic: str) -> None:
        """Show a concise guide to a core Rust concept."""
        names: dict[str, RustConcept] = {}
        for concept in KNOWLEDGE:
            for name in (concept.key, concept.title, *concept.aliases):
                names[name] = concept
        match = await asyncio.to_thread(process.extractOne, topic, list(names), scorer=fuzz.WRatio)
        if match is None or match[1] < MIN_KNOWLEDGE_MATCH:
            available = ", ".join(f"`{concept.key}`" for concept in KNOWLEDGE)
            await ctx.reply(view=NoticeLayout.info(f"Try one of these topics: {available}", title="Rust concepts"))
            return
        view = RustConceptView(ctx.author, names[match[0]])
        message = await ctx.reply(view=view, allowed_mentions=discord.AllowedMentions.none())
        view.message = message

    @rust.command(name="tutorial", aliases=["learn"], extras={"examples": ["rust tutorial ownership", "rust tutorial pattern matching"]})
    async def rust_tutorial(self, ctx: commands.Context[Bot], *, topic: str) -> None:
        """Search Rust by Example and the Rust Book for a tutorial topic."""
        await self.send_search(ctx, topic, ("rust-by-example", "book"))

    @rust.command(name="member", aliases=["members", "method"], extras={"examples": ["rust member Option", "rust member Vec push"]})
    async def rust_member(self, ctx: commands.Context[Bot], *, query: str) -> None:
        """Find a standard-library item and show its documented member groups."""
        await self.send_search(ctx, query, ("std", "core", "alloc"))

    @rust.command(name="source", aliases=["src"], extras={"examples": ["rust source Option", "rust source Vec push"]})
    async def rust_source(self, ctx: commands.Context[Bot], *, query: str) -> None:
        """Find standard-library docs with links to the matching Rust source lines."""
        await self.send_search(ctx, query, ("std", "core", "alloc"))

    @rust.command(name="clippy", aliases=["lint"], extras={"examples": ["rust clippy needless_borrow", "rust clippy unwrap_used"]})
    async def rust_clippy(self, ctx: commands.Context[Bot], *, query: str) -> None:
        """Search Clippy's live lint index."""
        async with ctx.typing():
            try:
                lints = await search_clippy(self.bot.http_session, query)
            except RustLiveError as error:
                await ctx.reply(view=NoticeLayout.error(str(error), title="Clippy lints"))
                return
        if not lints:
            await ctx.reply(view=NoticeLayout.info("No Clippy lint matched that query.", title="Clippy lints"))
            return
        lines = []
        for lint in lints:
            name = self.docs.safe_external(lint.name, 100)
            group = self.docs.safe_external(lint.group, 40)
            description = self.docs.safe_external(lint.description or "No description provided.", 240)
            lines.append(f"• [`{name}`]({lint.docs_url}) · {group}\n  {description}")
        await self.docs.reply_text(ctx, "Clippy lints", "\n\n".join(lines), footer="Live index: rust-clippy/master/lints.json")

    @rust.command(name="keyword", aliases=["kw"], extras={"examples": ["rust keyword async", "rust keyword gen"]})
    async def rust_keyword(self, ctx: commands.Context[Bot], *, query: str) -> None:
        """Look up a keyword in the Rust Reference."""
        async with ctx.typing():
            try:
                result = await search_keyword(self.bot.http_session, query)
            except RustLiveError as error:
                await ctx.reply(view=NoticeLayout.error(str(error), title="Rust keywords"))
                return
        if result is None:
            await ctx.reply(view=NoticeLayout.info("No Rust keyword matched that query.", title="Rust keywords"))
            return
        keyword, description, url = result
        body = f"**`{keyword}`**\n{self.docs.safe_external(description, 1200)}\n\n[Open Rust Reference]({url})"
        await self.docs.reply_text(ctx, "Rust keyword", body)

    @rust.command(name="syntax", aliases=["operator", "symbol"], extras={"examples": ["rust syntax ?", "rust syntax =>", "rust syntax lifetime"]})
    async def rust_syntax(self, ctx: commands.Context[Bot], *, query: str) -> None:
        """Explain a Rust operator or syntax symbol from the curated reference."""
        entry: RustReference | None = self.docs.exact_match(query, SYNTAX)
        if entry is None:
            available = ", ".join(f"`{item.key}`" for item in SYNTAX)
            await ctx.reply(view=NoticeLayout.info(f"Try one of these symbols: {available}", title="Rust syntax"))
            return
        body = f"{entry.summary}\n\n```rust\n{entry.example}\n```\n[Open Rust Reference]({entry.url})"
        await self.docs.reply_text(ctx, f"Rust syntax: {entry.title}", body)

    @rust.command(name="gotcha", aliases=["pitfall"], extras={"examples": ["rust gotcha String vs str", "rust gotcha hashmap order"]})
    async def rust_gotcha(self, ctx: commands.Context[Bot], *, topic: str) -> None:
        """Show a common Rust pitfall and a safer pattern."""
        entry = self.docs.exact_match(topic, GOTCHAS)
        if entry is None:
            await ctx.reply(
                view=NoticeLayout.info("Try `String vs str`, `unwrap`, `indexing`, `HashMap order`, or `Vec remove`.", title="Rust gotchas")
            )
            return
        body = (
            f"{entry.summary}\n\n**Common trap**\n```rust\n{entry.bad}\n```\n**Safer pattern**\n```rust\n{entry.good}\n```\n[Read more]({entry.url})"
        )
        await self.docs.reply_text(ctx, entry.title, body)

    @rust.command(name="idiom", aliases=["pattern"], extras={"examples": ["rust idiom entry api", "rust idiom newtype"]})
    async def rust_idiom(self, ctx: commands.Context[Bot], *, topic: str) -> None:
        """Show an idiomatic Rust pattern with a compact example."""
        entry = self.docs.exact_match(topic, IDIOMS)
        if entry is None:
            await ctx.reply(view=NoticeLayout.info("Try `?`, `Entry API`, `slices`, `iterators`, `newtype`, or `Cow`.", title="Rust idioms"))
            return
        body = f"{entry.summary}\n\n```rust\n{entry.good}\n```\n[Read more]({entry.url})"
        await self.docs.reply_text(ctx, entry.title, body)

    @rust.command(name="complexity", aliases=["big-o", "collections"], extras={"examples": ["rust complexity HashMap", "rust complexity VecDeque"]})
    async def rust_complexity(self, ctx: commands.Context[Bot], *, collection: str | None = None) -> None:
        """Show time-complexity notes for common Rust collections."""
        if collection is None:
            lines = "\n".join(f"• `{name}` — {details[0]}" for name, details in COLLECTION_COMPLEXITY.items())
            await self.docs.reply_text(ctx, "Rust collection complexity", lines, footer="Use `rust complexity <collection>` for details.")
            return
        normalized = collection.casefold().removeprefix("std::collections::").removeprefix("std::")
        match = process.extractOne(normalized, list(COLLECTION_COMPLEXITY), scorer=fuzz.WRatio)
        if match is None or match[1] < MIN_COMPLEXITY_MATCH:
            await ctx.reply(
                view=NoticeLayout.info("Try Vec, VecDeque, HashMap, HashSet, BTreeMap, BTreeSet, BinaryHeap, or LinkedList.", title="Rust complexity")
            )
            return
        name, complexity, url = COLLECTION_COMPLEXITY[match[0]]
        await self.docs.reply_text(ctx, f"{name} complexity", f"{complexity}\n\n[Open standard-library docs]({url})")

    @rust.command(name="edition", aliases=["editions"], extras={"examples": ["rust edition", "rust edition 2024"]})
    async def rust_edition(self, ctx: commands.Context[Bot], edition: str | None = None) -> None:
        """Summarize Rust editions and link their edition guides."""
        if edition is None:
            lines = "\n".join(f"• **{year}** — {summary}" for year, (summary, _url) in EDITION_SUMMARIES.items())
            await self.docs.reply_text(ctx, "Rust editions", lines, footer="Editions can coexist within a Cargo dependency graph.")
            return
        year = edition.strip().removeprefix("Rust ")
        matched = next((candidate for candidate in EDITION_SUMMARIES if candidate.casefold() == year.casefold()), None)
        if matched is None:
            await ctx.reply(view=NoticeLayout.info("Known Rust editions: 2015, 2018, 2021, 2024.", title="Rust editions"))
            return
        summary, url = EDITION_SUMMARIES[matched]
        await self.docs.reply_text(ctx, f"Rust {matched} edition", f"{summary}\n\n[Open edition guide]({url})")

    @rust.command(name="crate", aliases=["crates"], extras={"examples": ["rust crate serde", "rust crate tokio 1.40.0"]})
    async def rust_crate(self, ctx: commands.Context[Bot], name: str, version: str | None = None) -> None:
        """Show live crates.io metadata, dependencies, and docs.rs links."""
        async with ctx.typing():
            try:
                crate: CrateRecord = await lookup_crate(self.bot.http_session, name, version)
            except RustLiveError as error:
                await ctx.reply(view=NoticeLayout.error(str(error), title="crates.io"))
                return
        dependencies = ", ".join(f"`{self.docs.safe_external(dep, 70)}`" for dep in crate.dependencies[:12]) or "none"
        keywords = ", ".join(f"`{self.docs.safe_external(word, 40)}`" for word in crate.keywords[:10]) or "none"
        docs = (
            f"[docs.rs]({crate.documentation})"
            if crate.documentation.startswith("https://docs.rs/")
            else f"[docs.rs](https://docs.rs/{quote(crate.name, safe='')})"
        )
        lines = [
            f"**Version:** `{self.docs.safe_external(crate.version, 40)}`",
            f"**Description:** {self.docs.safe_external(crate.description, 400)}",
            f"**License:** {self.docs.safe_external(crate.license, 80) if crate.license else 'not listed'}",
            f"**Minimum Rust:** `{self.docs.safe_external(crate.rust_version, 40)}`" if crate.rust_version else "**Minimum Rust:** not specified",
            f"**Downloads:** {crate.downloads:,} total" + (f" · {crate.recent_downloads:,} in the last 90 days" if crate.recent_downloads else ""),
            f"**Dependencies:** {dependencies}",
            f"**Keywords:** {keywords}",
            f"**Links:** [crates.io](https://crates.io/crates/{quote(crate.name, safe='')}) · {docs}",
        ]
        if crate.repository and crate.repository.startswith("https://"):
            lines.append(f"**Repository:** {crate.repository}")
        await self.docs.reply_text(ctx, f"Crate: {self.docs.safe_external(crate.name, 100)}", "\n".join(lines))

    @rust.command(name="audit", aliases=["advisories", "security"], extras={"examples": ["rust audit tokio", "rust audit openssl 0.10.64"]})
    async def rust_audit(self, ctx: commands.Context[Bot], crate: str, version: str | None = None) -> None:
        """Look up crate advisories through the OSV API."""
        async with ctx.typing():
            try:
                advisories: list[Advisory] = await lookup_advisories(self.bot.http_session, crate, version)
            except RustLiveError as error:
                await ctx.reply(view=NoticeLayout.error(str(error), title="Rust security advisories"))
                return
        if not advisories:
            target = (
                f"`{self.docs.safe_external(crate, 80)}@{self.docs.safe_external(version, 40)}`"
                if version
                else f"`{self.docs.safe_external(crate, 80)}`"
            )
            await self.docs.reply_text(
                ctx, "Rust security advisories", f"OSV returned no matching advisories for {target}. This only reports OSV's current data."
            )
            return
        lines = []
        for advisory in advisories[:10]:
            aliases = f" · {', '.join(self.docs.safe_external(alias, 40) for alias in advisory.aliases[:4])}" if advisory.aliases else ""
            versions = f"\n  Affected: {self.docs.safe_external(', '.join(advisory.affected_versions), 180)}" if advisory.affected_versions else ""
            lines.append(
                f"• [{self.docs.safe_external(advisory.identifier, 80)}]({advisory.url}){aliases}\n  {self.docs.safe_external(advisory.summary, 240)}{versions}"
            )
        await self.docs.reply_text(
            ctx,
            f"Advisories for {self.docs.safe_external(crate, 80)}",
            "\n\n".join(lines),
            footer="Source: OSV.dev · Results are advisories associated with this crate/version.",
        )

    @rust.command(name="cve", aliases=["vuln", "vulnerability"], extras={"examples": ["rust cve CVE-2024-xxxx", "rust cve RUSTSEC-2024-0001"]})
    async def rust_cve(self, ctx: commands.Context[Bot], *, identifier: str) -> None:
        """Look up a CVE or RustSec advisory by identifier through OSV."""
        async with ctx.typing():
            try:
                advisory = await lookup_vulnerability(self.bot.http_session, identifier.strip())
            except RustLiveError as error:
                await ctx.reply(view=NoticeLayout.error(str(error), title="Rust vulnerability lookup"))
                return
        if advisory is None:
            await ctx.reply(view=NoticeLayout.info("No OSV record matched that identifier.", title="Rust vulnerability lookup"))
            return
        aliases = ", ".join(f"`{self.docs.safe_external(alias, 60)}`" for alias in advisory.aliases) or "none"
        details = self.docs.safe_external(advisory.details or advisory.summary, 1600)
        affected = (
            f"\n\n**Affected versions:** {self.docs.safe_external(', '.join(advisory.affected_versions), 400)}" if advisory.affected_versions else ""
        )
        body = (
            f"{self.docs.safe_external(advisory.summary, 400)}\n\n{details}{affected}\n\n**Aliases:** {aliases}\n[Open OSV advisory]({advisory.url})"
        )
        await self.docs.reply_text(ctx, self.docs.safe_external(advisory.identifier, 100), body)

    @rust.command(name="rfc", aliases=["rfcs"], extras={"examples": ["rust rfc async await", "rust rfc 3338"]})
    async def rust_rfc(self, ctx: commands.Context[Bot], *, query: str) -> None:
        """Search the live Rust RFC index by number or title."""
        normalized = query.strip().casefold().removeprefix("rfc ")
        async with ctx.typing():
            try:
                rfcs: list[RfcRecord] = await search_rfcs(self.bot.http_session, query)
            except RustLiveError as error:
                await ctx.reply(view=NoticeLayout.error(str(error), title="Rust RFCs"))
                return
        if normalized.isdigit():
            requested_number = int(normalized)
            rfcs = [rfc for rfc in rfcs if rfc.number == requested_number]
        if not rfcs:
            await ctx.reply(view=NoticeLayout.info("No RFC matched that query.", title="Rust RFCs"))
            return
        lines = [f"• [RFC {rfc.number:04d}: {self.docs.safe_external(rfc.title, 140)}]({rfc.url})" for rfc in rfcs]
        await self.docs.reply_text(
            ctx, "Rust RFCs", "\n".join(lines), footer="RFCs are design proposals; an accepted RFC does not guarantee implementation."
        )

    @rust.command(name="release", aliases=["version", "versions"], extras={"examples": ["rust release", "rust release 1.85.0"]})
    async def rust_release(self, ctx: commands.Context[Bot], version: str | None = None) -> None:
        """Show Rust stable release version, release date, and downloadable toolchains."""
        async with ctx.typing():
            try:
                release: RustRelease = await release_for(self.bot.http_session, version)
                notes = await release_notes_url(self.bot.http_session, release.version)
            except RustLiveError as error:
                await ctx.reply(view=NoticeLayout.error(str(error), title="Rust release"))
                return
        body = f"**Rust {release.version}**\nReleased {release.released.isoformat()}.\n\nInstall with `rustup toolchain install {release.version}`."
        links = []
        if notes:
            links.append(f"[Release notes]({notes})")
        links.extend(f"[{self.docs.safe_external(target, 80)}]({url})" for target, url in release.components)
        if links:
            body += "\n\n**Downloads and notes**\n" + "\n".join(f"• {link}" for link in links[:5])
        body += f"\n\n[All release notes]({RUST_RELEASES})"
        await self.docs.reply_text(ctx, "Rust stable release", body, footer="Version and date read from the live Rust channel manifest.")

    @rust.command(name="countdown", aliases=["next-release", "schedule"], extras={"examples": ["rust countdown"]})
    async def rust_countdown(self, ctx: commands.Context[Bot]) -> None:
        """Estimate the next Rust stable release from the six-week release train."""
        async with ctx.typing():
            try:
                release = await latest_release(self.bot.http_session)
            except RustLiveError as error:
                await ctx.reply(view=NoticeLayout.error(str(error), title="Rust release countdown"))
                return
        upcoming = next_release_date(release.released)
        days = (upcoming - datetime.now(UTC).date()).days
        body = (
            f"Latest stable: Rust {release.version}, released {release.released.isoformat()}.\n"
            f"Next release-train date estimate: **{upcoming.isoformat()}** ({days} days from today).\n\n"
            "Rust targets a six-week stable cadence; release managers can adjust dates."
        )
        await self.docs.reply_text(ctx, "Rust release countdown", body, footer="Estimate derived from the live stable manifest and 42-day cadence.")

    @rust.command(name="changelog", aliases=["release-notes", "changes"], extras={"examples": ["rust changelog", "rust changelog 1.84.0"]})
    async def rust_changelog(self, ctx: commands.Context[Bot], version: str | None = None) -> None:
        """Show the live Rust release announcement for a version."""
        async with ctx.typing():
            try:
                chosen = version or (await latest_release(self.bot.http_session)).version
                result = await release_notes(self.bot.http_session, chosen)
            except RustLiveError as error:
                await ctx.reply(view=NoticeLayout.error(str(error), title="Rust release notes"))
                return
        if result is None:
            await ctx.reply(
                view=NoticeLayout.info(
                    f"No release post for Rust {chosen} was found on the release index. [Open all release notes]({RUST_RELEASES})",
                    title="Rust release notes",
                )
            )
            return
        url, excerpt = result
        await self.docs.reply_text(
            ctx, f"Rust {chosen} release notes", f"{self.docs.safe_external(excerpt, 3600)}\n\n[Read the full announcement]({url})"
        )

    @rust.command(name="download", aliases=["install"], extras={"examples": ["rust download", "rust download 1.85.0"]})
    async def rust_download(self, ctx: commands.Context[Bot], version: str | None = None) -> None:
        """Link official Rust toolchain archives and rustup install commands."""
        async with ctx.typing():
            try:
                release = await release_for(self.bot.http_session, version)
            except RustLiveError as error:
                await ctx.reply(view=NoticeLayout.error(str(error), title="Rust downloads"))
                return
        links = (
            "\n".join(f"• [`{self.docs.safe_external(target, 80)}`]({url})" for target, url in release.components)
            or "No common-host archive links were listed."
        )
        body = f"**Rust {release.version}**\n\n```sh\nrustup toolchain install {release.version}\n```\n{links}\n\n[All targets and components](https://rust-lang.org/tools/install)"
        await self.docs.reply_text(ctx, "Rust downloads", body, footer=f"Manifest release date: {release.released.isoformat()}")
