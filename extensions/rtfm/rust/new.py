# extensions/rtfm/rust/new.py

from __future__ import annotations

import asyncio
import contextlib
import re
import time
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, urljoin, urlsplit

import aiohttp
import arrow
import discord
from bs4 import BeautifulSoup, FeatureNotFound, Tag
from discord.ext import commands
from rapidfuzz import fuzz
from rapidfuzz import utils as fuzz_utils
from rapidfuzz.process import extract, extractOne

from core.utils import BaseLayoutView, NoticeLayout, code, dated, safe, truncate, when

from ..language_utils import collect, facts, header, pack, valid_url
from .knowledge import (
    COMPLEXITY_DB,
    EDITIONS_DB,
    GOTCHAS_DB,
    IDIOMS_DB,
    KNOWLEDGE,
    PRIMITIVE_TYPES,
    SYNTAX_DB,
    ComplexityInfo,
    EditionInfo,
    GotchaInfo,
    IdiomInfo,
    RustConcept,
    SyntaxInfo,
    all_keywords,
    keyword_kind,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Sequence

    from core import Bot

HTTP_NOT_FOUND_STATUS = 404
HTTP_BAD_REQUEST_STATUS = 400
HTTP_RATE_LIMIT_STATUSES = frozenset({403, 429})

REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=15)
NVD_TIMEOUT = aiohttp.ClientTimeout(total=25)
USER_AGENT = "Parrot/1.0 (Discord bot; +https://doc.rust-lang.org/)"
BASE_HEADERS = {"User-Agent": USER_AGENT}
GITHUB_HEADERS = {**BASE_HEADERS, "Accept": "application/vnd.github+json"}

RUST_DOCS_URL = "https://doc.rust-lang.org"
RUST_SITE_URL = "https://www.rust-lang.org"
STATIC_DIST_URL = "https://static.rust-lang.org/dist"
RFCS_URL = "https://rust-lang.github.io/rfcs"
CLIPPY_LINTS_URL = "https://rust-lang.github.io/rust-clippy/master/lints.json"
CLIPPY_INDEX_URL = "https://rust-lang.github.io/rust-clippy/master/index.html"
CRATES_API_URL = "https://crates.io/api/v1/crates"
CRATES_URL = "https://crates.io/crates"
DOCS_RS_URL = "https://docs.rs"
LIB_RS_URL = "https://lib.rs/crates"
GITHUB_API_URL = "https://api.github.com/repos/rust-lang/rust"
RUST_REPO_URL = "https://github.com/rust-lang/rust"
RUST_RAW_URL = "https://raw.githubusercontent.com/rust-lang/rust"
OSV_QUERY_URL = "https://api.osv.dev/v1/query"
OSV_VULN_URL = "https://api.osv.dev/v1/vulns"
OSV_DETAIL_URL = "https://osv.dev/vulnerability"
RUSTSEC_URL = "https://rustsec.org/advisories"
NVD_URL = "https://services.nvd.nist.gov/rest/json/cves/2.0"
NVD_DETAIL_URL = "https://nvd.nist.gov/vuln/detail"

CACHE_TTL = 3600
DOC_CACHE_TTL = 6 * 3600
NEGATIVE_CACHE_TTL = 120
MAX_DOC_SOURCES = 24
MAX_CVE_CACHE = 64
CVES_PER_PAGE = 5
MAX_CVES = 40

MIN_TUTORIAL_SCORE = 60
DOC_FUZZY_CUTOFF = 72
FUZZY_CUTOFF = 60
MIN_BOOK_MATCH = 55
MIN_BOOK_PARAGRAPH_LENGTH = 25
MAX_BOOK_PARAGRAPHS = 3
MAX_BOOK_SUMMARY_LENGTH = 800
MIN_BOOK_SNIPPET_LENGTH = 20
MAX_BOOK_SNIPPET_LENGTH = 600
MAX_RFC_PREVIEW_PARAGRAPHS = 3
MAX_RFC_PREVIEW_LENGTH = 700
MAX_RUSTDOC_DESCRIPTION_LENGTH = 900
MAX_RUSTDOC_SNIPPET_LENGTH = 600
MAX_ERROR_SNIPPET_LENGTH = 700
MIN_ERROR_PARAGRAPH_LENGTH = 10
MAX_ERROR_DESCRIPTION_LENGTH = 800
MIN_PATH_SEGMENTS = 2
BODY_LIMIT = 1500
ITEMS_PER_PAGE = 8
LIBRARY_CRATES = frozenset({"std", "core", "alloc", "proc_macro", "test"})

# Rust ships a new stable release every six weeks, on a Thursday. 1.85.0 is the anchor.
CADENCE_DAYS = 42
RELEASE_ANCHOR_MINOR = 85
RELEASE_ANCHOR_DATE = date(2025, 2, 20)

DOT = " \N{MIDDLE DOT} "

RUST_COLOUR = discord.Colour(0xCE412B)
RUST_SAND = discord.Colour(0xDEA584)
ACTIVE_COLOUR = discord.Colour(0x238636)
SECURITY_COLOUR = discord.Colour(0xD29922)
EOL_COLOUR = discord.Colour(0xDA3633)
DRAFT_COLOUR = discord.Colour(0x6E7681)
BLUE_COLOUR = discord.Colour(0x3776AB)

LINT_COLOURS: dict[str, discord.Colour] = {
    "correctness": EOL_COLOUR,
    "suspicious": SECURITY_COLOUR,
    "style": BLUE_COLOUR,
    "complexity": discord.Colour(0x8957E5),
    "perf": ACTIVE_COLOUR,
    "pedantic": DRAFT_COLOUR,
    "restriction": DRAFT_COLOUR,
    "nursery": DRAFT_COLOUR,
    "cargo": RUST_SAND,
    "deprecated": DRAFT_COLOUR,
}

SEVERITY_BADGES = {
    "CRITICAL": "\N{LARGE RED CIRCLE}",
    "HIGH": "\N{LARGE ORANGE CIRCLE}",
    "MEDIUM": "\N{LARGE YELLOW CIRCLE}",
    "LOW": "\N{LARGE GREEN CIRCLE}",
}

CRATE_NAME_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
CRATE_VERSION_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$")
RUST_VERSION_PATTERN = re.compile(r"^v?1\.(\d{1,3})(?:\.(\d{1,2}))?$")
ERROR_CODE_PATTERN = re.compile(r"^E?0*(\d{1,4})$", re.IGNORECASE)
RFC_NUMBER_PATTERN = re.compile(r"^(?:rfc[-#\s]*)?#?(\d{1,4})$", re.IGNORECASE)
CVE_ID_PATTERN = re.compile(r"^CVE-\d{4}-\d{4,}$", re.IGNORECASE)
ADVISORY_ID_PATTERN = re.compile(r"^(?:RUSTSEC-\d{4}-\d{4}|GHSA(?:-[a-z0-9]{4}){3})$", re.IGNORECASE)
RELEASE_TAG_PATTERN = re.compile(r"^\d+\.\d+\.\d+$")
RELEASE_DATE_PATTERN = re.compile(r"\((\d{4}-\d{2}-\d{2})\)")
GENERICS_PATTERN = re.compile(r"<[^<>]*>")
SRC_URL_PATTERN = re.compile(r"/src/(?P<crate>[^/]+)/(?P<path>.+?)\.html(?:#(?P<start>\d+)(?:-(?P<end>\d+))?)?$")
HIDDEN_LINE_PATTERN = re.compile(r"^\s*#(?:\s|$)")
RUSTDOC_FENCE_ATTRS = frozenset(
    {
        "",
        "ignore",
        "no_run",
        "should_panic",
        "compile_fail",
        "edition2015",
        "edition2018",
        "edition2021",
        "edition2024",
        "text",
    }
)

ITEM_KINDS = {
    "struct": "struct",
    "enum": "enum",
    "union": "union",
    "trait": "trait",
    "fn": "function",
    "macro": "macro",
    "type": "type alias",
    "constant": "constant",
    "static": "static",
    "attr": "attribute macro",
    "derive": "derive macro",
    "foreigntype": "foreign type",
    "traitalias": "trait alias",
}
KIND_RANK = {
    "crate": 0,
    "struct": 0,
    "enum": 0,
    "trait": 0,
    "union": 0,
    "primitive": 1,
    "module": 2,
    "function": 2,
    "macro": 3,
    "type alias": 4,
    "trait alias": 4,
    "foreign type": 4,
    "constant": 5,
    "static": 5,
    "derive macro": 6,
    "attribute macro": 6,
    "keyword": 7,
}
MEMBER_PREFIXES = (
    "method",
    "tymethod",
    "associatedconstant",
    "associatedtype",
    "variant",
    "structfield",
)
MEMBER_GROUPS = (
    ("Variants", ("variant.",)),
    ("Fields", ("structfield.",)),
    ("Methods", ("method.", "tymethod.")),
    ("Associated Items", ("associatedconstant.", "associatedtype.")),
)
BOOK_PRIORITY = {"book": 6, "rust-by-example": 3, "reference": 2, "cargo": 2}
REGISTERED_KNOWN_KEYWORD_PAGES = {"Self": "SelfTy"}


class RustError(Exception):
    """A problem that should be shown to the user as-is."""


@dataclass(frozen=True, slots=True)
class Book:
    slug: str
    title: str
    aliases: tuple[str, ...] = ()
    searchable: bool = True
    base: str | None = None

    @property
    def url(self) -> str:
        return self.base or f"{RUST_DOCS_URL}/{self.slug}/"


BOOKS: dict[str, Book] = {
    book.slug: book
    for book in (
        Book(
            "book",
            "The Rust Programming Language",
            ("tpl", "trpl", "rust-book"),
        ),
        Book("rust-by-example", "Rust by Example", ("rbe", "example", "examples")),
        Book("reference", "The Rust Reference", ("ref", "spec")),
        Book("cargo", "The Cargo Book"),
        Book("rustc", "The rustc Book", ("rustc-book",)),
        Book("rustdoc", "The rustdoc Book"),
        Book("clippy", "The Clippy Book"),
        Book("nomicon", "The Rustonomicon", ("unsafe",)),
        Book("edition-guide", "The Rust Edition Guide", ("editions", "edition")),
        Book("embedded-book", "The Embedded Rust Book", ("embedded",)),
        Book("style-guide", "The Rust Style Guide", ("style",)),
        Book("unstable-book", "The Unstable Book", ("unstable", "nightly")),
        Book("error_codes", "Rust Error Codes", ("errors",), searchable=False),
        Book(
            "rfcs",
            "The Rust RFC Book",
            ("rfc",),
            searchable=False,
            base=f"{RFCS_URL}/",
        ),
        Book(
            "std",
            "Rust Standard Library",
            ("standard library",),
            searchable=False,
        ),
        Book("core", "Rust Core Library", searchable=False),
        Book("alloc", "Rust Alloc Library", searchable=False),
        Book(
            "proc_macro",
            "Rust Procedural Macro Library",
            ("proc-macro",),
            searchable=False,
        ),
        Book("test", "Rust Test Library", searchable=False),
    )
}
BOOK_ALIASES: dict[str, str] = {name.casefold(): book.slug for book in BOOKS.values() for name in (book.slug, *book.aliases)}


@dataclass(frozen=True, slots=True)
class TocEntry:
    book: str
    title: str
    url: str


@dataclass(frozen=True, slots=True)
class BookPage:
    title: str
    paragraphs: tuple[str, ...]
    headings: tuple[str, ...]
    snippet: str | None


@dataclass(frozen=True, slots=True)
class RfcDoc:
    meta: tuple[tuple[str, str], ...]
    summary: str
    links: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class DocItem:
    path: str
    kind: str
    url: str

    @property
    def rel(self) -> str:
        return self.path.partition("::")[2]


@dataclass(slots=True)
class DocSource:
    name: str
    root: DocItem
    items: list[DocItem]
    paths: dict[str, list[DocItem]]
    tails: dict[str, list[DocItem]]


@dataclass(frozen=True, slots=True)
class DocLookup:
    item: DocItem
    member: str | None
    related: list[DocItem]
    exact: bool


@dataclass(frozen=True, slots=True)
class RustdocInfo:
    signature: str | None
    description: str
    example: str | None
    groups: tuple[tuple[str, tuple[str, ...]], ...]
    notes: tuple[str, ...]
    since: str | None
    source_href: str | None
    anchor: str | None


@dataclass(frozen=True, slots=True)
class ClippyLint:
    id: str
    group: str
    level: str
    version: str | None
    docs: str
    applicability: str | None


@dataclass(frozen=True, slots=True)
class ErrorCode:
    summary: str
    description: str
    bad: str | None
    good: str | None
    retired: bool


@dataclass(frozen=True, slots=True)
class ReleaseInfo:
    version: str
    date: str
    url: str
    body: str


@dataclass(frozen=True, slots=True)
class AdvisoryRecord:
    id: str
    summary: str
    published: str | None
    score: float | None
    severity: str | None
    url: str


@dataclass(frozen=True, slots=True)
class SourceInfo:
    name: str
    kind: str
    signature: str | None
    doc: str
    relative_path: str
    start: int
    end: int
    preview: str | None
    ref: str
    url: str


@dataclass(slots=True)
class Page:
    """One screen of a :class:`RustView`. ``body`` is called on every render so items are always fresh."""

    body: Callable[[], list[discord.ui.Item]]
    url: str | None = None
    label: str = "Open Docs"
    colour: discord.Colour = RUST_COLOUR
    links: list[tuple[str, str]] = field(default_factory=list)


class RustView(BaseLayoutView):
    """A single container with the page content, optional Previous/Next buttons and link buttons."""

    def __init__(
        self,
        author: discord.User | discord.Member,
        pages: Sequence[Page],
        *,
        timeout: float = 180,
    ) -> None:
        super().__init__(author, timeout=timeout)
        self.pages = list(pages)
        self.index = 0
        self.container = discord.ui.Container(accent_colour=self.pages[0].colour)
        self.add_item(self.container)
        self.render()

    def render(self) -> None:
        page = self.pages[self.index]
        self.container.clear_items()
        self.container.accent_colour = page.colour
        for item in page.body():
            self.container.add_item(item)

        rows: list[discord.ui.ActionRow] = []
        if len(self.pages) > 1:
            rows.append(
                discord.ui.ActionRow(
                    self._nav_button(
                        "Previous",
                        -1,
                        "\N{BLACK LEFT-POINTING TRIANGLE}",
                        disabled=self.index == 0,
                    ),
                    discord.ui.Button(
                        label=f"{self.index + 1} / {len(self.pages)}",
                        disabled=True,
                    ),
                    self._nav_button(
                        "Next",
                        1,
                        "\N{BLACK RIGHT-POINTING TRIANGLE}",
                        disabled=self.index >= len(self.pages) - 1,
                    ),
                )
            )

        links = ([(page.label, page.url)] if page.url else []) + page.links
        buttons = [discord.ui.Button(label=label[:80], url=url) for label, url in links if valid_url(url)][:5]
        if buttons:
            rows.append(discord.ui.ActionRow(*buttons))

        if rows:
            self.container.add_item(discord.ui.Separator())
            for row in rows:
                self.container.add_item(row)

    def _nav_button(self, label: str, step: int, emoji: str, *, disabled: bool) -> discord.ui.Button:
        button = discord.ui.Button(label=label, emoji=emoji, disabled=disabled)

        async def callback(interaction: discord.Interaction) -> None:
            self.index = max(0, min(len(self.pages) - 1, self.index + step))
            self.render()
            await interaction.response.edit_message(view=self)

        button.callback = callback
        return button


