# bump_version.py

from __future__ import annotations

import re
import subprocess
import sys

from version_manager import VersionManager

CONVENTIONAL_COMMIT = re.compile(r"^(?P<type>[a-z]+)(?:\([^\n)]*\))?(?P<breaking>!)?: .+")
BOT_MARKERS = ("[bot]", "bot@", "noreply+bot")


def git(*args: str) -> str:
    return subprocess.check_output(("git", *args), text=True).strip()  # noqa: S603, S607


def is_bot_commit(author_name: str, author_email: str) -> bool:
    identity = f"{author_name} {author_email}".lower()
    return any(marker in identity for marker in BOT_MARKERS)


def bump_for(message: str) -> str | None:
    lines = message.strip().splitlines()
    if not lines:
        return None

    commit_match = CONVENTIONAL_COMMIT.match(lines[0])
    if commit_match is None:
        return None

    if commit_match["breaking"] or "BREAKING CHANGE:" in message:
        return "major"
    if commit_match["type"] == "feat":
        return "minor"
    if commit_match["type"] in {"fix", "perf"}:
        return "patch"
    return None


def main() -> int:
    message = git("show", "-s", "--format=%B", "HEAD")
    author_name = git("show", "-s", "--format=%an", "HEAD")
    author_email = git("show", "-s", "--format=%ae", "HEAD")

    if is_bot_commit(author_name, author_email):
        print(f"Skipping bot commit by {author_name} <{author_email}>.")  # noqa: T201
        return 0

    bump = bump_for(message)
    if bump is None:
        print("No version increment required for this commit message.")  # noqa: T201
        return 0

    manager = VersionManager()
    before = manager.get_version()
    getattr(manager, f"increment_{bump}")()
    print(f"{bump.title()} version bump: {before} -> {manager.get_version()}")  # noqa: T201
    return 0


if __name__ == "__main__":
    sys.exit(main())
