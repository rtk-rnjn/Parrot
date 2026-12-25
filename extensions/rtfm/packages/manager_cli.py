# extensions/rtfm/packages/manager_cli.py

from __future__ import annotations

import shlex

from .utils import RegistryError

MAX_PACKAGE_NAME_LENGTH = 100


class MutationAttemptError(RegistryError):
    def __init__(self, operation: str) -> None:
        self.operation = operation
        super().__init__(operation)


MutationAttempt = MutationAttemptError


_PREFIXES: dict[str, frozenset[str]] = {
    "apt": frozenset({"apt", "apt-cache", "apt-get"}),
    "dpkg": frozenset({"dpkg", "dpkg-query"}),
    "dnf": frozenset({"dnf", "dnf5"}),
    "yum": frozenset({"yum"}),
    "pacman": frozenset({"pacman"}),
    "zypper": frozenset({"zypper"}),
    "apk": frozenset({"apk"}),
    "emerge": frozenset({"emerge"}),
    "xbps": frozenset({"xbps", "xbps-query"}),
    "nix": frozenset({"nix"}),
    "guix": frozenset({"guix", "guix-package"}),
    "pkg": frozenset({"pkg"}),
    "pkgtool": frozenset({"pkgtool"}),
    "slackpkg": frozenset({"slackpkg"}),
    "urpmi": frozenset({"urpmi", "urpmq"}),
    "eopkg": frozenset({"eopkg"}),
    "brew": frozenset({"brew"}),
    "port": frozenset({"port"}),
    "fink": frozenset({"fink"}),
    "choco": frozenset({"choco"}),
    "winget": frozenset({"winget"}),
    "scoop": frozenset({"scoop"}),
    "pkgsrc": frozenset({"pkgin", "pkgsrc"}),
    "spack": frozenset({"spack"}),
    "flatpak": frozenset({"flatpak"}),
    "snap": frozenset({"snap"}),
}

_SEARCH = frozenset({"search", "find", "apropos", "se", "list", "--search"})
_INFO = frozenset({"info", "show", "describe", "desc", "details", "if"})
_SEARCH_FLAGS: dict[str, frozenset[str]] = {
    "apt": frozenset({"--search"}),
    "dpkg": frozenset({"search", "find"}),
    "dnf": frozenset({"-s", "--search"}),
    "yum": frozenset({"-s", "--search"}),
    "pacman": frozenset({"-ss"}),
    "zypper": frozenset({"se", "-s", "--search"}),
    "apk": frozenset({"search", "-s"}),
    "emerge": frozenset({"-s", "--search"}),
    "xbps": frozenset({"-rs", "-r"}),
    "nix": frozenset({"search"}),
    "guix": frozenset({"search"}),
    "pkg": frozenset({"search"}),
    "pkgtool": frozenset({"search"}),
    "slackpkg": frozenset({"search"}),
    "urpmi": frozenset({"search", "--fuzzy", "-f"}),
    "eopkg": frozenset({"search", "-s"}),
    "brew": frozenset({"search"}),
    "port": frozenset({"search"}),
    "fink": frozenset({"apropos", "search"}),
    "choco": frozenset({"search", "list"}),
    "winget": frozenset({"search"}),
    "scoop": frozenset({"search"}),
    "pkgsrc": frozenset({"search", "-s"}),
    "spack": frozenset({"find", "list", "search"}),
    "flatpak": frozenset({"search"}),
    "snap": frozenset({"find", "search"}),
}
_INFO_FLAGS: dict[str, frozenset[str]] = {
    "apt": frozenset({"show", "-i", "--info", "policy"}),
    "dnf": frozenset({"info"}),
    "yum": frozenset({"info"}),
    "pacman": frozenset({"-si"}),
    "zypper": frozenset({"if", "info"}),
    "apk": frozenset({"info", "-i"}),
    "emerge": frozenset({"--info", "-pv"}),
    "xbps": frozenset({"-s"}),
    "nix": frozenset({"path-info"}),
    "guix": frozenset({"show"}),
    "pkg": frozenset({"info"}),
    "pkgtool": frozenset({"info"}),
    "slackpkg": frozenset({"info"}),
    "eopkg": frozenset({"info"}),
    "brew": frozenset({"info"}),
    "port": frozenset({"info"}),
    "fink": frozenset({"info", "dumpinfo"}),
    "choco": frozenset({"info"}),
    "winget": frozenset({"show"}),
    "scoop": frozenset({"info"}),
    "pkgsrc": frozenset({"info"}),
    "spack": frozenset({"info"}),
    "flatpak": frozenset({"info"}),
    "snap": frozenset({"info"}),
}
_MUTATING_OPERATIONS = frozenset(
    {
        "add",
        "autoremove",
        "build",
        "clean",
        "configure",
        "delete",
        "dist-upgrade",
        "downgrade",
        "fetch",
        "full-upgrade",
        "install",
        "purge",
        "refresh",
        "reinstall",
        "remove",
        "selfupdate",
        "sync",
        "uninstall",
        "update",
        "upgrade",
    }
)
_MUTATING_BINARIES: dict[str, frozenset[str]] = {
    "xbps": frozenset({"xbps-install", "xbps-remove"}),
    "pkgsrc": frozenset({"pkg_add", "pkg_delete"}),
}
_GLOBAL_FLAGS = frozenset({"-y", "--yes", "--assumeyes", "-q", "--quiet", "--non-interactive"})
_MUTATING_FLAGS = frozenset(
    {
        "--install",
        "--remove",
        "--purge",
        "--upgrade",
        "--update",
        "--configure",
        "--reinstall",
        "--autoremove",
    }
)
_LOCAL_DB_OPTIONS = frozenset({"-qs", "-qi", "-q", "--installed", "--upgradable"})


