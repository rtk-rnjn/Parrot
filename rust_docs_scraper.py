#!/usr/bin/env python3
"""Organized scraper and parser for https://doc.rust-lang.org/.

Supports both major documentation formats hosted on doc.rust-lang.org:
  1. mdBook guides (The Book, Reference, Cargo Book, Rustc Book, Nomicon, etc.)
     - Automatically loads modern mdBook `toc.html` sidebars to preserve chapter order.
  2. rustdoc API docs (std, core, alloc, proc_macro, test)

Outputs:
  - Per-page Markdown / JSON files (`--format markdown|json|both|none`)
  - Compact queryable SQLite database with FTS5 full-text search (`--sqlite path/to/rust_docs.db`)
  - Single organized JSON bundle grouped by book/section (`--bundle-json path/to/rust_docs.json`)
  - Streaming `corpus.jsonl` and `manifest.json`
  - Offline parsing of `rustup component add rust-docs` via `--local-dir`

Dependencies:
    pip install requests beautifulsoup4 lxml

Examples:
    # Build a compact SQLite DB + single JSON bundle for the core Rust books
    python rust_docs_scraper.py --sections book rust-by-example cargo reference nomicon \
        --format none --sqlite rust_books.db --bundle-json rust_books.json

    # Scrape The Rust Book into per-page Markdown + JSON
    python rust_docs_scraper.py --sections book --output ./rust_docs_out

    # Resume an interrupted crawl
    python rust_docs_scraper.py --sections book std --output ./rust_docs_out --resume

    # Parse local rustup docs offline (fastest, zero rate-limiting)
    python rust_docs_scraper.py --local-dir "$(rustc --print sysroot)/share/doc/rust/html" \
        --sections book std --sqlite rust_docs.db
"""

from __future__ import annotations

import argparse
import concurrent.futures
import dataclasses
import json
import logging
import os
import re
import sqlite3
import threading
import time
import urllib.parse
import urllib.robotparser
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import requests
from bs4 import BeautifulSoup, NavigableString, Tag
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

BASE_URL = "https://doc.rust-lang.org/"
BASE_NETLOC = "doc.rust-lang.org"

# Known top-level sections on https://doc.rust-lang.org/
SECTION_PRESETS: dict[str, dict[str, str]] = {
    "book": {"path": "book/", "kind": "mdbook", "label": "The Rust Programming Language"},
    "rust-by-example": {"path": "rust-by-example/", "kind": "mdbook", "label": "Rust by Example"},
    "std": {"path": "std/index.html", "kind": "rustdoc", "label": "Rust Standard Library (std)"},
    "rustc": {"path": "rustc/", "kind": "mdbook", "label": "The rustc Book"},
    "cargo": {"path": "cargo/", "kind": "mdbook", "label": "The Cargo Book"},
    "rustdoc": {"path": "rustdoc/", "kind": "mdbook", "label": "The rustdoc Book"},
    "clippy": {"path": "clippy/", "kind": "mdbook", "label": "The Clippy Book"},
    "error_codes": {"path": "error_codes/", "kind": "mdbook", "label": "Rust Error Codes"},
    "reference": {"path": "reference/", "kind": "mdbook", "label": "The Rust Reference"},
    "style-guide": {"path": "style-guide/", "kind": "mdbook", "label": "The Rust Style Guide"},
    "nomicon": {"path": "nomicon/", "kind": "mdbook", "label": "The Rustonomicon"},
    "embedded-book": {"path": "embedded-book/", "kind": "mdbook", "label": "The Embedded Rust Book"},
    "edition-guide": {"path": "edition-guide/", "kind": "mdbook", "label": "The Rust Edition Guide"},
    "unstable-book": {"path": "unstable-book/", "kind": "mdbook", "label": "The Unstable Book"},
    "core": {"path": "core/index.html", "kind": "rustdoc", "label": "Rust Core Library (core)"},
    "alloc": {"path": "alloc/index.html", "kind": "rustdoc", "label": "Rust Alloc Library (alloc)"},
    "proc_macro": {"path": "proc_macro/index.html", "kind": "rustdoc", "label": "proc_macro"},
    "test": {"path": "test/index.html", "kind": "rustdoc", "label": "test"},
}

SKIP_EXTENSIONS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".svg",
    ".ico",
    ".webp",
    ".css",
    ".js",
    ".mjs",
    ".wasm",
    ".woff",
    ".woff2",
    ".ttf",
    ".eot",
    ".pdf",
    ".zip",
    ".tar",
    ".gz",
    ".json",
    ".xml",
    ".txt",
    ".rs",
}

RUSTDOC_ITEM_PREFIXES = (
    "struct.",
    "enum.",
    "trait.",
    "fn.",
    "macro.",
    "type.",
    "constant.",
    "static.",
    "primitive.",
    "union.",
    "keyword.",
    "attr.",
    "derive.",
    "foreigntype.",
    "traitalias.",
)

logger = logging.getLogger("rust_docs_scraper")


# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------


@dataclass
class CodeBlock:
    language: str
    code: str


@dataclass
class SectionChunk:
    heading: str
    level: int
    anchor: str
    text: str


@dataclass
class ScrapedPage:
    url: str
    section: str
    relative_path: str
    doc_type: str  # "mdbook" | "rustdoc" | "generic"
    title: str
    breadcrumbs: list[str] = field(default_factory=list)
    item_kind: str | None = None
    signature: str | None = None
    summary: str = ""
    markdown: str = ""
    headings: list[dict[str, Any]] = field(default_factory=list)
    sections: list[SectionChunk] = field(default_factory=list)
    code_blocks: list[CodeBlock] = field(default_factory=list)
    links: list[str] = field(default_factory=list)
    toc: list[dict[str, Any]] = field(default_factory=list)
    scraped_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())

    def to_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "section": self.section,
            "relative_path": self.relative_path,
            "doc_type": self.doc_type,
            "title": self.title,
            "breadcrumbs": self.breadcrumbs,
            "item_kind": self.item_kind,
            "signature": self.signature,
            "summary": self.summary,
            "markdown": self.markdown,
            "headings": self.headings,
            "sections": [dataclasses.asdict(s) for s in self.sections],
            "code_blocks": [dataclasses.asdict(c) for c in self.code_blocks],
            "links": self.links,
            "scraped_at": self.scraped_at,
        }


