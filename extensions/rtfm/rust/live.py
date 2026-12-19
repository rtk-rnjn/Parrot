# extensions/rtfm/rust/live.py

from __future__ import annotations

import asyncio
import json
import re
import tomllib
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import quote

import aiohttp
from bs4 import BeautifulSoup
from rapidfuzz import fuzz, process

from ..docs.references import fetch, soup_of

CRATES_API = "https://crates.io/api/v1"
OSV_QUERY = "https://api.osv.dev/v1/query"
OSV_VULN = "https://api.osv.dev/v1/vulns"
CLIPPY_LINTS = "https://rust-lang.github.io/rust-clippy/master/lints.json"
RFC_INDEX = "https://www.ncameron.org/rfcs/"
RUST_RELEASE_MANIFEST = "https://static.rust-lang.org/dist/channel-rust-stable.toml"
RUST_RELEASES = "https://blog.rust-lang.org/releases/"
DOCS_RS = "https://docs.rs"
HTTP_OK = 200
MIN_LINT_MATCH = 45
MIN_RFC_MATCH = 45
MIN_KEYWORD_MATCH = 55


class RustLiveError(Exception):
    """An upstream Rust data source could not be read or parsed."""


@dataclass(frozen=True, slots=True)
class Advisory:
    identifier: str
    summary: str
    details: str
    modified: str | None
    url: str
    aliases: tuple[str, ...] = ()
    affected_versions: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class CrateRecord:
    name: str
    version: str
    description: str
    license: str | None
    rust_version: str | None
    downloads: int
    recent_downloads: int | None
    repository: str | None
    documentation: str
    dependencies: tuple[str, ...]
    keywords: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ClippyLint:
    name: str
    group: str
    description: str
    docs_url: str
    since: str | None = None


@dataclass(frozen=True, slots=True)
class RfcRecord:
    number: int
    title: str
    url: str


@dataclass(frozen=True, slots=True)
class RustRelease:
    version: str
    released: date
    components: tuple[tuple[str, str], ...]


async def get_json(
    session: aiohttp.ClientSession,
    url: str,
    *,
    payload: dict[str, Any] | None = None,
) -> Any:
    try:
        request = (
            session.post(url, json=payload, timeout=aiohttp.ClientTimeout(total=30))
            if payload is not None
            else session.get(url, timeout=aiohttp.ClientTimeout(total=30))
        )
        async with request as response:
            if response.status != HTTP_OK:
                msg = f"The live source returned HTTP {response.status}."
                raise RustLiveError(msg)
            return await response.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, json.JSONDecodeError) as error:
        msg = "Could not reach the live Rust data source. Try again shortly."
        raise RustLiveError(msg) from error


async def get_text(session: aiohttp.ClientSession, url: str) -> str:
    data = await fetch(session, url, retries=1)
    if data is None:
        msg = "Could not reach the live Rust data source. Try again shortly."
        raise RustLiveError(msg)
    return data.decode("utf-8", "replace")


async def lookup_crate(session: aiohttp.ClientSession, name: str, version: str | None = None) -> CrateRecord:
    payload = await get_json(session, f"{CRATES_API}/crates/{quote(name, safe='')}")
    crate = payload.get("crate") or {}
    versions = payload.get("versions") or []
    chosen = str(version or crate.get("max_stable_version") or crate.get("max_version") or crate.get("newest_version"))
    version_data = next((item for item in versions if item.get("num") == chosen), None)
    if not crate or version_data is None:
        msg = f"The crate `{name}` has no published version `{chosen}`."
        raise RustLiveError(msg)

    dependency_payload = await get_json(
        session,
        f"{CRATES_API}/crates/{quote(crate['name'], safe='')}/{quote(chosen, safe='')}/dependencies",
    )
    dependencies = tuple(f"{item['crate_id']} {item['req']}" for item in dependency_payload.get("dependencies", []) if item.get("kind") == "normal")
    raw_docs = f"{DOCS_RS}/{quote(crate['name'], safe='')}/{quote(chosen, safe='.')}/{quote(crate['name'], safe='')}/"
    return CrateRecord(
        crate["name"],
        chosen,
        crate.get("description") or "No description published.",
        version_data.get("license"),
        version_data.get("rust_version"),
        int(crate.get("downloads") or 0),
        crate.get("recent_downloads"),
        crate.get("repository"),
        raw_docs,
        dependencies,
        tuple(item.get("keyword", "") for item in payload.get("keywords", []) if item.get("keyword")),
    )


