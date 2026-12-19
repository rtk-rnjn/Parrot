# extensions/rtfm/packages/manager_docs.py

from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass

from .utils import Fetcher, RegistryError

TLDR_RAW = "https://raw.githubusercontent.com/tldr-pages/tldr/main/pages/{path}.md"
TLDR_WEB = "https://github.com/tldr-pages/tldr/blob/main/pages/{path}.md"
TLDR_CACHE_TTL = 60 * 60
TLDR_CACHE_MAX = 96
MAX_EXAMPLES = 5


@dataclass(frozen=True, slots=True)
class PackageManager:
    key: str
    label: str
    platforms: str
    summary: str
    docs_url: str
    aliases: tuple[str, ...]
    tldr_pages: tuple[str, ...]


MANAGERS = (
    PackageManager(
        "apt",
        "APT",
        "Debian, Ubuntu, and derivatives",
        "High-level package manager for Debian packages and repositories.",
        "https://manpages.debian.org/trixie/apt/apt.8.en.html",
        ("apt-get", "apt-cache"),
        ("linux/apt", "linux/apt-get", "linux/apt-cache"),
    ),
    PackageManager(
        "dpkg",
        "dpkg",
        "Debian, Ubuntu, and derivatives",
        "Low-level tool for installing, inspecting, and managing local .deb packages.",
        "https://manpages.debian.org/trixie/dpkg/dpkg.1.en.html",
        (),
        ("linux/dpkg",),
    ),
    PackageManager(
        "dnf",
        "DNF",
        "Fedora and other RPM-based distributions",
        "RPM package manager used by Fedora; it replaced YUM on current Fedora releases.",
        "https://dnf.readthedocs.io/en/latest/",
        ("dnf5",),
        ("linux/dnf", "linux/dnf5"),
    ),
    PackageManager(
        "yum",
        "YUM",
        "Older RHEL, CentOS, and related RPM-based systems",
        "Legacy RPM package manager; on current Fedora and RHEL systems, use DNF.",
        "https://access.redhat.com/documentation/en-us/red_hat_enterprise_linux/7/html/system_administrators_guide/ch-yum",
        (),
        ("linux/yum",),
    ),
    PackageManager(
        "pacman",
        "pacman",
        "Arch Linux and derivatives; MSYS2 on Windows",
        "Package manager for Arch repositories, including package database synchronization and upgrades.",
        "https://man.archlinux.org/man/pacman.8",
        ("pacman-msys2", "pacman-windows", "msys2"),
        ("linux/pacman", "windows/pacman"),
    ),
    PackageManager(
        "zypper",
        "Zypper",
        "openSUSE and SUSE Linux Enterprise",
        "Command-line interface for managing software repositories and packages with libzypp.",
        "https://en.opensuse.org/SDB:Zypper_manual",
        (),
        ("linux/zypper",),
    ),
    PackageManager(
        "apk",
        "apk",
        "Alpine Linux",
        "Alpine Linux package manager for the APK package format and repositories.",
        "https://wiki.alpinelinux.org/wiki/Alpine_Package_Keepers",
        (),
        ("linux/apk",),
    ),
    PackageManager(
        "emerge",
        "Portage / emerge",
        "Gentoo Linux",
        "Portage's command-line frontend for installing and managing Gentoo packages, usually built from source.",
        "https://wiki.gentoo.org/wiki/Emerge",
        ("portage",),
        ("linux/emerge",),
    ),
    PackageManager(
        "xbps",
        "XBPS",
        "Void Linux",
        "Void Linux's binary package system; common commands include xbps-install, xbps-query, and xbps-remove.",
        "https://docs.voidlinux.org/xbps/",
        ("xbps-install", "xbps-query", "xbps-remove"),
        ("linux/xbps-install", "linux/xbps-query", "linux/xbps-remove"),
    ),
    PackageManager(
        "nix",
        "Nix",
        "NixOS, Linux, and macOS",
        "Reproducible package manager and build system with declarative environments.",
        "https://nix.dev/manual/nix/latest/command-ref/new-cli/nix",
        (),
        ("common/nix", "linux/nix", "osx/nix"),
    ),
    PackageManager(
        "guix",
        "GNU Guix",
        "GNU Guix System and other GNU/Linux systems",
        "Functional package manager and system distribution with declarative, reproducible profiles.",
        "https://guix.gnu.org/manual/en/html_node/Invoking-guix-package.html",
        ("guix-package",),
        ("common/guix", "linux/guix"),
    ),
    PackageManager(
        "pkg",
        "pkg",
        "FreeBSD",
        "FreeBSD's binary package manager for installing and managing software packages.",
        "https://man.freebsd.org/cgi/man.cgi?query=pkg&sektion=8",
        (),
        ("freebsd/pkg", "common/pkg"),
    ),
    PackageManager(
        "pkgtool",
        "pkgtool",
        "Slackware Linux",
        "Slackware's menu-driven tool for managing installed packages and package sets.",
        "https://docs.slackware.com/slackware:package_management",
        (),
        ("linux/pkgtool",),
    ),
    PackageManager(
        "slackpkg",
        "slackpkg",
        "Slackware Linux",
        "Official tool for synchronizing Slackware package mirrors and installing or upgrading packages.",
        "https://slackpkg.org/documentation.html",
        (),
        ("linux/slackpkg",),
    ),
    PackageManager(
        "urpmi",
        "urpmi",
        "Mageia Linux",
        "Mageia command-line package management tools for installing and updating RPM packages.",
        "https://wiki.mageia.org/en/URPMI",
        (),
        ("linux/urpmi",),
    ),
    PackageManager(
        "eopkg",
        "eopkg",
        "Solus",
        "Solus command-line package manager for installing, updating, and querying packages.",
        "https://help.getsol.us/docs/user/software/",
        (),
        ("linux/eopkg",),
    ),
    PackageManager(
        "brew",
        "Homebrew",
        "macOS and Linux",
        "Portable package manager for command-line tools and desktop applications (formulae and casks).",
        "https://docs.brew.sh/Manpage",
        ("homebrew",),
        ("common/brew", "osx/brew", "linux/brew"),
    ),
    PackageManager(
        "port",
        "MacPorts",
        "macOS",
        "Package management system that installs open-source software through ports and variants.",
        "https://guide.macports.org/",
        ("macports",),
        ("common/port", "osx/port"),
    ),
    PackageManager(
        "fink",
        "Fink",
        "macOS",
        "Project that brings Unix software to macOS using Debian package management and source builds.",
        "https://www.finkproject.org/doc/",
        (),
        ("common/fink", "osx/fink"),
    ),
    PackageManager(
        "choco",
        "Chocolatey",
        "Windows",
        "Windows package manager for installing and maintaining software from community and organization sources.",
        "https://docs.chocolatey.org/en-us/choco/",
        ("chocolatey",),
        ("windows/choco",),
    ),
    PackageManager(
        "winget",
        "Windows Package Manager",
        "Windows",
        "Microsoft's command-line package manager for finding, installing, upgrading, and removing apps.",
        "https://learn.microsoft.com/windows/package-manager/winget/",
        ("windows-package-manager",),
        ("windows/winget",),
    ),
    PackageManager(
        "scoop",
        "Scoop",
        "Windows",
        "Command-line installer for Windows tools and applications, organized into searchable buckets.",
        "https://github.com/ScoopInstaller/Scoop/wiki",
        (),
        ("windows/scoop",),
    ),
    PackageManager(
        "flatpak",
        "Flatpak",
        "Linux desktop distributions",
        "Distribution-independent framework for building, distributing, and running desktop applications in sandboxes.",
        "https://docs.flatpak.org/en/latest/using-flatpak.html",
        (),
        ("linux/flatpak", "common/flatpak"),
    ),
    PackageManager(
        "snap",
        "Snap",
        "Linux distributions and other supported systems",
        "Package format and service for distributing applications with bundled dependencies and confinement.",
        "https://snapcraft.io/docs",
        (),
        ("linux/snap", "common/snap"),
    ),
    PackageManager(
        "pkgsrc",
        "pkgsrc",
        "NetBSD, macOS, Linux, and other Unix-like systems",
        "Portable package management framework maintained by the NetBSD project.",
        "https://www.pkgsrc.org/",
        ("pkgin",),
        ("common/pkgin", "netbsd/pkgin", "netbsd/pkg_add", "netbsd/pkg_info"),
    ),
    PackageManager(
        "spack",
        "Spack",
        "Linux, macOS, and HPC systems",
        "Package manager for scientific software and high-performance computing environments.",
        "https://spack.readthedocs.io/en/latest/",
        (),
        ("linux/spack", "common/spack"),
    ),
)

