# Versioning and CI

- Use Conventional Commit subjects: `type(scope): summary`.
- `feat` increments the minor version; `fix` and `perf` increment the patch version.
- Mark breaking changes with `!` in the subject or a `BREAKING CHANGE:` footer; they increment the major version.
- Other commit types do not increment the version unless they contain a breaking change.
- CI determines the bump from the commit message and updates `version.json` through `version_manager.py` using `.github/scripts/bump_version.py`.
- Commits authored by bots do not increment the version.
- Keep version reads and writes routed through `VersionManager`; do not edit the numeric version fields directly.