async def lookup_advisories(session: aiohttp.ClientSession, crate: str, version: str | None = None) -> list[Advisory]:
    payload: dict[str, Any] = {"package": {"name": crate, "ecosystem": "crates.io"}}
    if version:
        payload["version"] = version
    data = await get_json(session, OSV_QUERY, payload=payload)
    return [advisory_from_json(item) for item in data.get("vulns", []) if isinstance(item, dict)]


async def lookup_vulnerability(session: aiohttp.ClientSession, identifier: str) -> Advisory | None:
    try:
        data = await get_json(session, f"{OSV_VULN}/{quote(identifier, safe='')}")
    except RustLiveError as error:
        if "HTTP 404" in str(error):
            return None
        raise
    if not isinstance(data, dict) or not data:
        return None
    return advisory_from_json(data)


def advisory_from_json(data: dict[str, Any]) -> Advisory:
    identifier = str(data.get("id") or "Unknown advisory")
    references = data.get("references") or []
    url = next(
        (entry.get("url") for entry in references if entry.get("type") == "ADVISORY" and entry.get("url")),
        None,
    )
    url = url or f"https://osv.dev/vulnerability/{quote(identifier, safe='')}"
    affected_versions = []
    for package in data.get("affected") or []:
        for version_range in package.get("ranges") or []:
            introduced = None
            for event in version_range.get("events") or []:
                if "introduced" in event:
                    introduced = event["introduced"]
                if "fixed" in event and introduced is not None:
                    affected_versions.append(f"{introduced} through <{event['fixed']}")
                    introduced = None
                if "last_affected" in event and introduced is not None:
                    affected_versions.append(f"{introduced} through {event['last_affected']}")
                    introduced = None
    return Advisory(
        identifier,
        str(data.get("summary") or "No summary provided."),
        str(data.get("details") or ""),
        data.get("modified"),
        url,
        tuple(str(alias) for alias in data.get("aliases") or []),
        tuple(dict.fromkeys(affected_versions)),
    )


async def search_clippy(session: aiohttp.ClientSession, query: str, limit: int = 8) -> list[ClippyLint]:
    payload = await get_json(session, CLIPPY_LINTS)
    entries = payload.get("lints") or payload.get("lint") or [] if isinstance(payload, dict) else payload
    if not isinstance(entries, list):
        msg = "Clippy's live lint index had an unexpected format."
        raise RustLiveError(msg)

    lints: list[ClippyLint] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or entry.get("lint") or "")
        if not name:
            continue
        group = str(entry.get("group") or entry.get("category") or "Clippy")
        slug = name.removeprefix("clippy::")
        docs = str(entry.get("url") or f"https://rust-lang.github.io/rust-clippy/master/index.html#{slug}")
        explanation = entry.get("explanation") or entry.get("description") or entry.get("desc") or ""
        lints.append(
            ClippyLint(
                name,
                group,
                strip_markup(str(explanation)),
                docs,
                entry.get("since"),
            )
        )

    names = [lint.name for lint in lints]
    matches = await asyncio.to_thread(process.extract, query, names, scorer=fuzz.WRatio, limit=limit)
    by_name = {lint.name: lint for lint in lints}
    return [by_name[name] for name, score, _index in matches if score >= MIN_LINT_MATCH]


def strip_markup(source: str) -> str:
    source = re.sub(r"```(?:\w+)?\s*(.*?)```", r"\1", source, flags=re.DOTALL)
    source = re.sub(r"`([^`]+)`", r"\1", source)
    source = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", source)
    source = re.sub(r"[*_#]", "", source)
    return re.sub(r"\s+", " ", source).strip()


async def search_rfcs(session: aiohttp.ClientSession, query: str, limit: int = 8) -> list[RfcRecord]:
    source = await get_text(session, RFC_INDEX)
    soup = BeautifulSoup(source, "lxml")
    entries: dict[int, RfcRecord] = {}
    for anchor in soup.select("a[href]"):
        label = " ".join(anchor.get_text(" ", strip=True).split())
        rfc_match = re.match(r"^(\d{4})\s+(.+)$", label)
        if rfc_match is None:
            continue
        number, title = int(rfc_match[1]), rfc_match[2]
        url = f"https://github.com/rust-lang/rfcs/blob/master/text/{number:04d}-{slugify(title)}.md"
        href = anchor.get("href")
        if isinstance(href, str) and href.startswith(
            (
                "https://github.com/rust-lang/rfcs",
                "https://github.com/rust-lang/rfcs/",
            )
        ):
            url = href
        entries[number] = RfcRecord(number, title, url)

    if not entries:
        msg = "The live RFC index did not contain any RFC entries."
        raise RustLiveError(msg)
    match_map = {f"RFC {item.number:04d} {item.title}": item for item in entries.values()}
    normalized = query.strip().removeprefix("RFC ")
    if normalized.isdigit():
        number = int(normalized)
        return [entry for entry in entries.values() if entry.number == number]
    matches = await asyncio.to_thread(process.extract, query, list(match_map), scorer=fuzz.WRatio, limit=limit)
    return [match_map[label] for label, score, _index in matches if score >= MIN_RFC_MATCH]


