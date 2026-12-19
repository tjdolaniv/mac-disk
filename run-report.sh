#!/bin/bash
# Run the Mac storage report as root, from this folder, whatever the current directory.
#   ./run-report.sh                 disk scan with --read-settings
#   ./run-report.sh --by-origin     extra flags are passed through
#   ./run-report.sh --memory        memory report instead (no --read-settings)
set -euo pipefail

cd "$(dirname "$0")"

if ! py="$(command -v python3)"; then
    echo "python3 not found; install the Command Line Developer Tools (xcode-select --install)" >&2
    exit 1
fi

args=("$@")
case " $* " in
    *" --memory "*) ;;
    *) args=(--read-settings "${args[@]+"${args[@]}"}") ;;
esac

exec sudo "$py" -m macdisk "${args[@]}"