def make_soup(html: str) -> BeautifulSoup:
    try:
        return BeautifulSoup(html, "lxml")
    except FeatureNotFound:
        return BeautifulSoup(html, "html.parser")


def clean_text(node: Tag | None) -> str:
    """Whitespace-normalised text of a node, without pilcrow / section anchors."""
    if node is None:
        return ""
    return " ".join(node.get_text(" ").split()).replace("\N{PILCROW SIGN}", "").replace("\N{SECTION SIGN}", "").strip()


def inline_text(node: Tag) -> str:
    """Paragraph text with inline ``code`` kept as backticks and no stray spaces around punctuation."""
    for code_tag in node.find_all("code"):
        code_tag.replace_with(f"`{code_tag.get_text()}`")
    return " ".join(node.get_text().split())


def flat_text(node: Tag | None) -> str:
    """Like :func:`clean_text` but without inserting spaces between inline tags (for code signatures)."""
    if node is None:
        return ""
    return " ".join(node.get_text().split()).replace("\N{SECTION SIGN}", "").strip()


def first_sentence(value: str, limit: int = 220) -> str:
    sentence_match = re.match(r"(.+?[.!?])(?:\s|$)", value)
    return truncate(sentence_match[1] if sentence_match else value, limit)


def today_date() -> date:
    return arrow.utcnow().date()


def normalise_key(value: str) -> str:
    return re.sub(r"[\s_]+", "-", value.strip().replace("`", "").casefold())


def curated_names(items: Sequence[Any]) -> dict[str, Any]:
    """Map every normalised key, title and alias of curated entries to the entry."""
    names: dict[str, Any] = {}
    for item in items:
        for name in (item.key, item.title, *item.aliases):
            names.setdefault(normalise_key(name), item)
    return names


def version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def trim_markdown(md: str, limit: int) -> str:
    """Cut markdown at ``limit`` on a line boundary and close a code fence the cut may have left open."""
    if len(md) <= limit:
        return md
    cut = md[:limit]
    if "\n" in cut:
        cut = cut.rsplit("\n", 1)[0]
    if cut.count("```") % 2:
        cut += "\n```"
    return cut.rstrip() + "\n\N{HORIZONTAL ELLIPSIS}"


def strip_md_links(value: str) -> str:
    value = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", value)
    return re.sub(r"\[([^\]]+)\]\[[^\]]*\]", r"\1", value)


