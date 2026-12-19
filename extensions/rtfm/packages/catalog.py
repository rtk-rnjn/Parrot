# extensions/rtfm/packages/catalog.py

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass
from urllib.parse import quote, urljoin

import aiohttp
from bs4 import BeautifulSoup

from .manager_docs import PackageManager
from .utils import Fetcher, RegistryError, SearchHit

REPOLOGY_API = "https://repology.org/api/v1/projects/"
REPOLOGY_WEB = "https://repology.org"
REPOLOGY_INTERVAL = 1.05
REPOLOGY_CACHE_TTL = 15 * 60
REPOLOGY_CACHE_MAX = 128
PACKAGE_SEARCH_LIMIT = 8
FINK_PDB = "https://pdb.finkproject.org/pdb/"

HTTP_NOT_FOUND = 404
HTTP_BAD_REQUEST = 400
MAX_PACKAGE_NAME_LENGTH = 100

# Each command searches a representative repository snapshot. Package data and
# names can differ by distribution release and configured local repositories.
REPOLOGY_SOURCES: dict[str, tuple[str, str]] = {
    "apt": ("debian_13", "Debian 13"),
    "dpkg": ("debian_13", "Debian 13"),
    "dnf": ("fedora_45", "Fedora 45"),
    "yum": ("centos_stream_8", "CentOS Stream 8 (legacy YUM era)"),
    "pacman": ("arch", "Arch Linux"),
    "pacman-msys2": ("msys2_ucrt64", "MSYS2 UCRT64 (Windows)"),
    "zypper": ("opensuse_tumbleweed", "openSUSE Tumbleweed"),
    "apk": ("alpine_3_23", "Alpine Linux 3.23"),
    "emerge": ("gentoo", "Gentoo"),
    "xbps": ("void_x86_64", "Void Linux x86_64"),
    "nix": ("nix_unstable", "Nixpkgs unstable"),
    "guix": ("gnuguix", "GNU Guix"),
    "pkg": ("freebsd", "FreeBSD"),
    "pkgtool": ("slackware64_current", "Slackware64 current"),
    "slackpkg": ("slackware64_current", "Slackware64 current"),
    "urpmi": ("mageia_10", "Mageia 10"),
    "eopkg": ("solus", "Solus"),
    "brew": ("homebrew", "Homebrew"),
    "port": ("macports", "MacPorts"),
    "choco": ("chocolatey", "Chocolatey"),
    "winget": ("winget", "Windows Package Manager"),
    "scoop": ("scoop", "Scoop"),
    "pkgsrc": ("pkgsrc_current", "pkgsrc current"),
    "spack": ("spack", "Spack"),
}


@dataclass(frozen=True, slots=True)
class PackageCatalog:
    repo: str
    repo_label: str
    source_url: str
    hits: list[SearchHit]
    total: int


