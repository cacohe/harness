#!/bin/sh
set -eu
cd -P "$(dirname "$0")/.."
if [ ! -x .venv/bin/harness ]; then
    echo "Set up this checkout with uv sync --locked before opening Harness." >&2
    exit 1
fi
exec .venv/bin/harness desktop
