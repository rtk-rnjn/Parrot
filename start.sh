#!/usr/bin/env bash

set -Eeuo pipefail

cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")"

ENTRY="${ENTRY:-main.py}"
PYTHON_VERSION="${PYTHON_VERSION:-3.15.2}"

PY_FLAGS=(-O -X faulthandler)

if ! command -v uv >/dev/null 2>&1; then
    command -v curl >/dev/null 2>&1 || { 
        echo "[start] error: curl is required to install uv" >&2; 
        exit 1;
    }

    echo "[start] uv not found; installing it..."
    curl -LsSf https://astral.sh/uv/install.sh | sh
    export PATH="${HOME}/.local/bin:${HOME}/.cargo/bin:${PATH}"
fi
[[ -f "$ENTRY" ]] || { echo "[start] error: entry file '$ENTRY' not found" >&2; exit 1; }

export PYTHON_JIT="${PYTHON_JIT:-1}"
export PYTHONUNBUFFERED="${PYTHONUNBUFFERED:-1}"

uv sync --locked --python "$PYTHON_VERSION" --all-extras

exec uv run --python "$PYTHON_VERSION" --frozen --all-extras \
    python "${PY_FLAGS[@]}" "$ENTRY" "$@"