class PackageCatalogs:
    """Read-only package lookup using Repology and app-store search APIs."""

    def __init__(self, fetch: Fetcher) -> None:
        self.fetch = fetch
        self._cache: dict[tuple[str, str], tuple[float, PackageCatalog]] = {}
        self._request_lock = asyncio.Lock()
        self._last_request = 0.0

    async def search(
        self,
        manager: PackageManager,
        query: str,
        *,
        source_key: str | None = None,
    ) -> PackageCatalog:
        if manager.key == "flatpak":
            return await self._search_flathub(query)
        if manager.key == "snap":
            return await self._search_snap(query)
        if manager.key == "fink":
            return await self._search_fink(query)
        return await self._search_repology(manager, query, source_key=source_key)

    async def _search_fink(self, query: str) -> PackageCatalog:
        cleaned = self._validate_query(query)
        url = f"{FINK_PDB}search.php"
        html = await self.fetch.text(
            url,
            params={"summary": cleaned},
            source="Fink package database",
            missing=f"No Fink packages matched `{cleaned}`.",
            limit=2 * 1024 * 1024,
        )
        soup = BeautifulSoup(html, "html.parser")
        hits: list[SearchHit] = []
        for row in soup.select("tr.package"):
            link = row.find("a", href=True)
            if link is None:
                continue
            name_cell = row.select_one("td.packageName")
            name = name_cell.get_text(" ", strip=True) if name_cell else link.get_text(" ", strip=True)
            if not name:
                continue
            cells = row.find_all("td", recursive=False)
            version = cells[2].get_text(" ", strip=True) if len(cells) > 2 else None  # noqa: PLR2004
            if version == "":
                version = None
            package_url = urljoin(FINK_PDB, str(link["href"]))
            hits.append(SearchHit(name, version, None, package_url))

        source_url = f"{url}?summary={quote(cleaned, safe='')}"
        return PackageCatalog(
            "fink",
            "Fink package database",
            source_url,
            hits[:PACKAGE_SEARCH_LIMIT],
            len(hits),
        )

    async def _search_repology(
        self,
        manager: PackageManager,
        query: str,
        *,
        source_key: str | None = None,
    ) -> PackageCatalog:
        source = REPOLOGY_SOURCES.get(source_key or manager.key)
        if source is None:
            msg = f"Remote package search is not configured for {manager.label} yet. See [its official docs]({manager.docs_url})."
            raise RegistryError(msg)

        repo, repo_label = source
        cleaned = " ".join(query.split())
        if not cleaned or len(cleaned) > MAX_PACKAGE_NAME_LENGTH:
            msg = f"The package name must be between 1 and {MAX_PACKAGE_NAME_LENGTH} characters."
            raise RegistryError(msg)

        cache_key = (repo, cleaned.casefold())
        cached = self._cache.get(cache_key)
        if cached and time.monotonic() - cached[0] < REPOLOGY_CACHE_TTL:
            return cached[1]

        await self._throttle()
        payload = await self.fetch.json(
            REPOLOGY_API,
            params={"search": cleaned, "inrepo": repo},
            source="Repology",
            missing=f"No packages matched `{cleaned}` in {repo_label}.",
            limit=2 * 1024 * 1024,
        )
        catalog = self._parse(payload, repo, repo_label, cleaned)
        self._cache[cache_key] = (time.monotonic(), catalog)
        if len(self._cache) > REPOLOGY_CACHE_MAX:
            oldest = min(self._cache, key=lambda key: self._cache[key][0])
            del self._cache[oldest]
        return catalog

    async def _search_flathub(self, query: str) -> PackageCatalog:
        cleaned = self._validate_query(query)
        try:
            async with self.fetch.session.post(
                "https://flathub.org/api/v2/search",
                json={"query": cleaned, "filters": []},
                headers={"Accept": "application/json"},
                timeout=aiohttp.ClientTimeout(total=15),
            ) as response:
                if response.status == HTTP_NOT_FOUND:
                    msg = f"No Flathub apps matched `{cleaned}`."
                    raise RegistryError(msg)
                if response.status >= HTTP_BAD_REQUEST:
                    msg = f"Flathub returned an error ({response.status})."
                    raise RegistryError(msg)
                raw = await response.content.read(2 * 1024 * 1024 + 1)
                if len(raw) > 2 * 1024 * 1024:
                    msg = "Flathub returned too much search data to process."
                    raise RegistryError(msg)
        except RegistryError:
            raise
        except (TimeoutError, aiohttp.ClientError) as error:
            msg = "Could not reach Flathub right now. Try again in a moment."
            raise RegistryError(msg) from error

        try:
            payload = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            msg = "Flathub sent a response that could not be read."
            raise RegistryError(msg) from error

        records = payload.get("hits", []) if isinstance(payload, dict) else payload
        hits: list[SearchHit] = []
        if isinstance(records, list):
            for record in records:
                if not isinstance(record, dict):
                    continue
                app_id = str(record.get("app_id") or record.get("id") or "")
                name = str(record.get("name") or app_id)
                if not app_id and not name:
                    continue
                summary = record.get("summary") or record.get("description")
                key = app_id or name
                hits.append(
                    SearchHit(
                        key,
                        None,
                        str(summary) if summary else None,
                        f"https://flathub.org/apps/{quote(key, safe='')}",
                    )
                )

        return PackageCatalog(
            "flathub",
            "Flathub",
            "https://flathub.org",
            hits[:PACKAGE_SEARCH_LIMIT],
            len(hits),
        )

    async def _search_snap(self, query: str) -> PackageCatalog:
        cleaned = self._validate_query(query)
        payload = await self.fetch.json(
            "https://api.snapcraft.io/v2/snaps/find",
            params={"q": cleaned},
            headers={"Snap-Device-Series": "16", "Accept": "application/json"},
            source="Snap Store",
            missing=f"No snaps matched `{cleaned}`.",
            limit=2 * 1024 * 1024,
        )
        records = payload.get("result", []) if isinstance(payload, dict) else []
        hits: list[SearchHit] = []
        if isinstance(records, list):
            for record in records:
                snap = record.get("snap", record) if isinstance(record, dict) else None
                if not isinstance(snap, dict):
                    continue
                name = str(snap.get("name") or "")
                if not name:
                    continue
                version = snap.get("version")
                summary = snap.get("summary")
                hits.append(
                    SearchHit(
                        name,
                        str(version) if version else None,
                        str(summary) if summary else None,
                        f"https://snapcraft.io/{quote(name, safe='')}",
                    )
                )

        return PackageCatalog(
            "snapcraft",
            "Snap Store",
            "https://snapcraft.io/store",
            hits[:PACKAGE_SEARCH_LIMIT],
            len(hits),
        )

    @staticmethod
    def _validate_query(query: str) -> str:
        cleaned = " ".join(query.split())
        if not cleaned or len(cleaned) > MAX_PACKAGE_NAME_LENGTH:
            msg = f"The package name must be between 1 and {MAX_PACKAGE_NAME_LENGTH} characters."
            raise RegistryError(msg)
        return cleaned

    async def _throttle(self) -> None:
        async with self._request_lock:
            remaining = REPOLOGY_INTERVAL - (time.monotonic() - self._last_request)
            if remaining > 0:
                await asyncio.sleep(remaining)
            self._last_request = time.monotonic()

    @staticmethod
    def _parse(payload: object, repo: str, repo_label: str, query: str) -> PackageCatalog:
        projects = payload if isinstance(payload, dict) else {}
        found: list[tuple[int, str, SearchHit]] = []
        needle = query.casefold()

        for project, packages in projects.items():
            if not isinstance(project, str):
                continue
            records = packages if isinstance(packages, list) else [packages]
            record = next(
                (item for item in records if isinstance(item, dict) and item.get("repo") == repo),
                None,
            )
            if record is None:
                continue

            name = str(record.get("binname") or record.get("visiblename") or project)
            visible = str(record.get("visiblename") or name)
            summary = record.get("summary")
            version = str(record.get("version") or "unknown")
            haystack = f"{name} {visible} {project}".casefold()
            if needle not in haystack:
                continue

            rank = 0 if needle == name.casefold() or needle == project.casefold() else 1 if name.casefold().startswith(needle) else 2
            url = f"{REPOLOGY_WEB}/project/{quote(project, safe='')}/versions"
            hit = SearchHit(
                name,
                version,
                str(summary) if summary else None,
                url,
                detail=repo_label,
            )
            found.append((rank, name.casefold(), hit))

        found.sort(key=lambda entry: (entry[0], entry[1]))
        hits = [entry[2] for entry in found[:PACKAGE_SEARCH_LIMIT]]
        return PackageCatalog(
            repo,
            repo_label,
            f"{REPOLOGY_WEB}/repository/{quote(repo, safe='')}",
            hits,
            len(found),
        )