@dataclass
class ScraperConfig:
    sections: list[str]
    start_urls: list[str]
    output_dir: Path
    output_format: str = "both"  # "markdown" | "json" | "both" | "none"
    sqlite_path: Path | None = None
    bundle_json_path: Path | None = None
    max_pages: int | None = None
    concurrency: int = 4
    delay: float = 0.25
    timeout: float = 20.0
    include_src: bool = False
    respect_robots: bool = True
    resume: bool = False
    local_dir: Path | None = None
    user_agent: str = "RustDocsOrganizedScraper/1.0 (+https://doc.rust-lang.org/)"


# ---------------------------------------------------------------------------
# URL & path helpers
# ---------------------------------------------------------------------------


def normalize_url(url: str) -> str:
    """Canonicalize a doc.rust-lang.org URL (strip fragments/queries, normalize index)."""
    parsed = urllib.parse.urlsplit(url)
    scheme = parsed.scheme or "https"
    netloc = parsed.netloc.lower()
    path = parsed.path or "/"

    path = re.sub(r"/{2,}", "/", path)
    if path.endswith("/index.html"):
        path = path[: -len("index.html")]
    if not path.startswith("/"):
        path = "/" + path

    return urllib.parse.urlunsplit((scheme, netloc, path, "", ""))


def extract_section(url: str) -> str:
    """Return top-level section name (e.g., 'book', 'std', 'cargo')."""
    path = urllib.parse.urlsplit(url).path.strip("/")
    if not path:
        return "root"
    return path.split("/", 1)[0]


def url_to_relative_stem(url: str) -> Path:
    """Convert a normalized URL into a safe relative path stem under output_dir."""
    path = urllib.parse.urlsplit(url).path.strip("/")
    if not path:
        return Path("root") / "index"
    if path.endswith("/"):
        path = path + "index"
    elif path.endswith(".html"):
        path = path[:-5]
    parts = [re.sub(r"[^A-Za-z0-9._-]", "_", p) for p in path.split("/") if p]
    return Path(*parts) if parts else Path("root") / "index"


def is_crawlable_url(
    url: str,
    allowed_prefixes: list[str],
    include_src: bool = False,
) -> bool:
    """Check whether a URL belongs to the allowed doc.rust-lang.org scope."""
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https"):
        return False
    if parsed.netloc.lower() != BASE_NETLOC:
        return False

    path = parsed.path
    lower_path = path.lower()

    _, ext = os.path.splitext(lower_path)
    if ext and ext not in (".html", ".htm") and (ext in SKIP_EXTENSIONS or len(ext) <= 6):
        return False

    if lower_path.endswith(("/print.html", "/toc.html", "/all.html", "/settings.html")) or lower_path == "/print.html":
        return False
    if not include_src and ("/src/" in lower_path or lower_path.startswith("/src/")):
        return False

    if allowed_prefixes:
        return any(path.startswith(prefix) for prefix in allowed_prefixes)
    return True


# ---------------------------------------------------------------------------
# HTML -> clean Markdown converter
# ---------------------------------------------------------------------------


def _detect_code_lang(tag: Tag) -> str:
    """Infer code block language from CSS classes on <pre> or <code>."""
    classes: list[str] = []
    for node in (tag, tag.find("code")):
        if isinstance(node, Tag) and node.get("class"):
            classes.extend(node.get("class", []))
    for cls in classes:
        if cls.startswith("language-"):
            return cls[len("language-") :]
        if cls in ("rust", "toml", "bash", "sh", "shell", "console", "json", "text", "c", "cpp"):
            return cls
    if any("rust" in c for c in classes):
        return "rust"
    return ""


def _clean_text(text: str) -> str:
    return re.sub(r"[ \t]+", " ", text)


def html_to_markdown(root: Tag, base_url: str) -> str:
    """Convert a BeautifulSoup content subtree into clean, readable Markdown."""

    def render(node: Any, list_depth: int = 0) -> str:
        if isinstance(node, NavigableString):
            return str(node)
        if not isinstance(node, Tag):
            return ""

        name = node.name.lower()

        if name in ("script", "style", "noscript", "button", "svg", "nav", "form"):
            return ""

        classes = set(node.get("class") or [])
        if classes & {"buttons", "nav-wrapper", "nav-chapters", "sidetoc", "out-of-band", "rightside"}:
            return ""

        if name in ("h1", "h2", "h3", "h4", "h5", "h6"):
            level = int(name[1])
            text = _clean_text(node.get_text(" ", strip=True))
            text = re.sub(r"\s*[§¶#]\s*$", "", text).strip()
            return f"\n\n{'#' * level} {text}\n\n" if text else ""

        if name == "pre":
            lang = _detect_code_lang(node)
            code_tag = node.find("code") or node
            code_text = code_tag.get_text().strip("\n")
            return f"\n\n```{lang}\n{code_text}\n```\n\n"

        if name == "code":
            if node.parent and node.parent.name == "pre":
                return node.get_text()
            text = node.get_text().strip()
            if "`" in text:
                return f"`` {text} ``"
            return f"`{text}`" if text else ""

        if name == "a":
            href = (node.get("href") or "").strip()
            label = "".join(render(c, list_depth) for c in node.children).strip()
            if not label:
                return ""
            if not href or href.startswith(("#", "javascript:")):
                return label
            abs_href = urllib.parse.urljoin(base_url, href)
            return f"[{label}]({abs_href})"

        if name in ("strong", "b"):
            inner = "".join(render(c, list_depth) for c in node.children).strip()
            return f"**{inner}**" if inner else ""

        if name in ("em", "i"):
            inner = "".join(render(c, list_depth) for c in node.children).strip()
            return f"*{inner}*" if inner else ""

        if name == "br":
            return "  \n"

        if name == "hr":
            return "\n\n---\n\n"

        if name == "p":
            inner = "".join(render(c, list_depth) for c in node.children).strip()
            inner = re.sub(r"\n{2,}", "\n", inner)
            return f"\n\n{inner}\n\n" if inner else ""

        if name == "blockquote":
            inner = "".join(render(c, list_depth) for c in node.children).strip()
            if not inner:
                return ""
            quoted = "\n".join(f"> {line}" if line.strip() else ">" for line in inner.splitlines())
            return f"\n\n{quoted}\n\n"

        if name in ("ul", "ol"):
            lines: list[str] = []
            idx = 1
            for child in node.find_all("li", recursive=False):
                prefix = f"{idx}. " if name == "ol" else "- "
                indent = "  " * list_depth
                item_text = "".join(render(c, list_depth + 1) for c in child.children).strip()
                item_lines = [ln for ln in item_text.splitlines() if ln.strip()]
                if item_lines:
                    lines.append(f"{indent}{prefix}{item_lines[0]}")
                    for cont in item_lines[1:]:
                        lines.append(f"{indent}  {cont}")
                idx += 1
            return "\n\n" + "\n".join(lines) + "\n\n" if lines else ""

        if name == "table":
            return _render_table(node)

        if name == "dl":
            parts: list[str] = []
            for child in node.children:
                if isinstance(child, Tag) and child.name == "dt":
                    term = "".join(render(c, list_depth) for c in child.children).strip()
                    if term:
                        parts.append(f"\n**{term}**")
                elif isinstance(child, Tag) and child.name == "dd":
                    desc = "".join(render(c, list_depth) for c in child.children).strip()
                    if desc:
                        parts.append(f": {desc}\n")
            return "\n" + "\n".join(parts) + "\n" if parts else ""

        return "".join(render(c, list_depth) for c in node.children)

    raw = render(root)
    return re.sub(r"\n{3,}", "\n\n", raw).strip()