def slugify(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.casefold()).strip("-")


async def latest_release(session: aiohttp.ClientSession) -> RustRelease:
    source = await get_text(session, RUST_RELEASE_MANIFEST)
    return parse_release_manifest(source)


async def release_for(session: aiohttp.ClientSession, version: str | None) -> RustRelease:
    if not version:
        return await latest_release(session)
    source = await get_text(
        session,
        f"https://static.rust-lang.org/dist/channel-rust-{quote(version, safe='.-')}.toml",
    )
    return parse_release_manifest(source)


def parse_release_manifest(source: str) -> RustRelease:
    try:
        data = tomllib.loads(source)
    except tomllib.TOMLDecodeError as error:
        msg = "Rust's stable channel manifest could not be parsed."
        raise RustLiveError(msg) from error
    rust_info = data.get("pkg", {}).get("rust", {})
    version = str(rust_info.get("version", "")).split(" ", 1)[0]
    release_date = data.get("date") or rust_info.get("date")
    if not version or not release_date:
        msg = "Rust's stable channel manifest is missing its version or release date."
        raise RustLiveError(msg)
    try:
        released = date.fromisoformat(str(release_date))
    except ValueError as error:
        msg = "Rust's stable channel manifest contains an invalid release date."
        raise RustLiveError(msg) from error

    targets = data.get("pkg", {}).get("rust", {}).get("target", {})
    host_links: list[tuple[str, str]] = []
    for target, details in targets.items():
        if not isinstance(details, dict) or not details.get("available"):
            continue
        url = details.get("url")
        if url and ("x86_64-unknown-linux-gnu" in target or "aarch64-apple-darwin" in target or "x86_64-pc-windows-msvc" in target):
            host_links.append((target, str(url)))
    return RustRelease(version, released, tuple(host_links))


async def release_notes_url(_session: aiohttp.ClientSession, version: str) -> str | None:
    normalized = version.removeprefix("v")
    return f"https://blog.rust-lang.org/releases/{quote(normalized, safe='.')}/"


async def release_notes(session: aiohttp.ClientSession, version: str) -> tuple[str, str] | None:
    url = await release_notes_url(session, version)
    if url is None:
        return None
    source = await get_text(session, url)
    page = soup_of(source)
    article = page.select_one("article, .blog-post, main") or page
    paragraphs = [" ".join(node.get_text(" ", strip=True).split()) for node in article.select("h2, h3, p, li")]
    excerpt = "\n".join(line for line in paragraphs if line)
    return url, excerpt[:5000]


async def search_keyword(session: aiohttp.ClientSession, query: str) -> tuple[str, str, str] | None:
    url = "https://doc.rust-lang.org/reference/keywords.html"
    source = await get_text(session, url)
    page = soup_of(source)
    normalized = query.strip().strip("`")
    candidates: dict[str, tuple[str, str]] = {}
    for code in page.select("code"):
        word = code.get_text(" ", strip=True).strip("`")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", word):
            continue
        parent = code.find_parent(["li", "td", "p", "dd"])
        text = " ".join(parent.get_text(" ", strip=True).split()) if parent is not None else word
        heading = code.find_parent(id=True)
        fragment = str(heading.get("id")) if heading is not None else ""
        candidates.setdefault(word, (text, fragment))
    if not candidates:
        return None
    best_candidate = await asyncio.to_thread(process.extractOne, normalized, list(candidates), scorer=fuzz.WRatio)
    if best_candidate is None or best_candidate[1] < MIN_KEYWORD_MATCH:
        return None
    keyword = best_candidate[0]
    description, fragment = candidates[keyword]
    return (
        keyword,
        description,
        f"{url}#{quote(fragment, safe='-')}" if fragment else url,
    )


def next_release_date(released: date, *, today: date | None = None) -> date:
    current = today or datetime.now(UTC).date()
    upcoming = released
    while upcoming <= current:
        upcoming += timedelta(days=42)
    return upcoming
