#!/usr/bin/env bash

set -Eeuo pipefail

cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")"

ENTRY="${ENTRY:-main.py}"
PYTHON_VERSION="${PYTHON_VERSION:-3.15.2}"

PY_FLAGS=(-O -X faulthandler)

command -v uv >/dev/null 2>&1 || { echo "[start] error: uv not found in PATH" >&2; exit 1; }
[[ -f "$ENTRY" ]] || { echo "[start] error: entry file '$ENTRY' not found" >&2; exit 1; }

export PYTHON_JIT="${PYTHON_JIT:-1}"
export PYTHONUNBUFFERED="${PYTHONUNBUFFERED:-1}"

exec uv run --python "$PYTHON_VERSION" --frozen --all-extras \
    python "${PY_FLAGS[@]}" "$ENTRY" "$@"