def _render_table(table: Tag) -> str:
    rows: list[list[str]] = []
    for tr in table.find_all("tr"):
        cells = []
        for cell in tr.find_all(["th", "td"], recursive=False):
            text = _clean_text(cell.get_text(" ", strip=True)).replace("|", "\\|")
            cells.append(text)
        if cells:
            rows.append(cells)
    if not rows:
        return ""
    col_count = max(len(r) for r in rows)
    padded = [r + [""] * (col_count - len(r)) for r in rows]
    header = "| " + " | ".join(padded[0]) + " |"
    sep = "| " + " | ".join(["---"] * col_count) + " |"
    body = ["| " + " | ".join(r) + " |" for r in padded[1:]]
    return "\n\n" + "\n".join([header, sep, *body]) + "\n\n"


# ---------------------------------------------------------------------------
# Format-specific parsers (mdBook & rustdoc)
# ---------------------------------------------------------------------------


def _make_soup(html: str) -> BeautifulSoup:
    try:
        return BeautifulSoup(html, "lxml")
    except Exception:
        return BeautifulSoup(html, "html.parser")


def detect_doc_type(soup: BeautifulSoup, url: str) -> str:
    """Detect whether a page is mdBook, rustdoc, or generic HTML."""
    body = soup.body
    body_classes = set(body.get("class") or []) if body else set()
    if "rustdoc" in body_classes or soup.find("section", id="main-content"):
        return "rustdoc"
    if soup.find("nav", id="sidebar") or soup.find("div", id="page-wrapper") or soup.find("ol", class_="chapter"):
        return "mdbook"
    section = extract_section(url)
    if section in SECTION_PRESETS:
        return SECTION_PRESETS[section]["kind"]
    return "generic"


def _extract_code_blocks(container: Tag) -> list[CodeBlock]:
    blocks: list[CodeBlock] = []
    for pre in container.find_all("pre"):
        code_tag = pre.find("code") or pre
        code = code_tag.get_text().strip("\n")
        if code:
            blocks.append(CodeBlock(language=_detect_code_lang(pre), code=code))
    return blocks


def _extract_headings_and_sections(container: Tag) -> tuple[list[dict[str, Any]], list[SectionChunk]]:
    headings: list[dict[str, Any]] = []
    sections: list[SectionChunk] = []

    current_heading = "Introduction"
    current_level = 1
    current_anchor = ""
    buf: list[str] = []

    def flush() -> None:
        text = "\n".join(line for line in buf if line.strip()).strip()
        if text:
            sections.append(
                SectionChunk(
                    heading=current_heading,
                    level=current_level,
                    anchor=current_anchor,
                    text=text,
                )
            )

    for el in container.find_all(["h1", "h2", "h3", "h4", "p", "pre", "ul", "ol", "blockquote"], recursive=True):
        if el.find_parent(["pre", "blockquote"]):
            continue
        if el.name in ("h1", "h2", "h3", "h4"):
            flush()
            buf.clear()
            text = re.sub(r"\s*[§¶#]\s*$", "", el.get_text(" ", strip=True)).strip()
            anchor = el.get("id") or ""
            if not anchor:
                a_tag = el.find("a", attrs={"href": True})
                if a_tag and str(a_tag["href"]).startswith("#"):
                    anchor = str(a_tag["href"]).lstrip("#")
            level = int(el.name[1])
            headings.append({"level": level, "text": text, "anchor": anchor})
            current_heading = text or current_heading
            current_level = level
            current_anchor = anchor
        else:
            txt = el.get_text(" ", strip=True)
            if txt:
                buf.append(txt)

    flush()
    return headings, sections


def _extract_links(soup: BeautifulSoup, base_url: str) -> list[str]:
    seen: set[str] = set()
    links: list[str] = []
    for a in soup.find_all("a", href=True):
        href = str(a["href"]).strip()
        if not href or href.startswith(("#", "mailto:", "javascript:")):
            continue
        abs_url = normalize_url(urllib.parse.urljoin(base_url, href))
        if abs_url not in seen:
            seen.add(abs_url)
            links.append(abs_url)
    return links


def parse_mdbook_toc_html(html: str, base_url: str) -> list[dict[str, Any]]:
    """Parse an mdBook sidebar or standalone toc.html into a hierarchical TOC."""
    soup = _make_soup(html)
    chapter_list = soup.find("ol", class_="chapter")
    if not chapter_list:
        return []

    def parse_ol(ol: Tag) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for li in ol.find_all("li", recursive=False):
            a = li.find("a", href=True, recursive=False)
            if a is None:
                # Some mdBook versions wrap <a> inside a <div> inside <li>
                wrapper = li.find("div", recursive=False)
                if wrapper:
                    a = wrapper.find("a", href=True)
            entry: dict[str, Any] = {}
            if a:
                entry["title"] = _clean_text(a.get_text(" ", strip=True))
                entry["url"] = normalize_url(urllib.parse.urljoin(base_url, str(a["href"])))
            else:
                # Section divider or non-linked part title
                direct_text = _clean_text(
                    "".join(
                        str(c) if isinstance(c, NavigableString) else c.get_text(" ", strip=True)
                        for c in li.children
                        if not (isinstance(c, Tag) and c.name == "ol")
                    )
                ).strip()
                if not direct_text:
                    continue
                entry["title"] = direct_text
                entry["url"] = None

            nested = li.find("ol", recursive=False)
            if nested:
                entry["children"] = parse_ol(nested)
            items.append(entry)
        return items

    return parse_ol(chapter_list)