MANAGER_NAMES = ", ".join(f"`{manager.key}`" for manager in MANAGERS)
_MANAGER_LOOKUP = {alias.casefold(): manager for manager in MANAGERS for alias in (manager.key, manager.label, *manager.aliases)}
_BULLET = re.compile(r"(?m)^- (.+?)\s*$")
_COMMAND_LINE = re.compile(r"(?m)^\s*`([^`\n]+)`\s*$")
_SPACE = re.compile(r"\s+")


@dataclass(frozen=True, slots=True)
class TldrExample:
    title: str
    commands: tuple[str, ...]
    path: str


def resolve_manager(query: str) -> PackageManager:
    cleaned = _SPACE.sub(" ", query.strip()).casefold()
    manager = _MANAGER_LOOKUP.get(cleaned)
    if manager is None:
        msg = f"Unknown package manager `{cleaned.replace('`', '')}`. Choose one of: {MANAGER_NAMES}."
        raise RegistryError(msg)
    return manager


def parse_tldr_page(markdown: str, path: str) -> tuple[str | None, list[TldrExample]]:
    lines = markdown.splitlines()
    summary = next((line[2:].strip() for line in lines if line.startswith("> ")), None)
    starts = [match.start() for match in _BULLET.finditer(markdown)]
    examples: list[TldrExample] = []
    for index, start in enumerate(starts):
        end = starts[index + 1] if index + 1 < len(starts) else len(markdown)
        block = markdown[start:end].strip()
        title_match = _BULLET.match(block)
        if title_match is None:
            continue
        commands = tuple(dict.fromkeys(_COMMAND_LINE.findall(block)))
        if commands:
            examples.append(TldrExample(title_match.group(1).rstrip(":"), commands, path))
    return summary, examples