def computed_latest(today: date) -> tuple[str, date]:
    steps = max(0, (today - RELEASE_ANCHOR_DATE).days // CADENCE_DAYS)
    return (
        f"1.{RELEASE_ANCHOR_MINOR + steps}.0",
        RELEASE_ANCHOR_DATE + timedelta(days=CADENCE_DAYS * steps),
    )


def build_train(base_version: str, base_date: date, today: date) -> tuple[list[tuple[str, date]], list[tuple[str, date]]]:
    """Split the 6-week schedule around ``today`` into ``(released, upcoming)``."""
    major, minor, _ = (int(part) for part in base_version.split("."))
    entries = [(f"{major}.{minor + i}.0", base_date + timedelta(days=CADENCE_DAYS * i)) for i in range(-10, 14)]
    return [e for e in entries if e[1] <= today], [e for e in entries if e[1] > today]


def parse_toc(html: str, base_url: str) -> list[tuple[str, str]]:
    """Flatten an mdBook sidebar (``toc.html`` or ``index.html``) into ``[(title, url)]`` in reading order."""
    soup = make_soup(html)
    entries: list[tuple[str, str]] = []
    seen: set[str] = set()
    for anchor in soup.select("ol.chapter a[href]"):
        href = str(anchor.get("href") or "")
        if not href or href.startswith(("#", "http", "mailto:", "javascript:")):
            continue
        url = urljoin(base_url, href).split("#", 1)[0]
        for number in anchor.select("strong"):
            number.decompose()
        title = clean_text(anchor)
        if title and url not in seen:
            seen.add(url)
            entries.append((title, url))
    return entries


def split_book_scope(query: str) -> tuple[str | None, str]:
    """``"cargo features"`` -> ``("cargo", "features")``; no known book prefix -> ``(None, query)``."""
    head, _, rest = query.strip().partition(" ")
    slug = BOOK_ALIASES.get(head.casefold())
    if slug and rest.strip():
        return slug, rest.strip()
    return None, query.strip()


def rank_toc(entries: Sequence[TocEntry], query: str, limit: int = 6) -> list[TocEntry]:
    folded = query.casefold()
    scored: list[tuple[float, TocEntry]] = []
    for title, score, index in extract(
        query,
        [e.title for e in entries],
        processor=fuzz_utils.default_process,
        limit=20,
        score_cutoff=FUZZY_CUTOFF,
    ):
        entry = entries[index]
        bonus = BOOK_PRIORITY.get(entry.book, 0) + (10 if title.casefold() == folded else 0)
        scored.append((score + bonus, entry))
    scored.sort(key=lambda pair: -pair[0])
    return [entry for _, entry in scored[:limit]]


def extract_book_page(html: str) -> BookPage:
    soup = make_soup(html)
    root = soup.select_one("main") or soup.select_one("#content") or soup
    for noise in root.select("script, style, nav, .buttons, .nav-wrapper"):
        noise.decompose()

    title = clean_text(root.find("h1"))
    paragraphs: list[str] = []
    for paragraph in root.find_all("p"):
        line = inline_text(paragraph)
        if len(line) < MIN_BOOK_PARAGRAPH_LENGTH:
            continue
        paragraphs.append(line)
        if len(paragraphs) >= MAX_BOOK_PARAGRAPHS or sum(map(len, paragraphs)) >= MAX_BOOK_SUMMARY_LENGTH:
            break

    headings = tuple(h for h in (clean_text(node) for node in root.select("h2, h3")) if h)[:10]

    snippet: str | None = None
    for pre in root.select("pre"):
        for boring in pre.select(".boring"):
            boring.decompose()
        candidate = pre.get_text().strip("\n")
        if MIN_BOOK_SNIPPET_LENGTH <= len(candidate) <= MAX_BOOK_SNIPPET_LENGTH and "```" not in candidate:
            snippet = candidate
            break
    return BookPage(title, tuple(paragraphs), headings, snippet)


def extract_rfc(html: str, page_url: str) -> RfcDoc:
    soup = make_soup(html)
    root = soup.select_one("main") or soup.select_one("#content") or soup
    known = {
        "Feature Name",
        "Start Date",
        "RFC PR",
        "Rust Issue",
        "Tracking Issue",
        "Issue",
    }

    meta: list[tuple[str, str]] = []
    links: list[tuple[str, str]] = []
    first_list = root.find("ul")
    for item in first_list.find_all("li", recursive=False)[:6] if first_list else []:
        matched_label_value = re.match(r"^([A-Za-z ]+?):\s*(.+)$", clean_text(item))
        if not matched_label_value or matched_label_value[1].strip() not in known:
            continue
        label, value = matched_label_value[1].strip(), truncate(matched_label_value[2].strip(), 120)
        anchor = item.select_one("a[href]")
        if anchor is not None:
            href = urljoin(page_url, str(anchor["href"]))
            if valid_url(href):
                value = f"[{truncate(clean_text(anchor), 60)}]({href})"
                links.append((label if label != "Issue" else "Rust Issue", href))
        meta.append((label, value))

    paragraphs: list[str] = []
    heading = root.find(id="summary")
    siblings = heading.find_next_siblings() if isinstance(heading, Tag) else root.find_all("p")
    for sibling in siblings:
        if sibling.name in {"h1", "h2"}:
            break
        if sibling.name == "p":
            paragraphs.append(inline_text(sibling))
        if len(paragraphs) >= MAX_RFC_PREVIEW_PARAGRAPHS or sum(map(len, paragraphs)) >= MAX_RFC_PREVIEW_LENGTH:
            break
    summary = truncate(
        discord.utils.escape_mentions("\n\n".join(p for p in paragraphs if p)),
        1000,
    )
    return RfcDoc(tuple(meta), summary, tuple(links))


def build_doc_source(name: str, all_url: str, html: str) -> DocSource:
    """Index a crate from rustdoc's ``all.html`` page."""
    soup = make_soup(html)
    found: dict[tuple[str, str], DocItem] = {}
    for anchor in soup.select("ul.all-items a[href]"):
        href = str(anchor.get("href") or "")
        page = href.split("#", 1)[0]
        filename = page.rsplit("/", 1)[-1]
        kind = ITEM_KINDS.get(filename.split(".", 1)[0])
        label = clean_text(anchor).removeprefix(f"{name}::")
        if kind is None or not label or "." not in filename:
            continue
        path = f"{name}::{label}"
        found[(path, kind)] = DocItem(path, kind, urljoin(all_url, href))

        parts = page.split("/")[:-1]
        for depth in range(1, len(parts) + 1):
            module = f"{name}::{'::'.join(parts[:depth])}"
            found.setdefault(
                (module, "module"),
                DocItem(
                    module,
                    "module",
                    urljoin(all_url, "/".join(parts[:depth]) + "/index.html"),
                ),
            )

    if name == "std":
        for primitive in PRIMITIVE_TYPES:
            path = f"std::{primitive}"
            found.setdefault(
                (path, "primitive"),
                DocItem(
                    path,
                    "primitive",
                    f"{RUST_DOCS_URL}/std/primitive.{primitive}.html",
                ),
            )
        for word in all_keywords():
            page = REGISTERED_KNOWN_KEYWORD_PAGES.get(word, word)
            if re.fullmatch(r"\w+", word):
                path = f"std::{word}"
                found.setdefault(
                    (path, "keyword"),
                    DocItem(
                        path,
                        "keyword",
                        f"{RUST_DOCS_URL}/std/keyword.{page}.html",
                    ),
                )

    items = list(found.values())
    paths: dict[str, list[DocItem]] = {}
    tails: dict[str, list[DocItem]] = {}
    for item in items:
        paths.setdefault(item.rel, []).append(item)
        tails.setdefault(item.rel.rsplit("::", 1)[-1].casefold(), []).append(item)
    return DocSource(
        name,
        DocItem(name, "crate", urljoin(all_url, "index.html")),
        items,
        paths,
        tails,
    )


def split_doc_query(query: str) -> tuple[str | None, list[str], str | None]:
    """``"std::vec::Vec<T>::push"`` -> ``("std", ["vec", "Vec", "push"], None)``."""
    cleaned = query.strip().strip("`").strip()
    hint: str | None = None
    if cleaned.endswith("!"):
        hint, cleaned = "macro", cleaned[:-1]
    cleaned = cleaned.removesuffix("()")

    stripped = GENERICS_PATTERN.sub("", cleaned)
    while stripped != cleaned:
        cleaned = stripped
        stripped = GENERICS_PATTERN.sub("", cleaned)

    if "::" not in cleaned and re.fullmatch(r"\w+(?:\.\w+)+", cleaned):
        cleaned = cleaned.replace(".", "::")
    segments = [part for part in cleaned.split("::") if part]
    crate: str | None = None
    if segments and segments[0] in {"std", "core", "alloc"}:
        crate, segments = segments[0], segments[1:]
    return crate, segments, hint


def doc_rank(item: DocItem, wanted: str, hint: str | None, *, owner: bool = False) -> tuple[int, int, int, int, int]:
    """Sort key: best match first. An *owner* (the type before ``::member``) prefers types over modules and macros."""
    tail = item.rel.rsplit("::", 1)[-1]
    case = 0 if tail == wanted else 1
    kind = KIND_RANK.get(item.kind, 9)
    if owner and item.kind in {"module", "macro", "function"}:
        kind = 8
    first = 0 if hint and item.kind == hint else 1
    if owner:
        return (first, kind, case, item.rel.count("::"), len(item.rel))
    return (first, case, kind, item.rel.count("::"), len(item.rel))


def lookup_doc_item(
    source: DocSource,
    segments: Sequence[str],
    hint: str | None = None,
    *,
    fuzzy: bool = True,
) -> DocLookup | None:
    def find(parts: Sequence[str], *, owner: bool = False) -> list[DocItem]:
        want = "::".join(parts)
        candidates = list(source.paths.get(want) or [])
        if not candidates or owner:
            # An owner may be written in any case (`vec.push`), so widen the exact hit with case-insensitive tail matches.
            folded = want.casefold()
            candidates += [
                item
                for item in source.tails.get(parts[-1].casefold(), ())
                if item not in candidates and (item.rel.casefold() == folded or item.rel.casefold().endswith(f"::{folded}"))
            ]
        return sorted(
            candidates,
            key=lambda item: doc_rank(item, parts[-1], hint, owner=owner),
        )

    hit = find(segments)
    if hit:
        return DocLookup(hit[0], None, hit[1:6], exact=True)
    if len(segments) >= MIN_PATH_SEGMENTS:
        hit = find(segments[:-1], owner=True)
        if hit:
            return DocLookup(hit[0], segments[-1], hit[1:6], exact=True)
    if not fuzzy:
        return None

    best_match = extractOne(
        segments[-1].casefold(),
        list(source.tails),
        scorer=fuzz.ratio,
        processor=fuzz_utils.default_process,
    )
    if best_match is None or best_match[1] < DOC_FUZZY_CUTOFF:
        return None
    candidates = sorted(
        source.tails[best_match[0]],
        key=lambda item: doc_rank(item, segments[-1], hint),
    )
    return DocLookup(candidates[0], None, candidates[1:6], exact=False)


def extract_rustdoc_item(html: str, member: str | None) -> RustdocInfo:  # noqa: PLR0912, PLR0915
    """Pull signature, docs, stability and members out of a rustdoc item page (or one member of it)."""
    soup = make_soup(html)
    root = soup.select_one("section#main-content, main") or soup
    heading = root.select_one(".main-heading")

    target: Tag | None = None
    anchor: str | None = None
    if member:
        for prefix in MEMBER_PREFIXES:
            found = root.find(id=f"{prefix}.{member}")
            if isinstance(found, Tag):
                target, anchor = found, f"{prefix}.{member}"
                break

    scope: Tag | None = None
    doc_node: Tag | None
    signature: str | None = None
    if target is not None:
        summary_node = target.find_parent("summary")
        scope = summary_node.find_parent("details") if summary_node is not None else None
        doc_node = scope.find("div", class_="docblock") if scope is not None else target.find_next_sibling("div", class_="docblock")
        header_node = target if "code-header" in (target.get("class") or []) else target.select_one(".code-header, code")
        if header_node is not None:
            signature = truncate(flat_text(header_node), 400)
    else:
        doc_node = root.select_one("details.top-doc div.docblock") or root.select_one("div.docblock")
        declaration = root.select_one("pre.item-decl")
        if declaration is not None:
            signature = truncate(declaration.get_text().strip().replace("```", "'''"), 600)

    paragraphs: list[str] = []
    example: str | None = None
    if doc_node is not None:
        for paragraph in doc_node.find_all("p", recursive=False)[:4]:
            line = inline_text(paragraph)
            if line:
                paragraphs.append(line)
            if sum(map(len, paragraphs)) >= MAX_RUSTDOC_DESCRIPTION_LENGTH:
                break
        for pre in doc_node.find_all("pre"):
            for boring in pre.select(".boring"):
                boring.decompose()
            snippet = pre.get_text().strip("\n")
            if snippet and len(snippet) <= MAX_RUSTDOC_SNIPPET_LENGTH and "```" not in snippet:
                example = snippet
                break
    description = truncate(discord.utils.escape_mentions("\n\n".join(paragraphs)), 1100)

    groups: list[tuple[str, tuple[str, ...]]] = []
    if target is None:
        tables = root.select("dl.item-table")
        if tables:
            for table in tables[:8]:
                label = clean_text(table.find_previous_sibling(["h2", "h3"]))
                names = tuple(n for n in (clean_text(a) for a in table.select("dt > a")) if n)[:24]
                if label and names:
                    groups.append((label, names))
        else:
            buckets: dict[str, list[str]] = {label: [] for label, _ in MEMBER_GROUPS}
            for element in root.find_all(id=True):
                ident = str(element["id"])
                for label, prefixes in MEMBER_GROUPS:
                    prefix = next((p for p in prefixes if ident.startswith(p)), None)
                    if prefix is None:
                        continue
                    name = ident[len(prefix) :]
                    if "." not in name and name not in buckets[label]:
                        buckets[label].append(name)
                    break
            groups = [(label, tuple(names[:30])) for label, names in buckets.items() if names]

    stab_nodes: list[Tag] = []
    if scope is not None:
        stab_nodes = list(scope.select(".item-info .stab"))
    elif heading is not None:
        stab_nodes = list(heading.select(".stab"))
        for sibling in heading.find_next_siblings():
            if sibling.name in {"h2", "details"}:
                break
            stab_nodes += sibling.select(".stab")
            if "stab" in (sibling.get("class") or []):
                stab_nodes.append(sibling)
    notes = tuple(dict.fromkeys(truncate(clean_text(n), 220) for n in stab_nodes if clean_text(n)))[:3]

    since_node = (
        (target.select_one("span.since") if target is not None else None)
        or (heading.select_one("span.since") if heading is not None else None)
        or root.select_one(".sub-heading span.since")
    )
    source_node = (
        (target.select_one("a.src") if target is not None else None)
        or (heading.select_one("a.src") if heading is not None else None)
        or root.select_one("a.src")
    )
    source_href = str(source_node.get("href")) if source_node is not None and source_node.get("href") else None
    return RustdocInfo(
        signature,
        description,
        example,
        tuple(groups),
        notes,
        clean_text(since_node) or None,
        source_href,
        anchor,
    )


def parse_clippy(data: Any) -> dict[str, ClippyLint]:
    raw = data if isinstance(data, list) else (data.get("lints") if isinstance(data, dict) else None) or []
    lints: dict[str, ClippyLint] = {}
    for entry in raw:
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
            continue
        applicability = entry.get("applicability")
        if isinstance(applicability, dict):
            applicability = applicability.get("applicability")
        lints[entry["id"].casefold()] = ClippyLint(
            entry["id"],
            str(entry.get("group") or "unknown"),
            str(entry.get("level") or "allow"),
            str(entry["version"]) if entry.get("version") else None,
            str(entry.get("docs") or ""),
            str(applicability) if applicability else None,
        )
    return lints


def clean_clippy_md(md: str) -> str:
    """Normalise rustdoc-style fences and drop hidden ``# `` lines so the markdown renders on Discord."""
    out: list[str] = []
    lang: str | None = None
    for line in md.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            if lang is None:
                tokens = stripped[3:].replace(",", " ").split()
                first = tokens[0] if tokens else ""
                lang = "rust" if first in RUSTDOC_FENCE_ATTRS else first
                out.append(f"```{lang}")
            else:
                lang = None
                out.append("```")
            continue
        if lang == "rust" and HIDDEN_LINE_PATTERN.match(line):
            continue
        out.append(line)
    return "\n".join(out)


def split_md_sections(md: str) -> dict[str, str]:
    sections: dict[str, list[str]] = {}
    current = "Summary"
    in_fence = False
    for line in md.splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
        heading = None if in_fence else re.match(r"^#{2,4}\s+(.+?)\s*$", line)
        if heading:
            current = heading[1]
            continue
        sections.setdefault(current, []).append(line)
    return {name: "\n".join(lines).strip() for name, lines in sections.items() if "".join(lines).strip()}


def extract_error_code(html: str) -> ErrorCode:
    soup = make_soup(html)
    root = soup.select_one("main") or soup.select_one("#content") or soup
    for boring in root.select("span.boring"):
        boring.decompose()
    retired = "no longer emitted" in root.get_text()

    bad: str | None = None
    good: str | None = None
    for pre in root.select("pre"):
        snippet = pre.get_text().strip("\n")
        if not snippet or len(snippet) > MAX_ERROR_SNIPPET_LENGTH or "```" in snippet:
            continue
        classes = " ".join(c for tag in pre.select("code") for c in (tag.get("class") or []))
        if "compile_fail" in classes:
            bad = bad or snippet
        elif good is None and bad is not None:
            good = snippet
    paragraphs = [inline_text(p) for p in root.find_all("p") if len(p.get_text(strip=True)) > MIN_ERROR_PARAGRAPH_LENGTH][:4]
    description = truncate(
        discord.utils.escape_mentions("\n\n".join(paragraphs)),
        MAX_ERROR_DESCRIPTION_LENGTH,
    )
    return ErrorCode(
        first_sentence(paragraphs[0]) if paragraphs else "",
        description,
        bad,
        good,
        retired,
    )


def parse_release_notes(body: str) -> list[tuple[str, list[str]]]:
    """Split a rust-lang/rust release body (setext or ATX headings) into ``[(section, [bullets])]``."""
    lines = body.replace("\r", "").splitlines()
    sections: list[tuple[str, list[str]]] = []
    for index, line in enumerate(lines):
        following = lines[index + 1].strip() if index + 1 < len(lines) else ""
        atx = re.match(r"^#{1,4}\s+(.+?)\s*$", line)
        if atx:
            sections.append((atx[1], []))
        elif line.strip() and re.fullmatch(r"-{3,}", following):
            sections.append((line.strip(), []))
        elif sections and line.lstrip().startswith(("- ", "* ")):
            bullet = line.lstrip()[2:].strip()
            if bullet.startswith("[") and re.search(r"\]\[\d+\]$", bullet):
                bullet = re.sub(r"\]\[\d+\]$", "", bullet[1:])
            bullet = strip_md_links(bullet)
            sections[-1][1].append(truncate(re.sub(r"<[^>]+>", "", bullet), 170))
    return [(name, bullets) for name, bullets in sections if bullets and not name.startswith("Version ")]


def parse_releases(data: Any) -> list[ReleaseInfo]:
    releases: list[ReleaseInfo] = []
    for entry in data if isinstance(data, list) else []:
        if not isinstance(entry, dict) or entry.get("draft") or entry.get("prerelease"):
            continue
        tag = str(entry.get("tag_name") or "")
        if not RELEASE_TAG_PATTERN.match(tag):
            continue
        body = str(entry.get("body") or "")
        release_date_match = RELEASE_DATE_PATTERN.search(body[:200])
        iso = release_date_match[1] if release_date_match else str(entry.get("published_at") or "")[:10]
        if iso:
            releases.append(
                ReleaseInfo(
                    tag,
                    iso,
                    str(entry.get("html_url") or f"{RUST_REPO_URL}/releases/tag/{tag}"),
                    body,
                )
            )
    releases.sort(key=lambda r: version_key(r.version), reverse=True)
    return releases


def cvss_of(metrics: dict[str, Any]) -> tuple[float | None, str | None]:
    for key in (
        "cvssMetricV40",
        "cvssMetricV31",
        "cvssMetricV30",
        "cvssMetricV2",
    ):
        entries = metrics.get(key) or []
        if not entries:
            continue
        entry = next((e for e in entries if e.get("type") == "Primary"), entries[0])
        data = entry.get("cvssData") or {}
        severity = data.get("baseSeverity") or entry.get("baseSeverity")
        score = data.get("baseScore")
        return (float(score) if isinstance(score, (int, float)) else None), (str(severity).upper() if severity else None)
    return None, None


def parse_nvd(data: dict[str, Any]) -> list[AdvisoryRecord]:
    records: list[AdvisoryRecord] = []
    for wrapper in data.get("vulnerabilities") or []:
        cve = wrapper.get("cve") or {}
        cve_id = cve.get("id")
        if not isinstance(cve_id, str):
            continue
        summary = next(
            (d.get("value", "") for d in cve.get("descriptions") or [] if d.get("lang") == "en"),
            "",
        )
        score, severity = cvss_of(cve.get("metrics") or {})
        records.append(
            AdvisoryRecord(
                cve_id,
                summary,
                cve.get("published"),
                score,
                severity,
                f"{NVD_DETAIL_URL}/{cve_id}",
            )
        )
    records.sort(key=lambda r: r.published or "", reverse=True)
    return records[:MAX_CVES]


def parse_osv(vuln: Any) -> AdvisoryRecord | None:
    if not isinstance(vuln, dict) or not isinstance(vuln.get("id"), str) or vuln.get("withdrawn"):
        return None
    vuln_id: str = vuln["id"]
    summary = str(vuln.get("summary") or str(vuln.get("details") or "").strip().split("\n\n", 1)[0])
    database = vuln.get("database_specific") or {}
    severity = str(database["severity"]).upper() if isinstance(database.get("severity"), str) else None
    if severity == "MODERATE":
        severity = "MEDIUM"
    cve = next(
        (a for a in vuln.get("aliases") or [] if str(a).startswith("CVE-")),
        None,
    )
    if cve:
        summary = f"({cve}) {summary}"
    url = f"{RUSTSEC_URL}/{vuln_id}.html" if vuln_id.startswith("RUSTSEC-") else f"{OSV_DETAIL_URL}/{vuln_id}"
    return AdvisoryRecord(vuln_id, summary, vuln.get("published"), None, severity, url)


def tutorial_items(name: str, content: str, score: float | None = None) -> list[discord.ui.Item]:
    subtitle = "Rust Tutorial" + (f"{DOT}match {score:.0f}%" if score is not None and score < 100 else "")  # noqa: PLR2004
    return collect(
        header(f"Tutorial: `{name}`", subtitle),
        discord.ui.Separator(),
        discord.ui.TextDisplay(truncate(content, BODY_LIMIT)),
    )


def tutorial_list_items(names: Sequence[str], chunk: Sequence[str], total: int) -> list[discord.ui.Item]:
    subtitle = f"{total} tutorial{'' if total == 1 else 's'} available{DOT}use `rust tutorial <name>`"
    listing = "\n".join(f"\N{BULLET} `{name}`" for name in chunk)
    return collect(
        header("Available Rust Tutorials", subtitle),
        discord.ui.Separator(),
        discord.ui.TextDisplay(listing or "*No tutorials loaded.*"),
        discord.ui.TextDisplay(f"-# Quick lookup: {pack(names, 400)}"),
    )


def concept_items(concept: RustConcept) -> list[discord.ui.Item]:
    return collect(
        header(concept.title, "Rust Concept", concept.summary),
        discord.ui.Separator(),
        discord.ui.TextDisplay(f"```rust\n{concept.example}\n```"),
    )


def topic_list_items(title: str, command: str, entries: Sequence[tuple[str, str]]) -> list[discord.ui.Item]:
    listing = "\n".join(f"\N{BULLET} `{key}` \N{EM DASH} {safe(name, 70)}" for key, name in entries)
    return collect(
        header(title, f"{len(entries)} topics{DOT}use `{command} <topic>`"),
        discord.ui.Separator(),
        discord.ui.TextDisplay(listing),
    )


def books_list_items(
    books: Sequence[Book] | None = None,
) -> list[discord.ui.Item]:
    listed_books = books if books is not None else tuple(BOOKS.values())
    listing = "\n".join(f"\N{BULLET} [{book.title}]({book.url}) \N{EM DASH} `{book.slug}`" for book in listed_books)
    return collect(
        header(
            "Rust Books & Guides",
            f"{len(listed_books)} books{DOT}search with `rust book <query>` or scope with `rust book cargo <query>`",
        ),
        discord.ui.Separator(),
        discord.ui.TextDisplay(listing),
    )


def book_items(entry: TocEntry, page: BookPage | None, related: Sequence[TocEntry]) -> list[discord.ui.Item]:
    book = BOOKS[entry.book]
    top = header(f"[{safe(entry.title, 90)}]({entry.url})", f"{book.title}")
    body = (
        truncate(discord.utils.escape_mentions("\n\n".join(page.paragraphs)), 1100)
        if page and page.paragraphs
        else "*No preview available. Open the chapter to read it.*"
    )
    snippet = discord.ui.TextDisplay(f"**Example**\n```rust\n{page.snippet}\n```") if page and page.snippet else None
    outline = "\n".join(f"\N{BULLET} {safe(h, 70)}" for h in page.headings[:8]) if page and page.headings else ""
    related_lines = [f"\N{BULLET} [{safe(r.title, 70)}]({r.url}) \N{EM DASH} *{BOOKS[r.book].title}*" for r in related if r.url != entry.url]
    return collect(
        top,
        discord.ui.Separator(),
        discord.ui.TextDisplay(body),
        snippet,
        discord.ui.TextDisplay(f"**In this chapter**\n{outline}") if outline else None,
        discord.ui.Separator() if related_lines else None,
        discord.ui.TextDisplay("**Related Chapters**\n" + "\n".join(related_lines[:5])) if related_lines else None,
    )


def rfc_items(number: int, name: str, url: str, doc: RfcDoc | None) -> list[discord.ui.Item]:
    top = header(f"[RFC {number} \N{EM DASH} {safe(name, 120)}]({url})", "Rust RFC")
    summary = doc.summary if doc and doc.summary else "*No summary preview available. Open the RFC to read it.*"
    details = facts(*doc.meta) if doc and doc.meta else None
    return collect(
        top,
        discord.ui.Separator(),
        discord.ui.TextDisplay(summary),
        discord.ui.Separator() if details else None,
        details,
    )


def doc_items(source: DocSource, lookup: DocLookup, info: RustdocInfo | None, url: str) -> list[discord.ui.Item]:
    item = lookup.item
    found_member = lookup.member if info is not None and info.anchor else None
    title = f"{item.path}::{found_member}" if found_member else item.path
    subtitle = f"Rust {source.name}{DOT}{item.kind}" + (f"{DOT}since {info.since}" if info and info.since else "")
    top = header(f"[`{title}`]({url})", subtitle)

    description = info.description if info and info.description else "*No documentation preview available. Open the docs to read more.*"
    missing = (
        discord.ui.TextDisplay(f"*No documented member named `{lookup.member}` was found, so this is `{item.path}` itself.*")
        if lookup.member and not found_member
        else None
    )
    fuzzy = discord.ui.TextDisplay("*No exact match, so this is the closest one.*") if not lookup.exact else None
    notes = discord.ui.TextDisplay("\n".join(f"\N{WARNING SIGN} {note}" for note in info.notes)) if info and info.notes else None
    signature = discord.ui.TextDisplay(f"```rust\n{info.signature}\n```") if info and info.signature else None
    example = discord.ui.TextDisplay(f"**Example**\n```rust\n{truncate(info.example, 500)}\n```") if info and info.example else None
    groups = (
        discord.ui.TextDisplay("\n".join(f"**{label}**\n{pack(list(names), 280)}" for label, names in info.groups[:4]))
        if info and info.groups
        else None
    )
    related_lines = [f"\N{BULLET} [`{r.path}`]({r.url}) \N{EM DASH} *{r.kind}*" for r in lookup.related[:4]]
    related = discord.ui.TextDisplay("**Also matches**\n" + "\n".join(related_lines)) if related_lines else None
    return collect(
        top,
        discord.ui.Separator(),
        fuzzy,
        missing,
        notes,
        signature,
        discord.ui.TextDisplay(description),
        example,
        discord.ui.Separator() if groups or related else None,
        groups,
        related,
    )


def since_items(_source: DocSource, lookup: DocLookup, info: RustdocInfo | None, url: str) -> list[discord.ui.Item]:
    item = lookup.item
    found_member = lookup.member if info is not None and info.anchor else None
    title = f"{item.path}::{found_member}" if found_member else item.path
    if info is None or (info.since is None and not info.notes):
        body = (
            "*rustdoc shows no stability information for this item, so it is probably part of the original 1.0 API or documented under its parent.*"
        )
    elif info.since:
        body = f"Stable since **Rust {info.since}**."
    else:
        body = "**Not stable.** rustdoc lists no stable version for this item."
    return collect(
        header(
            f"[`{title}`]({url})",
            f"Stability & Version History{DOT}{item.kind}",
        ),
        discord.ui.Separator(),
        discord.ui.TextDisplay(body),
        discord.ui.TextDisplay("\n".join(f"\N{WARNING SIGN} {note}" for note in info.notes)) if info and info.notes else None,
        facts(
            (
                "Signature",
                f"`{truncate(info.signature, 160)}`" if info and info.signature else None,
            )
        ),
    )


def source_items(info: SourceInfo) -> list[discord.ui.Item]:
    return collect(
        header(
            f"[`{info.name}`]({info.url})",
            f"Rust Source{DOT}{info.kind}",
            safe(info.doc, 260),
        ),
        discord.ui.Separator(),
        discord.ui.TextDisplay(f"```rust\n{info.signature}\n```") if info.signature else None,
        facts(
            ("File", f"`{info.relative_path}`"),
            ("Lines", f"`{info.start}\N{EN DASH}{info.end}`"),
            ("Git ref", f"`{info.ref}`"),
        ),
        discord.ui.TextDisplay(f"**Preview**\n```rust\n{info.preview}\n```") if info.preview else None,
    )


def keyword_items(
    name: str,
    kind: str,
    edition: str | None,
    info: RustdocInfo | None,
    doc_url: str,
) -> list[discord.ui.Item]:
    description = info.description if info and info.description else "*No standard-library page exists for this keyword. See the Reference.*"
    if kind == "Reserved Keyword" and not (info and info.description):
        description = "Reserved for possible future use. It cannot be used as an identifier."
    return collect(
        header(f"[`{name}`]({doc_url})", f"Rust {kind}"),
        discord.ui.Separator(),
        discord.ui.TextDisplay(description),
        discord.ui.TextDisplay(f"**Example**\n```rust\n{truncate(info.example, 600)}\n```") if info and info.example else None,
        facts(
            ("Category", kind),
            ("Edition", edition),
            ("Raw identifier", f"`r#{name}`" if name.isidentifier() else None),
        ),
    )


def syntax_items(info: SyntaxInfo, doc_url: str) -> list[discord.ui.Item]:
    return collect(
        header(
            f"[`{info.symbol}` \N{EM DASH} {info.title}]({doc_url})",
            f"Rust Syntax{DOT}{info.category}",
            info.summary,
        ),
        discord.ui.Separator(),
        facts(
            ("Symbol", f"`{info.symbol}`"),
            ("Aliases", ", ".join(f"`{a}`" for a in info.aliases[:6]) or None),
        ),
        discord.ui.Separator(),
        discord.ui.TextDisplay(f"**Example**\n```rust\n{info.example}\n```"),
    )


def error_code_items(code_id: str, url: str, info: ErrorCode) -> list[discord.ui.Item]:
    return collect(
        header(f"[`{code_id}`]({url})", "Rust Compiler Error", info.summary),
        discord.ui.Separator(),
        discord.ui.TextDisplay("\N{WARNING SIGN} *This error code is no longer emitted by the compiler.*") if info.retired else None,
        discord.ui.TextDisplay(info.description) if info.description else None,
        discord.ui.TextDisplay(f"**\N{CROSS MARK} Erroneous code**\n```rust\n{info.bad}\n```") if info.bad else None,
        discord.ui.TextDisplay(f"**\N{WHITE HEAVY CHECK MARK} Fixed**\n```rust\n{info.good}\n```") if info.good else None,
        facts(("Explain locally", f"`rustc --explain {code_id}`")),
    )


def lint_items(lint: ClippyLint) -> list[discord.ui.Item]:
    sections = split_md_sections(clean_clippy_md(lint.docs))
    what = sections.get("What it does") or sections.get("Summary", "")
    why = sections.get("Why is this bad?") or sections.get("Why restrict this?") or sections.get("Why is this bad")
    example = sections.get("Example") or sections.get("Examples")
    known = sections.get("Known problems")
    return collect(
        header(
            f"[`clippy::{lint.id}`]({CLIPPY_INDEX_URL}#{lint.id})",
            f"Clippy Lint{DOT}{lint.group}",
            first_sentence(what, 220) if what else "",
        ),
        discord.ui.Separator(),
        discord.ui.TextDisplay(f"**What it does**\n{trim_markdown(what, 450)}") if what else None,
        discord.ui.TextDisplay(f"**Why is this bad?**\n{trim_markdown(why, 350)}") if why else None,
        discord.ui.TextDisplay(f"**Example**\n{trim_markdown(example, 650)}") if example else None,
        discord.ui.TextDisplay(f"**Known problems**\n{trim_markdown(known, 300)}") if known else None,
        facts(
            ("Group", f"`{lint.group}`"),
            ("Default level", f"`{lint.level}`"),
            ("Since", f"Rust `{lint.version}`" if lint.version else None),
            (
                "Auto-fix",
                f"`{lint.applicability}`" if lint.applicability and lint.applicability != "Unspecified" else None,
            ),
            ("Enable", f"`#![warn(clippy::{lint.id})]`"),
        ),
    )


def crate_items(data: dict[str, Any], ver: dict[str, Any], deps: list[dict[str, Any]] | None) -> list[discord.ui.Item]:
    crate = data.get("crate") or {}
    name = safe(crate.get("name"), 80)
    version = safe(ver.get("num"), 40)
    page_url = f"{CRATES_URL}/{quote(str(crate.get('name') or ''), safe='')}"

    raw_features = ver.get("features")
    features = raw_features if isinstance(raw_features, dict) else {}
    default_features = features.get("default")
    default = [str(feature) for feature in default_features] if isinstance(default_features, list) else []
    optional = [f for f in features if f != "default"]
    normal = list(dict.fromkeys(f"{d.get('crate_id')} {d.get('req')}" for d in deps or [] if d.get("kind") == "normal"))
    keywords = [str(k.get("id") if isinstance(k, dict) else k) for k in (data.get("keywords") or [])][:6]
    categories = [str(c.get("category") if isinstance(c, dict) else c) for c in (data.get("categories") or [])][:3]
    size = ver.get("crate_size")

    parts = version.split("-")[0].split(".")
    spec = ".".join(parts[:3] if parts[:2] == ["0", "0"] else parts[:2])

    warnings = [f"\N{WARNING SIGN} Version `{version}` was **yanked**."] if ver.get("yanked") else []
    return collect(
        header(
            f"[{name}]({page_url})",
            f"crates.io{DOT}v{version}",
            safe(crate.get("description"), 220),
        ),
        discord.ui.Separator(),
        discord.ui.TextDisplay("\n".join(warnings)) if warnings else None,
        facts(
            ("Version", f"`{version}`"),
            ("Published", dated(ver.get("created_at"))),
            (
                "MSRV",
                f"Rust `{safe(ver.get('rust_version'), 20)}`" if ver.get("rust_version") else None,
            ),
            (
                "Edition",
                f"`{safe(ver.get('edition'), 10)}`" if ver.get("edition") else None,
            ),
            ("License", safe(ver.get("license"), 60) or None),
            (
                "Downloads",
                f"{int(crate.get('downloads') or 0):,} total{DOT}{int(crate.get('recent_downloads') or 0):,} recent",
            ),
            (
                "Size",
                f"`{size / 1024:.1f} KiB`" if isinstance(size, (int, float)) else None,
            ),
            (
                "Features",
                f"{len(optional)}{DOT}default: {pack(default, 120) if default else 'none'}" if optional or default else None,
            ),
            (
                "Dependencies",
                f"{len(normal)}: {pack([n.split()[0] for n in normal[:10]], 300)}" if normal else ("0" if deps is not None else None),
            ),
            ("Categories", ", ".join(categories) or None),
            ("Keywords", pack(keywords, 150) if keywords else None),
        ),
        discord.ui.Separator(),
        discord.ui.TextDisplay(f'**Install**\n```sh\ncargo add {name}\n```\n```toml\n{name} = "{spec}"\n```'),
    )


def channel_items(
    released: Sequence[tuple[str, date]],
    upcoming: Sequence[tuple[str, date]],
    edition: EditionInfo,
) -> list[discord.ui.Item]:
    stable_v, stable_d = released[-1]
    beta_v, beta_d = upcoming[0]
    night_v, night_d = upcoming[1]

    def stamp(day: date) -> str:
        return f"{when(day.isoformat(), 'D')} ({when(day.isoformat())})"

    lines = [
        f"**\N{LARGE GREEN CIRCLE} Stable** \N{EM DASH} Rust `{stable_v}`\n-# Released {stamp(stable_d)}",
        f"**\N{LARGE YELLOW CIRCLE} Beta** \N{EM DASH} Rust `{beta_v}`\n-# Becomes stable {stamp(beta_d)}",
        f"**\N{LARGE ORANGE CIRCLE} Nightly** \N{EM DASH} Rust `{night_v}`\n-# Becomes beta {stamp(beta_d)}{DOT}stable {stamp(night_d)}",
    ]
    return collect(
        header(
            "Rust Release Channels",
            f"Latest edition: `{edition.key}`{DOT}new stable every 6 weeks",
        ),
        discord.ui.Separator(),
        discord.ui.TextDisplay("\n\n".join(lines)),
        discord.ui.TextDisplay(
            "-# Rust has no LTS: only the latest stable receives fixes. Upgrade with `rustup update`. Versions follow the fixed 6-week train."
        ),
    )


def recent_releases_items(rows: Sequence[tuple[str, str]], *, estimated: bool) -> list[discord.ui.Item]:
    lines = "\n".join(f"**Rust {version}**{DOT}{when(iso, 'D')}{DOT}{when(iso)}" for version, iso in rows)
    note = (
        "-# Estimated from the 6-week release train (GitHub was unreachable)."
        if estimated
        else "-# Includes point releases. Source: rust-lang/rust GitHub releases."
    )
    return collect(
        header("Recent Rust Releases", f"{len(rows)} releases"),
        discord.ui.Separator(),
        discord.ui.TextDisplay(lines or "*No releases found.*"),
        discord.ui.TextDisplay(note),
    )


def whatsnew_items(version: str, iso: str, chunk: Sequence[tuple[str, list[str]]], url: str) -> list[discord.ui.Item]:
    blocks = [
        discord.ui.TextDisplay(f"**{safe(name, 60)}**\n" + "\n".join(f"\N{BULLET} {bullet}" for bullet in bullets[:4])) for name, bullets in chunk
    ]
    return collect(
        header(f"[Rust {version}]({url})", f"Release Notes{DOT}{dated(iso)}"),
        discord.ui.Separator(),
        *blocks,
    )


def download_items(version: str, latest: str, found: Sequence[str], notes_url: str) -> list[discord.ui.Item]:
    note = (
        "Latest stable release. `rustup update stable` upgrades in place."
        if version == latest
        else f"Older release. Only the latest stable (`{latest}`) receives fixes."
    )
    return collect(
        header(f"[Rust {version}]({notes_url})", "Download"),
        discord.ui.Separator(),
        facts(
            (
                "Available files",
                ", ".join(found) if found else "see the dist directory",
            ),
            ("Latest stable", f"`{latest}`"),
        ),
        discord.ui.TextDisplay(note),
        discord.ui.TextDisplay(f"**Install with rustup**\n```sh\nrustup toolchain install {version}\nrustup default {version}\n```"),
        discord.ui.TextDisplay(f"-# Or run `rustup update` for the newest stable{DOT}`rustup toolchain install nightly` for nightly."),
    )


def countdown_items(released: Sequence[tuple[str, date]], upcoming: Sequence[tuple[str, date]]) -> list[discord.ui.Item]:
    def stamp(day: date) -> str:
        return f"{when(day.isoformat(), 'D')} ({when(day.isoformat())})"

    stable_v, stable_d = released[-1]
    next_v, next_d = upcoming[0]
    lines = "\n".join(f"\N{BULLET} **Rust {v}** \N{EM DASH} {stamp(d)}" for v, d in upcoming[1:6])
    days = (next_d - today_date()).days
    return collect(
        header(
            "Rust Release Countdown",
            f"{days} day{'' if days == 1 else 's'} until Rust {next_v}",
        ),
        discord.ui.Separator(),
        discord.ui.TextDisplay(f"**Next stable**: Rust `{next_v}` {stamp(next_d)}"),
        discord.ui.TextDisplay(f"**Current stable**: Rust `{stable_v}` released {stamp(stable_d)}"),
        discord.ui.Separator() if lines else None,
        discord.ui.TextDisplay(f"**Coming up**\n{lines}") if lines else None,
        discord.ui.TextDisplay("-# Beta branches off and the next stable ships every 6 weeks, on a Thursday."),
    )


def cve_items(
    label: str,
    chunk: Sequence[AdvisoryRecord],
    number: int,
    pages: int,
    total: int,
    source: str,
) -> list[discord.ui.Item]:
    subtitle = f"{source}{DOT}{total} result{'' if total == 1 else 's'}{DOT}page {number}/{pages}"
    if not chunk:
        return collect(
            header(f"Security: {label}", subtitle),
            discord.ui.Separator(),
            discord.ui.TextDisplay("*No advisories are listed for this query.* That means none are recorded there, not that none exist."),
        )
    lines = []
    for record in chunk:
        badge = SEVERITY_BADGES.get(record.severity or "", "\N{MEDIUM WHITE CIRCLE}")
        if record.score is not None:
            rating = f"**{record.score:.1f} {record.severity}**"
        else:
            rating = f"**{record.severity}**" if record.severity else "*unscored*"
        published = when(record.published, "D") or "unknown date"
        summary = safe(record.summary, 190) or "*No description.*"
        lines.append(f"{badge} [{record.id}]({record.url}) \N{EM DASH} {rating}{DOT}{published}\n-# {summary}")
    return collect(
        header(f"Security: {label}", subtitle),
        discord.ui.Separator(),
        discord.ui.TextDisplay("\n\n".join(lines)),
        discord.ui.TextDisplay(f"-# Source: {source}. Newest first. Rust toolchain advisories: https://www.rust-lang.org/policies/security"),
    )


def gotcha_items(info: GotchaInfo) -> list[discord.ui.Item]:
    return collect(
        header(info.title, "Rust Gotcha", info.summary),
        discord.ui.Separator(),
        discord.ui.TextDisplay(f"**\N{CROSS MARK} The trap**\n```rust\n{info.bad}\n```"),
        discord.ui.TextDisplay(f"**\N{WHITE HEAVY CHECK MARK} The fix**\n```rust\n{info.good}\n```"),
        facts(("Why", info.why)),
    )


def idiom_items(info: IdiomInfo) -> list[discord.ui.Item]:
    return collect(
        header(
            info.title,
            f"Rust Idiom{DOT}Rust {info.since}+" if info.since else "Rust Idiom",
            info.summary,
        ),
        discord.ui.Separator(),
        discord.ui.TextDisplay(f"```rust\n{info.example}\n```"),
        facts(("Note", info.notes)),
    )


def complexity_items(info: ComplexityInfo) -> list[discord.ui.Item]:
    return collect(
        header(info.title, f"Rust std Complexity{DOT}{info.category}", info.summary),
        discord.ui.Separator(),
        facts(*info.rows),
        discord.ui.Separator(),
        discord.ui.TextDisplay("**Notes**\n" + "\n".join(f"\N{BULLET} {note}" for note in info.notes)),
        discord.ui.TextDisplay(f"**Example**\n```rust\n{info.example}\n```"),
    )


def edition_items(info: EditionInfo, doc_url: str) -> list[discord.ui.Item]:
    highlights = "\n".join(f"\N{BULLET} {line}" for line in info.highlights)
    return collect(
        header(
            f"[{info.title}]({doc_url})",
            f"Rust Edition{DOT}stable since Rust {info.since}",
            info.summary,
        ),
        discord.ui.Separator(),
        discord.ui.TextDisplay(f"**Highlights**\n{highlights}"),
        facts(
            ("Released", dated(info.released)),
            ("Opt in", f'`edition = "{info.key}"` in `Cargo.toml`'),
            ("Migrate", f"`cargo fix --edition`{DOT}then bump `edition`"),
        ),
    )


class Rust(commands.Cog):
    """Rust docs, books, RFCs, crates, Clippy lints, compiler errors, releases, editions and security advisories."""

    help_emoji = "\N{CRAB}"

    def __init__(self, bot: Bot) -> None:
        self.bot = bot
        self.__load_lock = asyncio.Lock()

        self._rust_doc_cache: dict[str, tuple[float, DocSource]] = {}
        self._rust_toc_cache: dict[str, tuple[float, list[TocEntry]]] = {}
        self._rust_lint_cache: tuple[float, dict[str, ClippyLint]] | None = None
        self._rust_releases_cache: tuple[float, list[ReleaseInfo]] | None = None
        self._rust_cve_cache: dict[str, tuple[float, list[AdvisoryRecord]]] = {}

    async def __fetch_text_final(
        self,
        url: str,
        *,
        missing: str = "Rust documentation could not find that.",
        headers: dict[str, str] | None = None,
    ) -> tuple[str, str]:
        """Return ``(body, final_url)`` so redirects (docs.rs ``latest``) can be resolved."""
        try:
            async with self.bot.http_session.get(url, headers=headers, timeout=REQUEST_TIMEOUT) as response:
                if response.status == HTTP_NOT_FOUND_STATUS:
                    raise RustError(missing)
                if response.status >= HTTP_BAD_REQUEST_STATUS:
                    msg = f"Upstream server returned HTTP {response.status}."
                    raise RustError(msg)
                return await response.text(errors="replace"), str(response.url)
        except (TimeoutError, aiohttp.ClientError) as error:
            msg = "Could not reach the Rust documentation servers right now. Try again in a moment."
            raise RustError(msg) from error

    async def __optional_text(self, url: str, *, headers: dict[str, str] | None = None) -> str | None:
        try:
            return (await self.__fetch_text_final(url, headers=headers))[0]
        except RustError:
            return None

    async def __json_data(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        body: dict[str, Any] | None = None,
        timeout: aiohttp.ClientTimeout = REQUEST_TIMEOUT,
        missing: str = "Requested Rust resource was not found.",
    ) -> Any:
        merged = {"Accept": "application/json", **(headers or {})}
        session = self.bot.http_session
        try:
            request = (
                session.get(url, params=params, headers=merged, timeout=timeout)
                if body is None
                else session.post(
                    url,
                    params=params,
                    headers=merged,
                    json=body,
                    timeout=timeout,
                )
            )
            async with request as response:
                if response.status == HTTP_NOT_FOUND_STATUS:
                    raise RustError(missing)
                if response.status in HTTP_RATE_LIMIT_STATUSES:
                    msg = "The upstream service is rate-limiting requests right now. Try again in a minute."
                    raise RustError(msg)
                if response.status >= HTTP_BAD_REQUEST_STATUS:
                    msg = f"Upstream server returned HTTP {response.status}."
                    raise RustError(msg)
                return await response.json(content_type=None, loads=discord.utils._from_json)  # noqa: SLF001
        except (TimeoutError, aiohttp.ClientError, ValueError) as error:
            msg = "Could not fetch data from Rust servers right now. Try again in a moment."
            raise RustError(msg) from error

    async def __json_safe(self, url: str, **kwargs: Any) -> Any | None:
        try:
            return await self.__json_data(url, **kwargs)
        except RustError:
            return None

    async def __url_exists(self, url: str) -> bool:
        try:
            async with self.bot.http_session.head(url, timeout=REQUEST_TIMEOUT, allow_redirects=True) as response:
                return response.status < HTTP_BAD_REQUEST_STATUS
        except (TimeoutError, aiohttp.ClientError):
            return False

    async def __get_doc_source(self, key: str) -> DocSource:
        """Item index of ``std`` / ``core`` / ``alloc`` or of a docs.rs crate (``docsrs:<crate>``)."""
        cached = self._rust_doc_cache.get(key)
        if cached and time.monotonic() - cached[0] < DOC_CACHE_TTL:
            return cached[1]
        async with self.__load_lock:
            cached = self._rust_doc_cache.get(key)
            if cached and time.monotonic() - cached[0] < DOC_CACHE_TTL:
                return cached[1]

            if key.startswith("docsrs:"):
                crate = key.partition(":")[2]
                name = crate.replace("-", "_")
                url = f"{DOCS_RS_URL}/{quote(crate, safe='')}/latest/{quote(name, safe='')}/all.html"
                missing = f"docs.rs has no rendered documentation for {code(crate, 40)}."
            else:
                name = key
                url = f"{RUST_DOCS_URL}/{quote(key, safe='')}/all.html"
                missing = f"Could not load the {code(key, 20)} documentation index."
            html, final = await self.__fetch_text_final(url, missing=missing)
            source = await asyncio.to_thread(build_doc_source, name, final, html)
            if not source.items:
                msg = f"Could not read the item index of {code(name, 40)}."
                raise RustError(msg)

            if len(self._rust_doc_cache) >= MAX_DOC_SOURCES:
                self._rust_doc_cache.pop(
                    min(
                        self._rust_doc_cache,
                        key=lambda k: self._rust_doc_cache[k][0],
                    )
                )
            self._rust_doc_cache[key] = (time.monotonic(), source)
            return source

    async def __get_toc(self, slug: str) -> list[TocEntry]:
        cached = self._rust_toc_cache.get(slug)
        if cached and time.monotonic() - cached[0] < DOC_CACHE_TTL:
            return cached[1]
        book = BOOKS[slug]
        pairs: list[tuple[str, str]] = []
        for candidate in ("toc.html", "index.html"):
            html = await self.__optional_text(urljoin(book.url, candidate))
            if html:
                pairs = await asyncio.to_thread(parse_toc, html, book.url)
                if pairs:
                    break
        if not pairs:
            msg = f"Could not read the table of contents of {book.title}."
            raise RustError(msg)
        entries = [TocEntry(slug, title, url) for title, url in pairs]
        self._rust_toc_cache[slug] = (time.monotonic(), entries)
        return entries

    async def __get_lints(self) -> dict[str, ClippyLint]:
        if self._rust_lint_cache and time.monotonic() - self._rust_lint_cache[0] < DOC_CACHE_TTL:
            return self._rust_lint_cache[1]
        async with self.__load_lock:
            if self._rust_lint_cache and time.monotonic() - self._rust_lint_cache[0] < DOC_CACHE_TTL:
                return self._rust_lint_cache[1]
            data = await self.__json_data(CLIPPY_LINTS_URL, missing="Could not load the Clippy lint list.")
            lints = await asyncio.to_thread(parse_clippy, data)
            if not lints:
                msg = "Could not parse the Clippy lint list."
                raise RustError(msg)
            self._rust_lint_cache = (time.monotonic(), lints)
            return lints

    async def __fetch_rust_releases(self) -> list[ReleaseInfo]:
        """Newest-first GitHub releases of rust-lang/rust; an empty list when GitHub is unreachable."""
        if self._rust_releases_cache:
            ttl = CACHE_TTL if self._rust_releases_cache[1] else NEGATIVE_CACHE_TTL
            if time.monotonic() - self._rust_releases_cache[0] < ttl:
                return self._rust_releases_cache[1]
        try:
            data = await self.__json_data(
                f"{GITHUB_API_URL}/releases",
                params={"per_page": 30},
                headers=GITHUB_HEADERS,
            )
            releases = parse_releases(data)
        except RustError:
            releases = []
        self._rust_releases_cache = (time.monotonic(), releases)
        return releases

    async def __fetch_rust_latest_stable(self) -> str:
        releases = await self.__fetch_rust_releases()
        return releases[0].version if releases else computed_latest(today_date())[0]

    async def __schedule_base(self) -> tuple[str, date]:
        """The newest ``1.N.0`` release and its date: GitHub when available, else the computed train."""
        releases = await self.__fetch_rust_releases()
        zero = next((r for r in releases if r.version.endswith(".0")), None)
        if zero is not None:
            return zero.version, date.fromisoformat(zero.date)
        return computed_latest(today_date())

    async def __train(
        self,
    ) -> tuple[list[tuple[str, date]], list[tuple[str, date]]]:
        version, day = await self.__schedule_base()
        return build_train(version, day, today_date())

    async def __dispatch_rust_view(self, ctx: commands.Context[Bot], producer: Awaitable[RustView]) -> discord.Message:
        """Await the view, then send it. Any :class:`RustError` becomes an error notice instead."""
        none = discord.AllowedMentions.none()
        async with ctx.typing():
            try:
                view = await producer
            except RustError as error:
                return await ctx.reply(
                    view=NoticeLayout.error(str(error), title="Rust"),
                    allowed_mentions=none,
                )

        message = await ctx.reply(view=view, allowed_mentions=none)
        view.message = message
        return message

    @staticmethod
    def __build_rust_page_view(ctx: commands.Context[Bot], page: Page) -> RustView:
        return RustView(ctx.author, [page])

    async def __rust_find_curated(self, items: Sequence[Any], query: str, noun: str) -> Any:
        names = curated_names(items)
        cleaned = normalise_key(query)
        item = names.get(cleaned)
        if item is None:
            fuzzy_match = await asyncio.to_thread(extractOne, cleaned, list(names))
            if fuzzy_match is None or fuzzy_match[1] < FUZZY_CUTOFF:
                msg = f"No {noun} matched {code(query, 40)}. Available: {pack([i.key for i in items], 500)}"
                raise RustError(msg)
            item = names[fuzzy_match[0]]
        return item

    @commands.group(
        name="rust",
        aliases=["rs", "rustlang", "rustdocs", "rust-tutorial", "rstut"],
        invoke_without_command=True,
        extras={
            "examples": [
                "rust Vec::push",
                "rust ownership",
                "rust crate serde",
                "rust error E0382",
                "rust lint needless_collect",
                "rust rfc 2094",
                "rust syntax ?",
            ]
        },
    )
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def rust(
        self,
        ctx: commands.Context[Bot],
        *,
        query: str | None = commands.parameter(
            default=None,
            description="An item path (`Vec::push`), a topic (`lifetimes`) or a tutorial name.",
        ),
    ) -> discord.Message | None:
        """Look up anything Rust: std items, book chapters, tutorials, or use a reference subcommand."""
        if not query:
            return await ctx.send_help(ctx.command)
        return await self.__dispatch_rust_view(ctx, self.__default_view(ctx, query))

    async def __default_view(self, ctx: commands.Context[Bot], query: str) -> RustView:
        """Tutorial tag, then an exact std item, then a book chapter, then the closest std item."""

        cleaned = query.strip()
        single_word = " " not in cleaned
        if single_word:
            with contextlib.suppress(RustError):
                return await self.__doc_view(ctx, cleaned, fuzzy=False)
        try:
            return await self.__book_view(ctx, cleaned)
        except RustError:
            if not single_word:
                raise
            return await self.__doc_view(ctx, cleaned)

    @rust.command(
        name="concept",
        aliases=["kb"],
        extras={"examples": ["rust concept ownership", "rust concept lifetimes"]},
    )
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def rust_concept(self, ctx: commands.Context[Bot], *, topic: str) -> discord.Message:
        """Explain a core Rust concept from the curated knowledge base."""
        return await self.__dispatch_rust_view(ctx, self.__concept_view(ctx, topic))

    async def __concept_view(self, ctx: commands.Context[Bot], topic: str) -> RustView:
        concept: RustConcept = await self.__rust_find_curated(KNOWLEDGE, topic, "concept")
        return self.__build_rust_page_view(
            ctx,
            Page(
                partial(concept_items, concept),
                url=concept.doc_url,
                label="Rust Book",
                colour=RUST_COLOUR,
            ),
        )

    @rust.command(
        name="explain",
        extras={"examples": ["rust explain ownership", "rust explain E0382"]},
    )
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def rust_explain(self, ctx: commands.Context[Bot], *, topic: str) -> discord.Message:
        """Explain a Rust concept or compiler error code."""
        query = topic.strip().strip("`")
        view = self.__error_view(ctx, query) if ERROR_CODE_PATTERN.fullmatch(query) else self.__concept_view(ctx, query)
        return await self.__dispatch_rust_view(ctx, view)

    @rust.command(
        name="search",
        aliases=["docs", "find"],
        extras={
            "examples": [
                "rust search borrowing",
                "rust search iterator adapters",
            ]
        },
    )
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def rust_search(self, ctx: commands.Context[Bot], *, query: str) -> discord.Message:
        """Search Rust book chapters by topic."""
        return await self.__dispatch_rust_view(ctx, self.__book_view(ctx, query))

    @commands.command(
        name="rustdoc",
        aliases=["rsdoc", "stdlib-rs"],
        extras={
            "examples": [
                "rustdoc Vec::push",
                "rustdoc collections::HashMap",
                "rustdoc Iterator::map",
                "rustdoc vec!",
            ]
        },
    )
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def rustdoc_command(
        self,
        ctx: commands.Context[Bot],
        *,
        item: str = commands.parameter(description="A std item or member, e.g. `Vec`, `Vec::push`, `fs::read_to_string`, `vec!`."),
    ) -> discord.Message:
        """Look up a Rust standard-library item (struct, trait, function, macro, method...)."""
        return await self.__dispatch_rust_view(ctx, self.__doc_view(ctx, item))

    @rust.command(
        name="doc",
        aliases=["std", "api", "item"],
        extras={
            "examples": [
                "rust doc Option::map",
                "rust doc core::mem::swap",
                "rust doc str::split",
                "rust doc i32",
            ]
        },
    )
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def rust_doc(
        self,
        ctx: commands.Context[Bot],
        *,
        item: str = commands.parameter(description="A std item or member, e.g. `Vec`, `Vec::push`, `fs::read_to_string`, `vec!`."),
    ) -> discord.Message:
        """Look up a Rust standard-library item (struct, trait, function, macro, method...)."""
        return await self.__dispatch_rust_view(ctx, self.__doc_view(ctx, item))

    async def __doc_view(self, ctx: commands.Context[Bot], query: str, *, fuzzy: bool = True) -> RustView:
        if not query.strip():
            msg = "Provide an item path like `Vec::push` or `collections::HashMap`."
            raise RustError(msg)
        crate, segments, hint = split_doc_query(query)
        source = await self.__get_doc_source(crate or "std")
        return await self.__doc_page(ctx, source, segments, hint, query, fuzzy=fuzzy)

    @rust.command(
        name="member",
        aliases=["members", "method"],
        extras={"examples": ["rust member Option", "rust member Vec push"]},
    )
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def rust_member(self, ctx: commands.Context[Bot], *, query: str) -> discord.Message:
        """Look up a standard-library item or member."""
        return await self.__dispatch_rust_view(ctx, self.__doc_view(ctx, query))

    async def __doc_page(
        self,
        ctx: commands.Context[Bot],
        source: DocSource,
        segments: list[str],
        hint: str | None,
        label: str,
        *,
        fuzzy: bool = True,
    ) -> RustView:
        lookup = await self.__resolve_item(source, segments, hint, label, fuzzy=fuzzy)
        html = await self.__optional_text(lookup.item.url)
        info = await asyncio.to_thread(extract_rustdoc_item, html, lookup.member) if html else None
        url = lookup.item.url + (f"#{info.anchor}" if info and info.anchor else "")

        links: list[tuple[str, str]] = []
        if info and info.source_href:
            source_url = urljoin(lookup.item.url, info.source_href)
            if valid_url(source_url):
                links.append(("Source", source_url))
        links.append(
            (
                f"{source.name} Index",
                f"{RUST_DOCS_URL}/{source.name}/index.html",
            )
            if source.name in LIBRARY_CRATES
            else ("Crate Docs", source.root.url)
        )
        return self.__build_rust_page_view(
            ctx,
            Page(
                partial(doc_items, source, lookup, info, url),
                url=url,
                label="Open Docs",
                links=links,
            ),
        )

    async def __resolve_item(
        self,
        source: DocSource,
        segments: list[str],
        hint: str | None,
        label: str,
        *,
        fuzzy: bool = True,
    ) -> DocLookup:
        if not segments:
            return DocLookup(source.root, None, [], exact=True)
        lookup = await asyncio.to_thread(lookup_doc_item, source, segments, hint, fuzzy=fuzzy)
        if lookup is None:
            msg = f"No item in {code(source.name, 30)} matched {code(label, 40)}. Try a fuller path such as `collections::HashMap`."
            raise RustError(msg)
        return lookup

    @commands.command(
        name="docsrs",
        aliases=["docs-rs", "drs"],
        extras={
            "examples": [
                "docsrs serde Serialize",
                "docsrs tokio::sync::Mutex",
                "docsrs clap",
            ]
        },
    )
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def docsrs_command(
        self,
        ctx: commands.Context[Bot],
        crate: str = commands.parameter(description="The crate name (e.g. `serde`, `tokio`)."),
        *,
        path: str | None = commands.parameter(
            default=None,
            description="An item inside the crate (e.g. `Serialize`, `sync::Mutex`).",
        ),
    ) -> discord.Message:
        """Look up an item from any crate on docs.rs."""
        return await self.__dispatch_rust_view(ctx, self.__docsrs_view(ctx, crate, path))

    @rust.command(
        name="docsrs",
        aliases=["docs-rs", "drs", "crate-doc"],
        extras={"examples": ["rust docsrs serde Serialize"]},
    )
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def rust_docsrs(
        self,
        ctx: commands.Context[Bot],
        crate: str = commands.parameter(description="The crate name (e.g. `serde`, `tokio`)."),
        *,
        path: str | None = commands.parameter(
            default=None,
            description="An item inside the crate (e.g. `Serialize`, `sync::Mutex`).",
        ),
    ) -> discord.Message:
        """Look up an item from any crate on docs.rs."""
        return await self.__dispatch_rust_view(ctx, self.__docsrs_view(ctx, crate, path))

    async def __docsrs_view(self, ctx: commands.Context[Bot], crate: str, path: str | None) -> RustView:
        name = crate.strip().strip("`")
        if not CRATE_NAME_PATTERN.match(name):
            msg = "That doesn't look like a valid crate name."
            raise RustError(msg)
        source = await self.__get_doc_source(f"docsrs:{name.casefold()}")
        _, segments, hint = split_doc_query(path or "")
        if segments and segments[0].replace("-", "_").casefold() == source.name.casefold():
            segments = segments[1:]
        return await self.__doc_page(ctx, source, segments, hint, path or name)

    @rust.command(
        name="since",
        aliases=["added", "history", "stability"],
        extras={
            "examples": [
                "rust since Option::is_some_and",
                "rust since let_chains",
            ]
        },
    )
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def rust_since(
        self,
        ctx: commands.Context[Bot],
        *,
        item: str = commands.parameter(description="A std item or member (e.g. `Vec::extract_if`, `Option::is_some_and`)."),
    ) -> discord.Message:
        """Show which Rust version stabilised a std item, and whether it is deprecated or unstable."""
        return await self.__dispatch_rust_view(ctx, self.__since_view(ctx, item))

    async def __since_view(self, ctx: commands.Context[Bot], query: str) -> RustView:
        crate, segments, hint = split_doc_query(query)
        if not segments:
            msg = "Give an item path like `Option::is_some_and` or `collections::HashMap`."
            raise RustError(msg)
        source = await self.__get_doc_source(crate or "std")
        lookup = await self.__resolve_item(source, segments, hint, query)
        html = await self.__optional_text(lookup.item.url)
        info = await asyncio.to_thread(extract_rustdoc_item, html, lookup.member) if html else None
        url = lookup.item.url + (f"#{info.anchor}" if info and info.anchor else "")
        return self.__build_rust_page_view(
            ctx,
            Page(
                partial(since_items, source, lookup, info, url),
                url=url,
                label="Open Docs",
                colour=ACTIVE_COLOUR,
                links=[("Releases", "https://releases.rs/")],
            ),
        )

    @rust.command(
        name="source",
        aliases=["src", "code"],
        extras={
            "examples": [
                "rust source Vec::push",
                "rust source mem::swap",
                "rust source Option",
            ]
        },
    )
    @commands.cooldown(1, 10, commands.BucketType.user)
    async def rust_source(
        self,
        ctx: commands.Context[Bot],
        *,
        item: str = commands.parameter(description="A std item or member (e.g. `Vec::push`, `mem::swap`)."),
    ) -> discord.Message:
        """Link and preview the source code of a standard-library item."""
        return await self.__dispatch_rust_view(ctx, self.__source_view(ctx, item))

    async def __source_view(self, ctx: commands.Context[Bot], query: str) -> RustView:
        crate, segments, hint = split_doc_query(query)
        if not segments:
            msg = "Give an item path like `Vec::push` or `mem::swap`."
            raise RustError(msg)
        source = await self.__get_doc_source(crate or "std")
        lookup = await self.__resolve_item(source, segments, hint, query)
        html = await self.__optional_text(lookup.item.url)
        info = await asyncio.to_thread(extract_rustdoc_item, html, lookup.member) if html else None
        if info is None or not info.source_href:
            msg = f"rustdoc shows no source link for {code(query, 40)}."
            raise RustError(msg)

        src_url = urljoin(lookup.item.url, info.source_href)
        source_url_match = SRC_URL_PATTERN.search(src_url)
        name = f"{lookup.item.path}::{lookup.member}" if lookup.member and info.anchor else lookup.item.path
        kind = lookup.item.kind
        doc = first_sentence(info.description, 260) if info.description else ""
        if source_url_match is None or source_url_match["crate"] not in LIBRARY_CRATES or urlsplit(src_url).netloc != "doc.rust-lang.org":
            return self.__build_rust_page_view(
                ctx,
                Page(
                    partial(
                        source_items,
                        SourceInfo(
                            name,
                            kind,
                            info.signature,
                            doc,
                            src_url,
                            1,
                            1,
                            None,
                            "docs",
                            src_url,
                        ),
                    ),
                    url=src_url,
                    label="View Source",
                ),
            )

        start = int(source_url_match["start"] or 1)
        end = int(source_url_match["end"] or start + 13)
        end = min(end, start + 19)
        relative = f"library/{source_url_match['crate']}/src/{source_url_match['path']}"
        ref = await self.__stable_ref()
        raw = await self.__optional_text(f"{RUST_RAW_URL}/{ref}/{relative}")
        if raw is None and ref != "master":
            ref = "master"
            raw = await self.__optional_text(f"{RUST_RAW_URL}/master/{relative}")
        preview = None
        if raw:
            preview = (
                truncate(
                    "\n".join(raw.splitlines()[start - 1 : end]).replace("```", "'''"),
                    850,
                )
                or None
            )
        github = f"{RUST_REPO_URL}/blob/{ref}/{relative}#L{start}-L{end}"
        return self.__build_rust_page_view(
            ctx,
            Page(
                partial(
                    source_items,
                    SourceInfo(
                        name,
                        kind,
                        info.signature,
                        doc,
                        relative,
                        start,
                        end,
                        preview,
                        ref,
                        github,
                    ),
                ),
                url=github,
                label="View on GitHub",
                links=[("Rendered Source", src_url)],
            ),
        )

    async def __stable_ref(self) -> str:
        releases = await self.__fetch_rust_releases()
        return releases[0].version if releases else "master"

    @rust.command(
        name="book",
        aliases=["guide", "read", "learn", "chapter"],
        extras={
            "examples": [
                "rust book ownership",
                "rust book cargo workspaces",
                "rust book nomicon variance",
                "rust book rbe closures",
            ]
        },
    )
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def rust_book(
        self,
        ctx: commands.Context[Bot],
        *,
        query: str = commands.parameter(
            description="A topic. Prefix with a book name (`cargo`, `nomicon`, `reference`, `rbe`...) to scope the search."
        ),
    ) -> discord.Message:
        """Search the Rust books (The Book, Rust by Example, Reference, Cargo, Nomicon...) by chapter title."""
        return await self.__dispatch_rust_view(ctx, self.__book_view(ctx, query))

    async def __book_view(self, ctx: commands.Context[Bot], query: str) -> RustView:
        scope, remainder = split_book_scope(query)
        if not remainder:
            msg = "Provide a topic to search for, e.g. `ownership` or `cargo workspaces`."
            raise RustError(msg)
        if scope in LIBRARY_CRATES:
            source = await self.__get_doc_source(scope)
            crate, segments, hint = split_doc_query(remainder)
            if crate:
                msg = f"Don't repeat the library name after it has already been selected: {code(scope, 20)}."
                raise RustError(msg)
            return await self.__doc_page(ctx, source, segments, hint, remainder)
        slugs = [scope] if scope else [slug for slug, book in BOOKS.items() if book.searchable]
        results = await asyncio.gather(*(self.__get_toc(slug) for slug in slugs), return_exceptions=True)
        entries = [entry for result in results if isinstance(result, list) for entry in result]
        if not entries:
            msg = "Could not load the Rust book indexes right now. Try again in a moment."
            raise RustError(msg)

        matches = await asyncio.to_thread(rank_toc, entries, remainder)
        if not matches:
            msg = f"No book chapter matched {code(remainder, 40)}. Try `rust list` to see the books."
            raise RustError(msg)

        primary = matches[0]
        html = await self.__optional_text(primary.url)
        page = await asyncio.to_thread(extract_book_page, html) if html else None
        book = BOOKS[primary.book]
        return self.__build_rust_page_view(
            ctx,
            Page(
                partial(book_items, primary, page, matches[1:6]),
                url=primary.url,
                label="Open Chapter",
                links=[(book.title[:60], book.url)],
            ),
        )

    @commands.command(
        name="rfc",
        aliases=["rfcs"],
        extras={
            "examples": [
                "rfc 2094",
                "rfc non-lexical lifetimes",
                "rfc async await",
            ]
        },
    )
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def rfc_command(
        self,
        ctx: commands.Context[Bot],
        *,
        rfc: str = commands.parameter(description="The RFC number (e.g. `2094`) or title keywords."),
    ) -> discord.Message:
        """Look up a Rust RFC by number or title."""
        return await self.__dispatch_rust_view(ctx, self.__rfc_view(ctx, rfc))

    @rust.command(
        name="rfc",
        aliases=["rfcs", "proposal"],
        extras={"examples": ["rust rfc 1214", "rust rfc let else"]},
    )
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def rust_rfc(
        self,
        ctx: commands.Context[Bot],
        *,
        rfc: str = commands.parameter(description="The RFC number (e.g. `2094`) or title keywords."),
    ) -> discord.Message:
        """Look up a Rust RFC by number or title."""
        return await self.__dispatch_rust_view(ctx, self.__rfc_view(ctx, rfc))

    async def __rfc_view(self, ctx: commands.Context[Bot], query: str) -> RustView:
        entries = await self.__get_toc("rfcs")
        cleaned = query.strip().strip("`")

        def slug(entry: TocEntry) -> str:
            return Path(urlsplit(entry.url).path).stem

        rfc_number_match = RFC_NUMBER_PATTERN.match(cleaned)
        if rfc_number_match:
            prefix = f"{int(rfc_number_match[1]):04d}-"
            entry = next((e for e in entries if slug(e).startswith(prefix)), None)
            if entry is None:
                msg = f"RFC {int(rfc_number_match[1])} does not exist."
                raise RustError(msg)
        else:
            titles = [slug(e).partition("-")[2].replace("-", " ") for e in entries]
            found = await asyncio.to_thread(
                extract,
                cleaned,
                titles,
                processor=fuzz_utils.default_process,
                limit=1,
                score_cutoff=55,
            )
            if not found:
                msg = f"Could not find an RFC matching {code(cleaned, 40)}. Give a number like `rfc 2094` or keywords like `rfc let else`."
                raise RustError(msg)
            entry = entries[found[0][2]]

        stem = slug(entry)
        number = int(stem.partition("-")[0] or 0)
        name = stem.partition("-")[2].replace("-", " ").title()
        html = await self.__optional_text(entry.url)
        doc = await asyncio.to_thread(extract_rfc, html, entry.url) if html else None
        links = [(label, url) for label, url in (doc.links if doc else ())][:3]
        links.append(("RFC Index", f"{RFCS_URL}/"))
        return self.__build_rust_page_view(
            ctx,
            Page(
                partial(rfc_items, number, name, entry.url, doc),
                url=entry.url,
                label=f"Open RFC {number}",
                colour=RUST_SAND,
                links=links,
            ),
        )

    @rust.command(
        name="error",
        aliases=["err", "errors", "e"],
        extras={
            "examples": [
                "rust error E0382",
                "rust error 499",
                "rust explain E0308",
            ]
        },
    )
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def rust_error(
        self,
        ctx: commands.Context[Bot],
        code_id: str = commands.parameter(description="The compiler error code (e.g. `E0382` or just `382`)."),
    ) -> discord.Message:
        """Explain a rustc error code with the erroneous example and the fix."""
        return await self.__dispatch_rust_view(ctx, self.__error_view(ctx, code_id))

    async def __error_view(self, ctx: commands.Context[Bot], query: str) -> RustView:
        error_code_match = ERROR_CODE_PATTERN.match(query.strip().strip("`"))
        if not error_code_match:
            msg = "Give an error code like `E0382` or `382`."
            raise RustError(msg)
        code_id = f"E{int(error_code_match[1]):04d}"
        url = f"{RUST_DOCS_URL}/error_codes/{code_id}.html"
        html, _ = await self.__fetch_text_final(url, missing=f"{code(code_id, 10)} is not a known Rust error code.")
        info = await asyncio.to_thread(extract_error_code, html)
        return self.__build_rust_page_view(
            ctx,
            Page(
                partial(error_code_items, code_id, url, info),
                url=url,
                label="Error Index",
                colour=EOL_COLOUR,
                links=[
                    (
                        "All Error Codes",
                        f"{RUST_DOCS_URL}/error_codes/error-index.html",
                    )
                ],
            ),
        )

    @rust.command(
        name="lint",
        aliases=["lints", "clippy"],
        extras={
            "examples": [
                "rust lint needless_collect",
                "rust clippy unwrap_used",
                "rust lint clippy::pedantic",
            ]
        },
    )
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def rust_lint(
        self,
        ctx: commands.Context[Bot],
        *,
        name: str = commands.parameter(description="The Clippy lint name (e.g. `needless_collect`, `clippy::unwrap_used`)."),
    ) -> discord.Message:
        """Explain a Clippy lint with its rationale and example."""
        return await self.__dispatch_rust_view(ctx, self.__lint_view(ctx, name))

    async def __lint_view(self, ctx: commands.Context[Bot], query: str) -> RustView:
        lints = await self.__get_lints()
        cleaned = query.strip().strip("`").casefold().removeprefix("clippy::").replace("-", "_").replace(" ", "_")
        lint = lints.get(cleaned)
        if lint is None:
            closest_match = await asyncio.to_thread(
                extractOne,
                cleaned,
                list(lints),
                processor=fuzz_utils.default_process,
            )
            if closest_match is None or closest_match[1] < DOC_FUZZY_CUTOFF - 2:
                msg = f"No Clippy lint matched {code(cleaned, 40)}."
                raise RustError(msg)
            lint = lints[closest_match[0]]
        return self.__build_rust_page_view(
            ctx,
            Page(
                partial(lint_items, lint),
                url=f"{CLIPPY_INDEX_URL}#{lint.id}",
                label="Clippy Lint List",
                colour=LINT_COLOURS.get(lint.group, RUST_COLOUR),
                links=[("Clippy Book", f"{RUST_DOCS_URL}/clippy/")],
            ),
        )

    @rust.command(
        name="keyword",
        aliases=["kw", "kwd", "keywords"],
        extras={
            "examples": [
                "rust keyword match",
                "rust keyword dyn",
                "rust keyword unsafe",
                "rust keyword Self",
            ]
        },
    )
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def rust_keyword(
        self,
        ctx: commands.Context[Bot],
        *,
        word: str = commands.parameter(description="The keyword (e.g. `async`, `impl`, `where`, `Self`)."),
    ) -> discord.Message:
        """Explain a Rust keyword."""
        return await self.__dispatch_rust_view(ctx, self.__keyword_view(ctx, word))

    async def __keyword_view(self, ctx: commands.Context[Bot], query: str) -> RustView:
        cleaned = query.strip().strip("`")
        known = all_keywords()
        name = cleaned if cleaned in known else {k.casefold(): k for k in known}.get(cleaned.casefold())
        if name is None:
            best_match = await asyncio.to_thread(extractOne, cleaned, sorted(known))
            if best_match is None or best_match[1] < DOC_FUZZY_CUTOFF - 2:
                msg = f"{code(cleaned, 30)} is not a Rust keyword. Keywords: {pack(sorted(known), 700)}"
                raise RustError(msg)
            name = best_match[0]

        kind, edition = keyword_kind(name)
        page = REGISTERED_KNOWN_KEYWORD_PAGES.get(name, name)
        html = await self.__optional_text(f"{RUST_DOCS_URL}/std/keyword.{page}.html") if re.fullmatch(r"\w+", name) else None
        info = await asyncio.to_thread(extract_rustdoc_item, html, None) if html else None
        reference = f"{RUST_DOCS_URL}/reference/keywords.html"
        doc_url = f"{RUST_DOCS_URL}/std/keyword.{page}.html" if html else reference
        return self.__build_rust_page_view(
            ctx,
            Page(
                partial(keyword_items, name, kind, edition, info, doc_url),
                url=doc_url,
                label="Open Docs",
                links=[("All Keywords", reference)],
            ),
        )

    @rust.command(
        name="syntax",
        aliases=["op", "operator", "operators", "ops", "symbol", "sym"],
        extras={
            "examples": [
                "rust syntax ?",
                "rust syntax ..=",
                "rust syntax 'a",
                "rust syntax turbofish",
                "rust syntax @",
            ]
        },
    )
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def rust_syntax(
        self,
        ctx: commands.Context[Bot],
        *,
        symbol: str = commands.parameter(description="The symbol (`?`, `&`, `..=`, `'a`, `=>`, `|x|`) or its name (`turbofish`, `lifetime`)."),
    ) -> discord.Message:
        """Explain a piece of Rust syntax: operators, sigils and punctuation."""
        return await self.__dispatch_rust_view(ctx, self.__syntax_view(ctx, symbol))

    async def __syntax_view(self, ctx: commands.Context[Bot], query: str) -> RustView:
        cleaned = query.strip().strip("`").casefold()
        names: dict[str, SyntaxInfo] = {}
        for entry in SYNTAX_DB:
            for name in (entry.symbol, entry.key, entry.title, *entry.aliases):
                names.setdefault(name.casefold(), entry)
        selected = names.get(cleaned)
        if selected is None:
            best_match = await asyncio.to_thread(extractOne, cleaned, list(names))
            if best_match is None or best_match[1] < FUZZY_CUTOFF:
                symbols = " ".join(f"`{e.symbol}`" for e in SYNTAX_DB)
                msg = f"Unknown syntax {code(query, 30)}. Supported: {symbols}"
                raise RustError(msg)
            selected = names[best_match[0]]
        doc_url = f"{RUST_DOCS_URL}/{selected.doc}"
        return self.__build_rust_page_view(
            ctx,
            Page(
                partial(syntax_items, selected, doc_url),
                url=doc_url,
                label="Language Reference",
                links=[("Rust Reference", f"{RUST_DOCS_URL}/reference/")],
            ),
        )

    # @commands.command(name="crate", aliases=["crates"], extras={"examples": ["crate serde", "crate tokio 1.40.0", "crate clap"]})
    # @commands.cooldown(1, 5, commands.BucketType.user)
    # async def crate_command(
    #     self,
    #     ctx: commands.Context[Bot],
    #     name: str = commands.parameter(description="The crate name (e.g. `serde`)."),
    #     version: str | None = commands.parameter(default=None, description="A specific version. Defaults to the newest stable."),
    # ) -> discord.Message:
    #     """Look up a crate on crates.io."""
    #     return await self.__dispatch_rust_view(ctx, self.__crate_view(ctx, name, version))

    @rust.command(
        name="crate",
        aliases=["crates", "pkg", "package", "crates.io"],
        extras={"examples": ["rust crate serde", "rust crate tokio 1.40.0"]},
    )
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def rust_crate(
        self,
        ctx: commands.Context[Bot],
        name: str = commands.parameter(description="The crate name (e.g. `serde`)."),
        version: str | None = commands.parameter(
            default=None,
            description="A specific version. Defaults to the newest stable.",
        ),
    ) -> discord.Message:
        """Look up a crate on crates.io."""
        return await self.__dispatch_rust_view(ctx, self.__crate_view(ctx, name, version))

    async def __crate_suggestions(self, name: str) -> str:
        data = await self.__json_safe(
            f"{CRATES_API_URL}",
            params={"q": name, "per_page": 5},
            headers=BASE_HEADERS,
        )
        found = data.get("crates") if isinstance(data, dict) else None
        return ", ".join(f"`{c.get('name')}`" for c in (found or [])[:5] if isinstance(c, dict) and c.get("name"))

    async def __crate_view(self, ctx: commands.Context[Bot], name: str, version: str | None) -> RustView:
        cleaned = name.strip().strip("`")
        if not CRATE_NAME_PATTERN.match(cleaned):
            msg = "That doesn't look like a valid crate name."
            raise RustError(msg)
        encoded = quote(cleaned, safe="")
        try:
            data = await self.__json_data(
                f"{CRATES_API_URL}/{encoded}",
                headers=BASE_HEADERS,
                missing=f"crates.io has no crate {code(cleaned, 40)}.",
            )
        except RustError as error:
            suggestions = await self.__crate_suggestions(cleaned)
            if suggestions:
                msg = f"{error} Did you mean {suggestions}?"
                raise RustError(msg) from error
            raise
        if not isinstance(data, dict) or not isinstance(data.get("crate"), dict):
            msg = "crates.io returned an unexpected response."
            raise RustError(msg)

        crate = data["crate"]
        wanted = (
            version.strip().lstrip("v")
            if version and version.strip()
            else str(crate.get("max_stable_version") or crate.get("max_version") or crate.get("newest_version") or "")
        )
        if not CRATE_VERSION_PATTERN.match(wanted):
            msg = "That doesn't look like a valid version string."
            raise RustError(msg)
        ver = next(
            (v for v in data.get("versions") or [] if isinstance(v, dict) and v.get("num") == wanted),
            None,
        )
        if ver is None:
            msg = f"{code(cleaned, 40)} has no version {code(wanted, 30)}."
            raise RustError(msg)

        deps_data = await self.__json_safe(
            f"{CRATES_API_URL}/{encoded}/{quote(wanted, safe='')}/dependencies",
            headers=BASE_HEADERS,
        )
        deps = deps_data.get("dependencies") if isinstance(deps_data, dict) else None

        page_url = f"{CRATES_URL}/{encoded}"
        links = [
            ("Docs.rs", f"{DOCS_RS_URL}/{encoded}/{quote(wanted, safe='')}"),
            ("Repository", str(crate.get("repository") or "")),
            ("Homepage", str(crate.get("homepage") or "")),
            ("lib.rs", f"{LIB_RS_URL}/{encoded}"),
        ]
        links = [(label, url) for label, url in links if url and valid_url(url)]
        deduped = list({url: (label, url) for label, url in links}.values())
        return self.__build_rust_page_view(
            ctx,
            Page(
                partial(crate_items, data, ver, deps),
                url=page_url,
                label="Open on crates.io",
                colour=RUST_SAND,
                links=deduped[:4],
            ),
        )

    @commands.command(
        name="rustversions",
        aliases=["rsver", "rustver"],
        extras={"examples": ["rustversions"]},
    )
    @commands.cooldown(1, 10, commands.BucketType.user)
    async def rustversions_command(self, ctx: commands.Context[Bot]) -> discord.Message:
        """Show the current stable, beta and nightly Rust versions and recent releases."""
        return await self.__dispatch_rust_view(ctx, self.__rust_versions_view(ctx))

    @rust.command(
        name="versions",
        aliases=["version", "releases", "status", "channels"],
        extras={"examples": ["rust versions"]},
    )
    @commands.cooldown(1, 10, commands.BucketType.user)
    async def rust_versions(self, ctx: commands.Context[Bot]) -> discord.Message:
        """Show the current stable, beta and nightly Rust versions and recent releases."""
        return await self.__dispatch_rust_view(ctx, self.__rust_versions_view(ctx))

    async def __rust_versions_view(self, ctx: commands.Context[Bot]) -> RustView:
        released, upcoming = await self.__train()
        releases = await self.__fetch_rust_releases()
        pages = [
            Page(
                partial(channel_items, released, upcoming, EDITIONS_DB[-1]),
                url="https://releases.rs/",
                label="releases.rs",
                colour=ACTIVE_COLOUR,
                links=[
                    ("Install Rust", f"{RUST_SITE_URL}/tools/install"),
                    ("GitHub Releases", f"{RUST_REPO_URL}/releases"),
                ],
            )
        ]
        rows = [(r.version, r.date) for r in releases[:12]] if releases else [(version, day.isoformat()) for version, day in reversed(released[-10:])]
        pages.append(
            Page(
                partial(recent_releases_items, rows, estimated=not releases),
                url=f"{RUST_REPO_URL}/releases",
                label="GitHub Releases",
                colour=RUST_COLOUR,
                links=[("releases.rs", "https://releases.rs/")],
            )
        )
        return RustView(ctx.author, pages)

    @rust.command(
        name="whatsnew",
        aliases=["new", "wn", "changelog", "notes", "release"],
        extras={
            "examples": [
                "rust whatsnew",
                "rust whatsnew 1.85",
                "rust whatsnew 1.80.0",
            ]
        },
    )
    @commands.cooldown(1, 10, commands.BucketType.user)
    async def rust_whatsnew(
        self,
        ctx: commands.Context[Bot],
        version: str | None = commands.parameter(
            default=None,
            description="The Rust version (e.g. `1.85`). Defaults to the newest release.",
        ),
    ) -> discord.Message:
        """Show the release notes of a Rust version."""
        return await self.__dispatch_rust_view(ctx, self.__generate_rust_release_view(ctx, version))

    async def __generate_rust_release_view(self, ctx: commands.Context[Bot], raw: str | None) -> RustView:
        if raw and raw.strip():
            version_match = RUST_VERSION_PATTERN.match(raw.strip())
            if not version_match:
                msg = "Give a version like `1.85` or `1.85.0`."
                raise RustError(msg)
            version = f"1.{version_match[1]}.{version_match[2] or 0}"
        else:
            version, _ = await self.__schedule_base()

        releases = await self.__fetch_rust_releases()
        release = next((r for r in releases if r.version == version), None)
        if release is None:
            data = await self.__json_data(
                f"{GITHUB_API_URL}/releases/tags/{quote(version, safe='')}",
                headers=GITHUB_HEADERS,
                missing=f"No release notes were found for Rust {version}.",
            )
            parsed = parse_releases([data])
            if not parsed:
                msg = f"No release notes were found for Rust {version}."
                raise RustError(msg)
            release = parsed[0]

        sections = await asyncio.to_thread(parse_release_notes, release.body)
        if not sections:
            msg = f"The release notes for Rust {version} could not be read here. Open them at {release.url}."
            raise RustError(msg)
        chunks = [sections[i : i + 3] for i in range(0, len(sections), 3)][:3]
        links = [
            ("RELEASES.md", f"{RUST_REPO_URL}/blob/master/RELEASES.md"),
            ("releases.rs", f"https://releases.rs/docs/{version}/"),
        ]
        pages = [
            Page(
                partial(whatsnew_items, version, release.date, chunk, release.url),
                url=release.url,
                label=f"Rust {version}",
                colour=ACTIVE_COLOUR if i == 0 else RUST_COLOUR,
                links=links,
            )
            for i, chunk in enumerate(chunks)
        ]
        return RustView(ctx.author, pages)

    @rust.command(
        name="download",
        aliases=["dl", "install", "get", "rustup"],
        extras={
            "examples": [
                "rust download",
                "rust download 1.85",
                "rust download 1.80.0",
            ]
        },
    )
    @commands.cooldown(1, 10, commands.BucketType.user)
    async def rust_download(
        self,
        ctx: commands.Context[Bot],
        version: str | None = commands.parameter(
            default=None,
            description="A version (`1.85` or `1.85.0`). Defaults to the latest stable.",
        ),
    ) -> discord.Message:
        """Link the official installers and source for a Rust release."""
        return await self.__dispatch_rust_view(ctx, self.__get_rust_installation_links(ctx, version))

    async def __get_rust_installation_links(self, ctx: commands.Context[Bot], raw: str | None) -> RustView:
        latest = await self.__fetch_rust_latest_stable()
        if raw and raw.strip():
            rust_version_match = RUST_VERSION_PATTERN.match(raw.strip())
            if not rust_version_match:
                msg = "Give a version like `1.85` or `1.85.0`."
                raise RustError(msg)
            version = f"1.{rust_version_match[1]}.{rust_version_match[2] or 0}"
        else:
            version = latest

        files = {
            "Windows (MSVC)": f"{STATIC_DIST_URL}/rust-{version}-x86_64-pc-windows-msvc.msi",
            "macOS (Apple Silicon)": f"{STATIC_DIST_URL}/rust-{version}-aarch64-apple-darwin.pkg",
            "Linux (x86_64)": f"{STATIC_DIST_URL}/rust-{version}-x86_64-unknown-linux-gnu.tar.xz",
            "Source": f"{STATIC_DIST_URL}/rustc-{version}-src.tar.xz",
        }
        results = await asyncio.gather(*(self.__url_exists(url) for url in files.values()))
        if not any(results):
            msg = f"No official downloads exist for Rust {version}."
            raise RustError(msg)
        links = [(label, url) for (label, url), ok in zip(files.items(), results, strict=True) if ok]
        notes_url = f"{RUST_REPO_URL}/releases/tag/{version}"
        return self.__build_rust_page_view(
            ctx,
            Page(
                partial(
                    download_items,
                    version,
                    latest,
                    [label for label, _ in links],
                    notes_url,
                ),
                url="https://rustup.rs/",
                label="Install with rustup",
                colour=ACTIVE_COLOUR if version == latest else SECURITY_COLOUR,
                links=links[:4],
            ),
        )

    @rust.command(
        name="countdown",
        aliases=["schedule", "next", "upcoming", "train"],
        extras={"examples": ["rust countdown"]},
    )
    @commands.cooldown(1, 10, commands.BucketType.user)
    async def rust_countdown(self, ctx: commands.Context[Bot]) -> discord.Message:
        """Count down to the next Rust stable release."""
        return await self.__dispatch_rust_view(ctx, self.__get_rust_release_page(ctx))

    async def __get_rust_release_page(self, ctx: commands.Context[Bot]) -> RustView:
        released, upcoming = await self.__train()
        return self.__build_rust_page_view(
            ctx,
            Page(
                partial(countdown_items, released, upcoming),
                url="https://releases.rs/",
                label="releases.rs",
                colour=RUST_SAND,
                links=[("Release Process", "https://forge.rust-lang.org/")],
            ),
        )

    @rust.command(
        name="cve",
        aliases=[
            "vuln",
            "vulnerability",
            "security",
            "vulns",
            "advisory",
            "advisories",
            "rustsec",
            "audit",
        ],
        extras={
            "examples": [
                "rust cve",
                "rust cve 1.85",
                "rust cve tokio",
                "rust cve smallvec 1.6.0",
                "rust cve RUSTSEC-2021-0003",
                "rust cve CVE-2024-24576",
            ]
        },
    )
    @commands.cooldown(1, 15, commands.BucketType.user)
    async def rust_cve(
        self,
        ctx: commands.Context[Bot],
        target: str | None = commands.parameter(
            default=None,
            description="A Rust version (`1.85`), a crate name, or a CVE / RUSTSEC / GHSA id. Defaults to the newest stable.",
        ),
        version: str | None = commands.parameter(
            default=None,
            description="A crate version, when `target` is a crate.",
        ),
    ) -> discord.Message:
        """List known advisories for a Rust release or crate, or look up a single advisory."""
        return await self.__dispatch_rust_view(ctx, self.__fetch_rust_advisories(ctx, target, version))

    async def __cached_records(self, key: str, loader: Callable[[], Awaitable[list[AdvisoryRecord]]]) -> list[AdvisoryRecord]:
        cached = self._rust_cve_cache.get(key)
        if cached and time.monotonic() - cached[0] < CACHE_TTL:
            return cached[1]
        records = await loader()
        if len(self._rust_cve_cache) >= MAX_CVE_CACHE:
            self._rust_cve_cache.pop(
                min(
                    self._rust_cve_cache,
                    key=lambda k: self._rust_cve_cache[k][0],
                )
            )
        self._rust_cve_cache[key] = (time.monotonic(), records)
        return records

    async def __fetch_nvd_advisory_records(self, params: dict[str, Any]) -> list[AdvisoryRecord]:
        data = await self.__json_data(
            NVD_URL,
            params=params,
            timeout=NVD_TIMEOUT,
            missing="NVD has no data for that query, possibly because it doesn't know that exact Rust version.",
        )
        if not isinstance(data, dict):
            msg = "NVD returned an unexpected response."
            raise RustError(msg)
        return await asyncio.to_thread(parse_nvd, data)

    async def __osv_records(self, body: dict[str, Any]) -> list[AdvisoryRecord]:
        data = await self.__json_data(OSV_QUERY_URL, body=body, timeout=NVD_TIMEOUT)
        vulns = data.get("vulns") if isinstance(data, dict) else None
        records = [r for r in (parse_osv(v) for v in vulns or []) if r is not None]
        records.sort(key=lambda r: r.published or "", reverse=True)
        return records[:MAX_CVES]

    async def __osv_by_id(self, vuln_id: str) -> list[AdvisoryRecord]:
        data = await self.__json_data(
            f"{OSV_VULN_URL}/{quote(vuln_id, safe='')}",
            missing=f"OSV has no advisory {code(vuln_id, 30)}.",
        )
        record = parse_osv(data)
        return [record] if record else []

    async def __fetch_rust_advisories(
        self,
        ctx: commands.Context[Bot],
        target: str | None,
        version: str | None,
    ) -> RustView:
        cleaned = (target or "").strip().strip("`")
        source = "NVD"
        if CVE_ID_PATTERN.match(cleaned):
            cve_id = cleaned.upper()
            records = await self.__cached_records(
                f"nvd:{cve_id}",
                lambda: self.__fetch_nvd_advisory_records({"cveId": cve_id}),
            )
            label = cve_id
        elif ADVISORY_ID_PATTERN.match(cleaned):
            vuln_id = cleaned.upper() if cleaned.upper().startswith("RUSTSEC") else f"GHSA-{cleaned[5:].lower()}"
            records = await self.__cached_records(f"osv:{vuln_id}", lambda: self.__osv_by_id(vuln_id))
            label, source = vuln_id, "OSV.dev"
        elif not cleaned or RUST_VERSION_PATTERN.match(cleaned):
            matched_version = RUST_VERSION_PATTERN.match(cleaned)
            rust_version = f"1.{matched_version[1]}.{matched_version[2] or 0}" if matched_version else await self.__fetch_rust_latest_stable()
            params = {
                "cpeName": f"cpe:2.3:a:rust-lang:rust:{rust_version}:*:*:*:*:*:*:*",
                "resultsPerPage": 200,
            }
            records = await self.__cached_records(
                f"nvd-rust:{rust_version}",
                lambda: self.__fetch_nvd_advisory_records(params),
            )
            label = f"Rust {rust_version}"
        elif CRATE_NAME_PATTERN.match(cleaned):
            body: dict[str, Any] = {"package": {"name": cleaned, "ecosystem": "crates.io"}}
            crate_version = version.strip().lstrip("v") if version and version.strip() else None
            if crate_version:
                if not CRATE_VERSION_PATTERN.match(crate_version):
                    msg = "That doesn't look like a valid version string."
                    raise RustError(msg)
                body["version"] = crate_version
            records = await self.__cached_records(
                f"osv-crate:{cleaned.casefold()}:{crate_version}",
                lambda: self.__osv_records(body),
            )
            label, source = (
                f"{cleaned}{f' {crate_version}' if crate_version else ''}",
                "OSV.dev / RustSec",
            )
        else:
            msg = "Give a Rust version (`1.85`), a crate name, or an advisory id like `RUSTSEC-2021-0003` or `CVE-2024-24576`."
            raise RustError(msg)

        chunks = [records[i : i + CVES_PER_PAGE] for i in range(0, len(records), CVES_PER_PAGE)] or [[]]
        severe = any(r.severity in {"CRITICAL", "HIGH"} for r in records)
        links = [
            ("RustSec", "https://rustsec.org/advisories/"),
            ("Rust Security Policy", f"{RUST_SITE_URL}/policies/security"),
        ]
        pages = [
            Page(
                partial(
                    cve_items,
                    label,
                    chunk,
                    number,
                    len(chunks),
                    len(records),
                    source,
                ),
                url="https://osv.dev/",
                label="OSV.dev",
                colour=EOL_COLOUR if severe else (SECURITY_COLOUR if records else ACTIVE_COLOUR),
                links=links,
            )
            for number, chunk in enumerate(chunks, start=1)
        ]
        return RustView(ctx.author, pages)

    @rust.command(
        name="edition",
        aliases=["editions", "ed"],
        extras={
            "examples": [
                "rust edition",
                "rust edition 2024",
                "rust edition 2021",
            ]
        },
    )
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def rust_edition(
        self,
        ctx: commands.Context[Bot],
        *,
        year: str | None = commands.parameter(
            default=None,
            description="The edition (`2015`, `2018`, `2021`, `2024`). Leave empty to list them.",
        ),
    ) -> discord.Message:
        """Explain what a Rust edition changed and how to migrate."""
        return await self.__dispatch_rust_view(ctx, self.__edition_view(ctx, year))

    async def __edition_view(self, ctx: commands.Context[Bot], year: str | None) -> RustView:
        if not year or not year.strip():
            entries = [(e.key, f"{e.title} (Rust {e.since})") for e in EDITIONS_DB]
            return self.__build_rust_page_view(
                ctx,
                Page(
                    partial(
                        topic_list_items,
                        "Rust Editions",
                        "rust edition",
                        entries,
                    ),
                    url=f"{RUST_DOCS_URL}/edition-guide/",
                    label="Edition Guide",
                ),
            )
        info: EditionInfo = await self.__rust_find_curated(EDITIONS_DB, year, "edition")
        doc_url = f"{RUST_DOCS_URL}/edition-guide/rust-{info.key}/index.html"
        return self.__build_rust_page_view(
            ctx,
            Page(
                partial(edition_items, info, doc_url),
                url=doc_url,
                label="Edition Guide",
                colour=ACTIVE_COLOUR,
                links=[
                    (
                        "All Editions",
                        f"{RUST_DOCS_URL}/edition-guide/editions/index.html",
                    )
                ],
            ),
        )

    @rust.command(
        name="gotcha",
        aliases=["pitfall", "trap", "gotchas", "pitfalls"],
        extras={
            "examples": [
                "rust gotcha",
                "rust gotcha string-indexing",
                "rust gotcha use after move",
            ]
        },
    )
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def rust_gotcha(
        self,
        ctx: commands.Context[Bot],
        *,
        topic: str | None = commands.parameter(
            default=None,
            description="The pitfall (e.g. `use-after-move`). Leave empty to list them all.",
        ),
    ) -> discord.Message:
        """Show a classic Rust pitfall with the fix."""
        return await self.__dispatch_rust_view(ctx, self.__rust_gotcha_view(ctx, topic))

    async def __rust_gotcha_view(self, ctx: commands.Context[Bot], topic: str | None) -> RustView:
        if not topic or not topic.strip():
            entries = [(g.key, g.title) for g in GOTCHAS_DB]
            return self.__build_rust_page_view(
                ctx,
                Page(
                    partial(topic_list_items, "Rust Gotchas", "rust gotcha", entries),
                    colour=SECURITY_COLOUR,
                ),
            )
        info: GotchaInfo = await self.__rust_find_curated(GOTCHAS_DB, topic, "gotcha")
        return self.__build_rust_page_view(
            ctx,
            Page(
                partial(gotcha_items, info),
                url=f"{RUST_DOCS_URL}/book/ch04-00-understanding-ownership.html",
                label="Ownership Chapter",
                colour=SECURITY_COLOUR,
            ),
        )

    @rust.command(
        name="idiom",
        aliases=["recipe", "snippet", "howto", "idioms", "recipes", "pattern"],
        extras={
            "examples": [
                "rust idiom",
                "rust idiom entry-api",
                "rust idiom let-else",
                "rust idiom read-file",
            ]
        },
    )
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def rust_idiom(
        self,
        ctx: commands.Context[Bot],
        *,
        topic: str | None = commands.parameter(
            default=None,
            description="The recipe (e.g. `read-file`, `builder`). Leave empty to list them all.",
        ),
    ) -> discord.Message:
        """Show an idiomatic Rust recipe."""
        return await self.__dispatch_rust_view(ctx, self.__rust_idiom_view(ctx, topic))

    async def __rust_idiom_view(self, ctx: commands.Context[Bot], topic: str | None) -> RustView:
        if not topic or not topic.strip():
            entries = [(i.key, i.title) for i in IDIOMS_DB]
            return self.__build_rust_page_view(
                ctx,
                Page(
                    partial(topic_list_items, "Rust Idioms", "rust idiom", entries),
                    colour=ACTIVE_COLOUR,
                ),
            )
        info: IdiomInfo = await self.__rust_find_curated(IDIOMS_DB, topic, "idiom")
        return self.__build_rust_page_view(
            ctx,
            Page(
                partial(idiom_items, info),
                url="https://rust-unofficial.github.io/patterns/",
                label="Rust Design Patterns",
                colour=ACTIVE_COLOUR,
                links=[
                    ("Rust by Example", f"{RUST_DOCS_URL}/rust-by-example/"),
                    (
                        "Cookbook",
                        "https://rust-lang-nursery.github.io/rust-cookbook/",
                    ),
                ],
            ),
        )

    @rust.command(
        name="complexity",
        aliases=[
            "bigo",
            "big-o",
            "collections",
            "timecomplexity",
            "alg",
            "algorithm",
        ],
        extras={
            "examples": [
                "rust complexity",
                "rust complexity vec",
                "rust complexity hashmap",
                "rust complexity sorting",
            ]
        },
    )
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def rust_complexity(
        self,
        ctx: commands.Context[Bot],
        *,
        topic: str | None = commands.parameter(
            default=None,
            description="The collection or algorithm (e.g. `vec`, `hashmap`, `btreemap`). Leave empty to list them.",
        ),
    ) -> discord.Message:
        """Explain the time complexity of Rust's std collections and sorting."""
        return await self.__dispatch_rust_view(ctx, self.__rust_complexity_view(ctx, topic))

    async def __rust_complexity_view(self, ctx: commands.Context[Bot], topic: str | None) -> RustView:
        if not topic or not topic.strip():
            entries = [(c.key, c.title) for c in COMPLEXITY_DB]
            return self.__build_rust_page_view(
                ctx,
                Page(
                    partial(
                        topic_list_items,
                        "Rust Complexity",
                        "rust complexity",
                        entries,
                    ),
                    colour=RUST_SAND,
                ),
            )
        info: ComplexityInfo = await self.__rust_find_curated(COMPLEXITY_DB, topic, "complexity topic")
        return self.__build_rust_page_view(
            ctx,
            Page(
                partial(complexity_items, info),
                url=f"{RUST_DOCS_URL}/std/collections/index.html#performance",
                label="std::collections Performance",
                colour=RUST_SAND,
                links=[
                    (
                        "Collections Docs",
                        f"{RUST_DOCS_URL}/std/collections/index.html",
                    )
                ],
            ),
        )