def flatten_toc_urls(toc: list[dict[str, Any]]) -> list[str]:
    """Return ordered unique chapter URLs from a nested TOC structure."""
    urls: list[str] = []
    seen: set[str] = set()

    def walk(nodes: list[dict[str, Any]]) -> None:
        for node in nodes:
            u = node.get("url")
            if u and u not in seen:
                seen.add(u)
                urls.append(u)
            if node.get("children"):
                walk(node["children"])

    walk(toc)
    return urls


def _infer_rustdoc_item_kind(url: str, soup: BeautifulSoup) -> str | None:
    body = soup.body
    if body:
        for cls in body.get("class") or []:
            if cls in ("mod", "struct", "enum", "trait", "fn", "macro", "primitive", "type", "constant", "static", "union"):
                return "module" if cls == "mod" else cls

    filename = urllib.parse.urlsplit(url).path.rsplit("/", 1)[-1]
    for prefix in RUSTDOC_ITEM_PREFIXES:
        if filename.startswith(prefix):
            return prefix.rstrip(".")
    if filename in ("", "index.html"):
        return "module"
    return None


def parse_page(html: str, url: str) -> ScrapedPage:
    """Parse an HTML page from doc.rust-lang.org into a structured ScrapedPage."""
    soup = _make_soup(html)
    norm_url = normalize_url(url)
    section = extract_section(norm_url)
    rel_path = str(url_to_relative_stem(norm_url))
    doc_type = detect_doc_type(soup, norm_url)

    links = _extract_links(soup, norm_url)
    toc: list[dict[str, Any]] = []
    breadcrumbs: list[str] = []
    item_kind: str | None = None
    signature: str | None = None

    title_tag = soup.title.get_text(" ", strip=True) if soup.title else ""

    if doc_type == "mdbook":
        if soup.find("ol", class_="chapter"):
            toc = parse_mdbook_toc_html(html, norm_url)
        main = soup.find("main") or soup.find("div", id="content") or soup.body
        h1 = main.find("h1") if main else None
        title = re.sub(r"\s*[§¶#]\s*$", "", h1.get_text(" ", strip=True)).strip() if h1 else title_tag
        book_label = SECTION_PRESETS.get(section, {}).get("label", section)
        breadcrumbs = [book_label, title] if title and title != book_label else [book_label]

    elif doc_type == "rustdoc":
        item_kind = _infer_rustdoc_item_kind(norm_url, soup)
        main = soup.find("section", id="main-content") or soup.find("main") or soup.body

        fqn = soup.find("div", class_="main-heading") or (main.find("h1") if main else None)
        if fqn:
            crumb_links = [a.get_text(strip=True) for a in fqn.find_all("a") if a.get_text(strip=True)]
            if crumb_links:
                breadcrumbs = crumb_links
            h1 = fqn.find("h1") or fqn
            title = re.sub(r"\s*[§¶#]\s*$", "", h1.get_text(" ", strip=True)).strip()
            title = re.sub(r"\s*Copy item path\s*$", "", title).strip()
        else:
            title = title_tag

        decl = main.find("pre", class_="item-decl") if main else None
        if decl:
            signature = decl.get_text().strip()

    else:
        main = soup.find("main") or soup.body
        h1 = main.find("h1") if main else None
        title = h1.get_text(" ", strip=True) if h1 else title_tag
        breadcrumbs = [section]

    if main is None:
        return ScrapedPage(
            url=norm_url,
            section=section,
            relative_path=rel_path,
            doc_type=doc_type,
            title=title or norm_url,
            breadcrumbs=breadcrumbs,
            item_kind=item_kind,
            signature=signature,
            links=links,
            toc=toc,
        )

    for noise in main.select("script, style, nav, .buttons, .nav-wrapper, .nav-chapters, .copy-path, .src, .out-of-band, .sub-variant-field .anchor"):
        noise.decompose()

    headings, sections = _extract_headings_and_sections(main)
    code_blocks = _extract_code_blocks(main)
    markdown = html_to_markdown(main, norm_url)

    summary = ""
    first_p = main.find("p")
    if first_p:
        summary = _clean_text(first_p.get_text(" ", strip=True))[:400]

    return ScrapedPage(
        url=norm_url,
        section=section,
        relative_path=rel_path,
        doc_type=doc_type,
        title=title or norm_url,
        breadcrumbs=breadcrumbs,
        item_kind=item_kind,
        signature=signature,
        summary=summary,
        markdown=markdown,
        headings=headings,
        sections=sections,
        code_blocks=code_blocks,
        links=links,
        toc=toc,
    )


# ---------------------------------------------------------------------------
# Output writers, SQLite corpus DB & resume store
# ---------------------------------------------------------------------------


def render_markdown_document(page: ScrapedPage) -> str:
    """Format a ScrapedPage as Markdown with YAML frontmatter."""
    fm_lines = [
        "---",
        f"title: {json.dumps(page.title, ensure_ascii=False)}",
        f"url: {json.dumps(page.url)}",
        f"section: {json.dumps(page.section)}",
        f"doc_type: {json.dumps(page.doc_type)}",
    ]
    if page.item_kind:
        fm_lines.append(f"item_kind: {json.dumps(page.item_kind)}")
    if page.breadcrumbs:
        fm_lines.append(f"breadcrumbs: {json.dumps(page.breadcrumbs, ensure_ascii=False)}")
    fm_lines.append(f"scraped_at: {json.dumps(page.scraped_at)}")
    fm_lines.append("---")

    body_parts = ["\n".join(fm_lines), ""]
    if page.signature and page.signature not in page.markdown:
        body_parts.append(f"```rust\n{page.signature}\n```\n")
    body_parts.append(page.markdown)
    return "\n".join(body_parts).strip() + "\n"