class ManagerDocs:
    def __init__(self, fetch: Fetcher) -> None:
        self.fetch = fetch
        self._cache: dict[str, tuple[float, str]] = {}

    async def page(self, path: str) -> str:
        cached = self._cache.get(path)
        if cached and time.monotonic() - cached[0] < TLDR_CACHE_TTL:
            return cached[1]

        markdown = await self.fetch.text(
            TLDR_RAW.format(path=path),
            source="tldr pages",
            missing=f"No tldr command page exists for `{path.rsplit('/', 1)[-1]}`.",
        )
        self._cache[path] = (time.monotonic(), markdown)
        if len(self._cache) > TLDR_CACHE_MAX:
            oldest = min(self._cache, key=lambda key: self._cache[key][0])
            del self._cache[oldest]
        return markdown

    async def search(self, manager: PackageManager, query: str) -> tuple[str, list[TldrExample]]:
        words = [word.casefold() for word in re.findall(r"[\w+-]+", query) if word]
        responses = await asyncio.gather(
            *(self._page_or_none(path) for path in manager.tldr_pages),
        )
        pages: list[tuple[str, list[TldrExample]]] = []
        for path, markdown in zip(manager.tldr_pages, responses, strict=True):
            if markdown is None:
                continue
            summary, examples = parse_tldr_page(markdown, path)
            if examples:
                pages.append((summary or manager.summary, examples))

        if not pages:
            msg = f"No tldr command reference is available for {manager.label}. See [the official documentation]({manager.docs_url})."
            raise RegistryError(msg)

        def score(example: TldrExample) -> int:
            content = f"{example.title} {' '.join(example.commands)} {example.path}".casefold()
            return sum(2 if word in example.title.casefold() else 1 for word in words if word in content)

        all_examples = [example for _, examples in pages for example in examples]
        ranked = sorted(
            ((score(example), index, example) for index, example in enumerate(all_examples)),
            key=lambda item: (-item[0], item[1]),
        )
        matched = [example for points, _, example in ranked if points > 0][:MAX_EXAMPLES]
        if not matched:
            msg = f"No tldr examples for {manager.label} matched `{query}`. See [the official documentation]({manager.docs_url})."
            raise RegistryError(msg)

        summary = next(
            (summary for summary, examples in pages if any(example in examples for example in matched)),
            manager.summary,
        )
        return summary, matched

    async def _page_or_none(self, path: str) -> str | None:
        try:
            return await self.page(path)
        except RegistryError:
            return None