def _tokenize_command(manager: str, raw_command: str) -> list[str]:
    try:
        parts = shlex.split(raw_command)
    except ValueError as error:
        msg = "Could not parse that package manager command. Put names with spaces in quotes."
        raise RegistryError(msg) from error

    while parts and parts[0].casefold() in {"sudo", "doas"}:
        parts.pop(0)
    while parts and parts[0].casefold() in _GLOBAL_FLAGS:
        parts.pop(0)
    if parts and parts[0].casefold() in _MUTATING_BINARIES.get(manager, frozenset()):
        raise MutationAttempt(parts[0].casefold())
    if parts and parts[0].casefold() in _PREFIXES.get(manager, frozenset()):
        parts.pop(0)
    if not parts:
        msg = "Add a search or info operation and package name, for example `pm exec apt search ripgrep`."
        raise RegistryError(msg)
    return parts


def _pacman_mutation_action(operation_token: str) -> str | None:
    if not operation_token.startswith(("-s", "-r", "-u")) or operation_token in {"-ss", "-si"}:
        return None
    if "u" in operation_token:
        return "upgrade"
    if "y" in operation_token:
        return "update"
    if operation_token.startswith("-r"):
        return "remove"
    return "install"


def _resolve_operation(manager: str, operation_token: str) -> str:
    if operation_token in _MUTATING_OPERATIONS or operation_token in _MUTATING_FLAGS:
        raise MutationAttempt(operation_token.removeprefix("--"))
    if manager == "pacman" and (action := _pacman_mutation_action(operation_token)):
        raise MutationAttempt(action)
    if operation_token in _SEARCH or operation_token in _SEARCH_FLAGS.get(manager, frozenset()):
        return "search"
    if operation_token in _INFO or operation_token in _INFO_FLAGS.get(manager, frozenset()):
        return "info"
    if operation_token in _LOCAL_DB_OPTIONS:
        msg = "That option reads a local package database. `pm exec` searches remote catalogs and cannot inspect an installed system."
        raise RegistryError(msg)
    msg = f"`{operation_token}` is not emulated. Use a manager's `search` or `info` command."
    raise RegistryError(msg)


def _extract_query(manager: str, parts: list[str]) -> str:
    # Some managers wrap the operation in a binary name (for example
    # `xbps-query -Rs ripgrep`); after dropping that prefix, the flag above is
    # the operation and the remaining arguments are the package query.
    query_parts = [part for part in parts if not part.startswith("-")]
    if manager == "nix":
        if query_parts and query_parts[0] == "nixpkgs":
            query_parts.pop(0)
        if query_parts and query_parts[0].startswith("nixpkgs#"):
            query_parts[0] = query_parts[0].removeprefix("nixpkgs#")
    query = " ".join(query_parts).strip()
    if not query:
        msg = "Add a package name to search for, for example `pm exec apt search ripgrep`."
        raise RegistryError(msg)
    if len(query) > MAX_PACKAGE_NAME_LENGTH:
        msg = f"The package name must be between 1 and {MAX_PACKAGE_NAME_LENGTH} characters."
        raise RegistryError(msg)
    return query


def parse_manager_command(manager: str, raw_command: str) -> tuple[str, str]:
    """Translate common read-only manager CLI forms into a catalog operation."""
    parts = _tokenize_command(manager, raw_command)
    operation = _resolve_operation(manager, parts.pop(0).casefold())
    query = _extract_query(manager, parts)
    return operation, query