class CorpusSQLiteWriter:
    """Builds a compact, normalized, FTS5-searchable SQLite database of scraped Rust docs."""

    def __init__(self, db_path: Path, reset: bool = True) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        if reset and self.db_path.exists():
            self.db_path.unlink()
        self._lock = threading.Lock()
        self.conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self.conn.execute("PRAGMA journal_mode=WAL;")
        self.conn.execute("PRAGMA synchronous=NORMAL;")
        self.conn.execute("PRAGMA foreign_keys=ON;")
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS books (
                slug TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                kind TEXT NOT NULL,
                base_url TEXT NOT NULL,
                toc_json TEXT
            );

            CREATE TABLE IF NOT EXISTS pages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                book_slug TEXT NOT NULL REFERENCES books(slug),
                chapter_order INTEGER,
                url TEXT UNIQUE NOT NULL,
                relative_path TEXT NOT NULL,
                doc_type TEXT NOT NULL,
                item_kind TEXT,
                title TEXT NOT NULL,
                summary TEXT,
                signature TEXT,
                markdown TEXT NOT NULL,
                scraped_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sections (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
                seq INTEGER NOT NULL,
                heading TEXT NOT NULL,
                level INTEGER NOT NULL,
                anchor TEXT,
                text TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS code_blocks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
                seq INTEGER NOT NULL,
                language TEXT,
                code TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_pages_book_order ON pages(book_slug, chapter_order);
            CREATE INDEX IF NOT EXISTS idx_sections_page ON sections(page_id, seq);
            CREATE INDEX IF NOT EXISTS idx_code_blocks_page ON code_blocks(page_id, seq);

            CREATE VIRTUAL TABLE IF NOT EXISTS pages_fts USING fts5(
                title,
                summary,
                markdown,
                content='pages',
                content_rowid='id',
                tokenize='porter unicode61'
            );
            """
        )
        self.conn.commit()

    def upsert_book(self, slug: str, title: str, kind: str, base_url: str, toc: list[dict[str, Any]] | None = None) -> None:
        with self._lock:
            self.conn.execute(
                """
                INSERT INTO books (slug, title, kind, base_url, toc_json)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(slug) DO UPDATE SET
                    title = excluded.title,
                    kind = excluded.kind,
                    base_url = excluded.base_url,
                    toc_json = COALESCE(excluded.toc_json, books.toc_json)
                """,
                (
                    slug,
                    title,
                    kind,
                    base_url,
                    json.dumps(toc, ensure_ascii=False) if toc else None,
                ),
            )
            self.conn.commit()

    def write_page(self, page: ScrapedPage, chapter_order: int | None = None) -> None:
        with self._lock:
            meta = SECTION_PRESETS.get(page.section, {})
            self.conn.execute(
                """
                INSERT OR IGNORE INTO books (slug, title, kind, base_url)
                VALUES (?, ?, ?, ?)
                """,
                (
                    page.section,
                    meta.get("label", page.section),
                    meta.get("kind", page.doc_type),
                    urllib.parse.urljoin(BASE_URL, meta.get("path", f"{page.section}/")),
                ),
            )
            existing = self.conn.execute("SELECT id FROM pages WHERE url = ?", (page.url,)).fetchone()
            if existing:
                page_id = existing[0]
                self.conn.execute("DELETE FROM sections WHERE page_id = ?", (page_id,))
                self.conn.execute("DELETE FROM code_blocks WHERE page_id = ?", (page_id,))
                self.conn.execute(
                    """
                    UPDATE pages
                    SET book_slug=?, chapter_order=?, relative_path=?, doc_type=?, item_kind=?,
                        title=?, summary=?, signature=?, markdown=?, scraped_at=?
                    WHERE id=?
                    """,
                    (
                        page.section,
                        chapter_order,
                        page.relative_path,
                        page.doc_type,
                        page.item_kind,
                        page.title,
                        page.summary,
                        page.signature,
                        page.markdown,
                        page.scraped_at,
                        page_id,
                    ),
                )
            else:
                cur = self.conn.execute(
                    """
                    INSERT INTO pages
                    (book_slug, chapter_order, url, relative_path, doc_type, item_kind,
                     title, summary, signature, markdown, scraped_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        page.section,
                        chapter_order,
                        page.url,
                        page.relative_path,
                        page.doc_type,
                        page.item_kind,
                        page.title,
                        page.summary,
                        page.signature,
                        page.markdown,
                        page.scraped_at,
                    ),
                )
                page_id = cur.lastrowid

            if page.sections:
                self.conn.executemany(
                    "INSERT INTO sections (page_id, seq, heading, level, anchor, text) VALUES (?, ?, ?, ?, ?, ?)",
                    [(page_id, i, s.heading, s.level, s.anchor, s.text) for i, s in enumerate(page.sections)],
                )
            if page.code_blocks:
                self.conn.executemany(
                    "INSERT INTO code_blocks (page_id, seq, language, code) VALUES (?, ?, ?, ?)",
                    [(page_id, i, c.language, c.code) for i, c in enumerate(page.code_blocks)],
                )
            self.conn.commit()

    def finalize(self) -> None:
        """Rebuild FTS5 index, switch to DELETE journal mode, and VACUUM for minimal size."""
        with self._lock:
            self.conn.execute("INSERT INTO pages_fts(pages_fts) VALUES('rebuild');")
            self.conn.commit()
            self.conn.execute("PRAGMA journal_mode=DELETE;")
            self.conn.execute("VACUUM;")
            self.conn.close()


class StateStore:
    """SQLite-backed state store for resumable scraping and manifest generation."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._lock = threading.Lock()
        self.conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS pages (
                url TEXT PRIMARY KEY,
                section TEXT,
                relative_path TEXT,
                doc_type TEXT,
                item_kind TEXT,
                title TEXT,
                status TEXT,
                error TEXT,
                scraped_at TEXT
            )
            """
        )
        self.conn.commit()

    def is_done(self, url: str) -> bool:
        with self._lock:
            row = self.conn.execute("SELECT status FROM pages WHERE url = ?", (url,)).fetchone()
            return row is not None and row[0] == "ok"

    def record_ok(self, page: ScrapedPage) -> None:
        with self._lock:
            self.conn.execute(
                """
                INSERT OR REPLACE INTO pages
                (url, section, relative_path, doc_type, item_kind, title, status, error, scraped_at)
                VALUES (?, ?, ?, ?, ?, ?, 'ok', NULL, ?)
                """,
                (
                    page.url,
                    page.section,
                    page.relative_path,
                    page.doc_type,
                    page.item_kind,
                    page.title,
                    page.scraped_at,
                ),
            )
            self.conn.commit()

    def record_error(self, url: str, error: str) -> None:
        with self._lock:
            self.conn.execute(
                """
                INSERT OR REPLACE INTO pages
                (url, section, relative_path, doc_type, item_kind, title, status, error, scraped_at)
                VALUES (?, ?, ?, NULL, NULL, NULL, 'error', ?, ?)
                """,
                (
                    url,
                    extract_section(url),
                    str(url_to_relative_stem(url)),
                    error[:500],
                    datetime.now(UTC).isoformat(),
                ),
            )
            self.conn.commit()

    def all_pages(self) -> list[dict[str, Any]]:
        with self._lock:
            cur = self.conn.execute(
                """
                SELECT url, section, relative_path, doc_type, item_kind, title, status, scraped_at
                FROM pages
                ORDER BY section, relative_path
                """
            )
            cols = [d[0] for d in cur.description]
            return [dict(zip(cols, row, strict=False)) for row in cur.fetchall()]

    def close(self) -> None:
        self.conn.close()


