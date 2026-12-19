#!/bin/bash
# Clear caches and generated content (dry run unless --apply). Runs as you, never with sudo.
#   ./clean.sh            list what could be cleared and how much
#   ./clean.sh --apply    choose items to clear, one confirmation each
set -euo pipefail

cd "$(dirname "$0")"

if ! py="$(command -v python3)"; then
    echo "python3 not found; install the Command Line Developer Tools (xcode-select --install)" >&2
    exit 1
fi

exec "$py" -m macdisk.clean "$@"