# ---------------------------------------------------------------------------
# Scraper engine
# ---------------------------------------------------------------------------


class RateLimiter:
    """Thread-safe minimum interval limiter between HTTP requests."""

    def __init__(self, delay: float) -> None:
        self.delay = max(0.0, delay)
        self._lock = threading.Lock()
        self._next_time = 0.0

    def wait(self) -> None:
        if self.delay <= 0:
            return
        with self._lock:
            now = time.monotonic()
            if now < self._next_time:
                time.sleep(self._next_time - now)
            self._next_time = time.monotonic() + self.delay


class RustDocsScraper:
    def __init__(self, config: ScraperConfig) -> None:
        self.config = config
        self.config.output_dir.mkdir(parents=True, exist_ok=True)
        self.state = StateStore(self.config.output_dir / "state.db")
        self.rate_limiter = RateLimiter(config.delay)
        self._write_lock = threading.Lock()
        self._tocs: dict[str, list[dict[str, Any]]] = {}
        self._chapter_order: dict[str, int] = {}
        self._bundle_pages: dict[str, list[dict[str, Any]]] = {}
        self.jsonl_path = self.config.output_dir / "corpus.jsonl"

        self.sqlite_writer = CorpusSQLiteWriter(config.sqlite_path, reset=not config.resume) if config.sqlite_path else None
        self.session = self._build_session()
        self.robots: urllib.robotparser.RobotFileParser | None = None

    def _build_session(self) -> requests.Session:
        session = requests.Session()
        session.headers.update(
            {
                "User-Agent": self.config.user_agent,
                "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9",
            }
        )
        retry = Retry(
            total=4,
            backoff_factor=0.8,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=("GET", "HEAD"),
            respect_retry_after_header=True,
        )
        adapter = HTTPAdapter(
            max_retries=retry,
            pool_connections=max(8, self.config.concurrency * 2),
            pool_maxsize=max(8, self.config.concurrency * 2),
        )
        session.mount("https://", adapter)
        session.mount("http://", adapter)
        return session

    def _load_robots(self) -> None:
        if not self.config.respect_robots or self.config.local_dir:
            return
        rp = urllib.robotparser.RobotFileParser()
        robots_url = urllib.parse.urljoin(BASE_URL, "robots.txt")
        try:
            resp = self.session.get(robots_url, timeout=self.config.timeout)
            if resp.status_code == 200:
                rp.parse(resp.text.splitlines())
                self.robots = rp
                logger.info("Loaded robots.txt from %s", robots_url)
            else:
                logger.info("No robots.txt restrictions (HTTP %s)", resp.status_code)
        except Exception as exc:
            logger.warning("Could not fetch robots.txt (%s); proceeding politely.", exc)

    def _can_fetch(self, url: str) -> bool:
        if self.robots is None:
            return True
        return self.robots.can_fetch(self.config.user_agent, url)

    def _discover_mdbook_toc(self, section: str) -> list[str]:
        """Fetch modern mdBook `toc.html` to seed exact chapter order."""
        meta = SECTION_PRESETS.get(section)
        if not meta or meta["kind"] != "mdbook":
            return []
        base = urllib.parse.urljoin(BASE_URL, meta["path"])
        toc_url = urllib.parse.urljoin(base, "toc.html")
        try:
            self.rate_limiter.wait()
            resp = self.session.get(toc_url, timeout=self.config.timeout)
            if resp.status_code != 200:
                return []
            resp.encoding = resp.apparent_encoding or "utf-8"
            toc = parse_mdbook_toc_html(resp.text, base)
            if not toc:
                return []
            self._tocs[section] = toc
            urls = flatten_toc_urls(toc)
            for idx, u in enumerate(urls):
                self._chapter_order[u] = idx
            if self.sqlite_writer:
                self.sqlite_writer.upsert_book(section, meta["label"], meta["kind"], base, toc)
            logger.info("Loaded TOC for '%s' (%d chapters)", section, len(urls))
            return urls
        except Exception as exc:
            logger.debug("Could not fetch toc.html for %s: %s", section, exc)
            return []

    def _resolve_seeds_and_prefixes(self) -> tuple[list[str], list[str]]:
        seeds: list[str] = []
        prefixes: list[str] = []

        target_sections = self.config.sections or ([] if self.config.start_urls else ["book"])

        for sec in target_sections:
            if sec not in SECTION_PRESETS:
                msg = f"Unknown section '{sec}'. Valid presets: {', '.join(sorted(SECTION_PRESETS))}"
                raise ValueError(msg)
            rel = SECTION_PRESETS[sec]["path"]
            seed_url = normalize_url(urllib.parse.urljoin(BASE_URL, rel))
            prefixes.append(f"/{sec}/")

            toc_urls = [] if self.config.local_dir else self._discover_mdbook_toc(sec)
            if toc_urls:
                seeds.extend(toc_urls)
            else:
                seeds.append(seed_url)

        for raw in self.config.start_urls:
            norm = normalize_url(raw)
            seeds.append(norm)
            p = urllib.parse.urlsplit(norm).path
            prefix = p if p.endswith("/") else p.rsplit("/", 1)[0] + "/"
            prefixes.append(prefix)

        return list(dict.fromkeys(seeds)), list(dict.fromkeys(prefixes))

    def _save_page(self, page: ScrapedPage) -> None:
        if self.config.output_format in ("markdown", "both"):
            stem = self.config.output_dir / page.relative_path
            stem.parent.mkdir(parents=True, exist_ok=True)
            md_path = stem.parent / f"{stem.name}.md"
            md_path.write_text(render_markdown_document(page), encoding="utf-8")

        if self.config.output_format in ("json", "both"):
            stem = self.config.output_dir / page.relative_path
            stem.parent.mkdir(parents=True, exist_ok=True)
            json_path = stem.parent / f"{stem.name}.json"
            json_path.write_text(
                json.dumps(page.to_dict(), indent=2, ensure_ascii=False),
                encoding="utf-8",
            )

        chapter_order = self._chapter_order.get(page.url)

        if self.sqlite_writer:
            self.sqlite_writer.write_page(page, chapter_order=chapter_order)

        with self._write_lock:
            if page.toc and page.section not in self._tocs:
                self._tocs[page.section] = page.toc
            if self.config.output_format != "none" and page.section in self._tocs:
                toc_path = self.config.output_dir / page.section / "_toc.json"
                if not toc_path.exists():
                    toc_path.parent.mkdir(parents=True, exist_ok=True)
                    toc_path.write_text(
                        json.dumps(self._tocs[page.section], indent=2, ensure_ascii=False),
                        encoding="utf-8",
                    )

            if self.config.output_format != "none":
                with self.jsonl_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(page.to_dict(), ensure_ascii=False) + "\n")

            if self.config.bundle_json_path:
                entry = {
                    "order": chapter_order,
                    "url": page.url,
                    "relative_path": page.relative_path,
                    "title": page.title,
                    "summary": page.summary,
                    "markdown": page.markdown,
                    "headings": page.headings,
                    "code_blocks": [dataclasses.asdict(c) for c in page.code_blocks],
                }
                self._bundle_pages.setdefault(page.section, []).append(entry)

        self.state.record_ok(page)

    def _fetch_html(self, url: str) -> str | None:
        self.rate_limiter.wait()
        resp = self.session.get(url, timeout=self.config.timeout)
        content_type = (resp.headers.get("Content-Type") or "").lower()
        if resp.status_code != 200:
            msg = f"HTTP {resp.status_code}"
            raise RuntimeError(msg)
        if "text/html" not in content_type and "application/xhtml+xml" not in content_type:
            return None
        resp.encoding = resp.apparent_encoding or "utf-8"
        return resp.text

    def _run_local(self, allowed_prefixes: list[str]) -> dict[str, int]:
        assert self.config.local_dir is not None
        root = self.config.local_dir.resolve()
        if not root.is_dir():
            msg = f"Local docs directory not found: {root}"
            raise FileNotFoundError(msg)

        # Load any local toc.html files first for chapter ordering
        for toc_file in root.rglob("toc.html"):
            sec = toc_file.parent.name
            if sec in SECTION_PRESETS:
                base = urllib.parse.urljoin(BASE_URL, SECTION_PRESETS[sec]["path"])
                toc = parse_mdbook_toc_html(toc_file.read_text(encoding="utf-8", errors="replace"), base)
                if toc:
                    self._tocs[sec] = toc
                    for idx, u in enumerate(flatten_toc_urls(toc)):
                        self._chapter_order[u] = idx
                    if self.sqlite_writer:
                        meta = SECTION_PRESETS[sec]
                        self.sqlite_writer.upsert_book(sec, meta["label"], meta["kind"], base, toc)

        html_files: list[Path] = []
        for path in sorted(root.rglob("*.html")):
            rel_posix = "/" + path.relative_to(root).as_posix()
            url = normalize_url(urllib.parse.urljoin(BASE_URL, rel_posix.lstrip("/")))
            if is_crawlable_url(url, allowed_prefixes, include_src=self.config.include_src):
                html_files.append(path)

        if self.config.max_pages is not None:
            html_files = html_files[: self.config.max_pages]

        logger.info("Found %d local HTML files to parse under %s", len(html_files), root)
        counts = {"ok": 0, "skipped": 0, "errors": 0}

        for path in html_files:
            rel_posix = path.relative_to(root).as_posix()
            url = normalize_url(urllib.parse.urljoin(BASE_URL, rel_posix))
            if self.config.resume and self.state.is_done(url):
                counts["skipped"] += 1
                continue
            try:
                html = path.read_text(encoding="utf-8", errors="replace")
                page = parse_page(html, url)
                self._save_page(page)
                counts["ok"] += 1
            except Exception as exc:
                logger.warning("Failed parsing %s: %s", path, exc)
                self.state.record_error(url, str(exc))
                counts["errors"] += 1

        return counts

    def _write_bundle_json(self) -> None:
        if not self.config.bundle_json_path:
            return
        self.config.bundle_json_path.parent.mkdir(parents=True, exist_ok=True)
        books_out: dict[str, Any] = {}
        for sec, pages in sorted(self._bundle_pages.items()):
            pages.sort(key=lambda p: (p["order"] is None, p["order"] if p["order"] is not None else 10**9, p["relative_path"]))
            meta = SECTION_PRESETS.get(sec, {})
            books_out[sec] = {
                "title": meta.get("label", sec),
                "kind": meta.get("kind", "mdbook"),
                "base_url": urllib.parse.urljoin(BASE_URL, meta.get("path", f"{sec}/")),
                "page_count": len(pages),
                "toc": self._tocs.get(sec, []),
                "pages": pages,
            }
        payload = {
            "source": BASE_URL,
            "generated_at": datetime.now(UTC).isoformat(),
            "book_count": len(books_out),
            "total_pages": sum(b["page_count"] for b in books_out.values()),
            "books": books_out,
        }
        self.config.bundle_json_path.write_text(
            json.dumps(payload, separators=(",", ":"), ensure_ascii=False),
            encoding="utf-8",
        )
        logger.info("Wrote JSON bundle to %s", self.config.bundle_json_path)

    def run(self) -> dict[str, int]:
        if not self.config.resume and self.jsonl_path.exists():
            self.jsonl_path.unlink()

        self._load_robots()
        seeds, prefixes = self._resolve_seeds_and_prefixes()

        if self.config.local_dir:
            counts = self._run_local(prefixes)
            self._finish()
            return counts

        queue: deque[str] = deque(seeds)
        seen: set[str] = set(seeds)
        counts = {"ok": 0, "skipped": 0, "errors": 0}
        processed = 0

        logger.info(
            "Starting crawl | seeds=%d | prefixes=%s | workers=%d | delay=%.2fs",
            len(seeds),
            prefixes,
            self.config.concurrency,
            self.config.delay,
        )

        with concurrent.futures.ThreadPoolExecutor(max_workers=self.config.concurrency) as pool:
            in_flight: dict[concurrent.futures.Future[ScrapedPage | None], str] = {}

            def submit_available() -> None:
                nonlocal processed
                while queue and len(in_flight) < self.config.concurrency * 2:
                    if self.config.max_pages is not None and processed >= self.config.max_pages:
                        break
                    url = queue.popleft()
                    if self.config.resume and self.state.is_done(url):
                        counts["skipped"] += 1
                        continue
                    if not self._can_fetch(url):
                        logger.debug("Blocked by robots.txt: %s", url)
                        counts["skipped"] += 1
                        continue
                    processed += 1
                    fut = pool.submit(self._fetch_and_parse, url)
                    in_flight[fut] = url

            submit_available()

            while in_flight:
                done, _ = concurrent.futures.wait(
                    in_flight.keys(),
                    return_when=concurrent.futures.FIRST_COMPLETED,
                )
                for fut in done:
                    url = in_flight.pop(fut)
                    try:
                        page = fut.result()
                        if page is None:
                            counts["skipped"] += 1
                            continue
                        self._save_page(page)
                        counts["ok"] += 1
                        if counts["ok"] % 25 == 0:
                            logger.info(
                                "Progress: %d scraped, %d queued, %d errors",
                                counts["ok"],
                                len(queue),
                                counts["errors"],
                            )
                        for link in page.links:
                            if link not in seen and is_crawlable_url(link, prefixes, include_src=self.config.include_src):
                                seen.add(link)
                                queue.append(link)
                    except Exception as exc:
                        logger.warning("Failed %s: %s", url, exc)
                        self.state.record_error(url, str(exc))
                        counts["errors"] += 1

                submit_available()

        self._finish()
        return counts

    def _finish(self) -> None:
        if self.config.output_format != "none":
            self._write_manifest()
        if self.config.bundle_json_path:
            self._write_bundle_json()
        if self.sqlite_writer:
            self.sqlite_writer.finalize()
        self.state.close()

    def _fetch_and_parse(self, url: str) -> ScrapedPage | None:
        html = self._fetch_html(url)
        if html is None:
            return None
        return parse_page(html, url)

    def _write_manifest(self) -> None:
        pages = self.state.all_pages()
        by_section: dict[str, list[dict[str, Any]]] = {}
        for p in pages:
            by_section.setdefault(p["section"], []).append(p)

        manifest = {
            "source": BASE_URL,
            "generated_at": datetime.now(UTC).isoformat(),
            "total_pages": len(pages),
            "sections": {sec: {"count": len(items), "pages": items} for sec, items in sorted(by_section.items())},
        }
        manifest_path = self.config.output_dir / "manifest.json"
        manifest_path.write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        logger.info("Wrote manifest to %s (%d pages)", manifest_path, len(pages))


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Scrape and parse https://doc.rust-lang.org/ into SQLite, JSON, and/or Markdown.")
    parser.add_argument(
        "--sections",
        nargs="+",
        choices=sorted(SECTION_PRESETS.keys()),
        default=[],
        help="One or more preset doc.rust-lang.org sections to scrape (default: book).",
    )
    parser.add_argument(
        "--start-url",
        action="append",
        default=[],
        help="Custom starting URL(s) under https://doc.rust-lang.org/ (repeatable).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("rust_docs_output"),
        help="Output directory for per-page files and state.db (default: ./rust_docs_output).",
    )
    parser.add_argument(
        "--format",
        choices=("markdown", "json", "both", "none"),
        default="both",
        help="Per-page output format (default: both; use 'none' when only building --sqlite / --bundle-json).",
    )
    parser.add_argument(
        "--sqlite",
        type=Path,
        default=None,
        help="Path to write a compact, FTS5-searchable SQLite database (e.g., rust_books.db).",
    )
    parser.add_argument(
        "--bundle-json",
        type=Path,
        default=None,
        help="Path to write a single organized JSON bundle grouped by book (e.g., rust_books.json).",
    )
    parser.add_argument(
        "--max-pages",
        type=int,
        default=None,
        help="Optional cap on total pages to scrape (useful for quick test runs).",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=4,
        help="Number of concurrent worker threads (default: 4).",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=0.25,
        help="Minimum delay in seconds between HTTP requests (default: 0.25).",
    )
    parser.add_argument(
        "--user-agent",
        type=str,
        default="RustDocsOrganizedScraper/1.0 (+https://doc.rust-lang.org/)",
        help="Custom HTTP User-Agent string.",
    )
    parser.add_argument(
        "--include-src",
        action="store_true",
        help="Also crawl rustdoc /src/ HTML source mirrors (skipped by default).",
    )
    parser.add_argument(
        "--ignore-robots",
        action="store_true",
        help="Skip robots.txt checks (not recommended).",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Resume an interrupted crawl using state.db in --output.",
    )
    parser.add_argument(
        "--local-dir",
        type=Path,
        default=None,
        help='Parse local offline rustup docs instead of scraping over HTTP (e.g., "$(rustc --print sysroot)/share/doc/rust/html").',
    )
    parser.add_argument(
        "--list-sections",
        action="store_true",
        help="Print available section presets and exit.",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Enable debug logging.",
    )
    return parser


def main(argv: Iterable[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.list_sections:
        for _key, _meta in sorted(SECTION_PRESETS.items()):
            pass
        return 0

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )

    config = ScraperConfig(
        sections=args.sections,
        start_urls=args.start_url,
        output_dir=args.output,
        output_format=args.format,
        sqlite_path=args.sqlite,
        bundle_json_path=args.bundle_json,
        max_pages=args.max_pages,
        concurrency=max(1, args.concurrency),
        delay=max(0.0, args.delay),
        include_src=args.include_src,
        respect_robots=not args.ignore_robots,
        resume=args.resume,
        local_dir=args.local_dir,
        user_agent=args.user_agent,
    )

    scraper = RustDocsScraper(config)
    counts = scraper.run()
    logger.info(
        "Done! Scraped=%d | Skipped=%d | Errors=%d",
        counts["ok"],
        counts["skipped"],
        counts["errors"],
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
