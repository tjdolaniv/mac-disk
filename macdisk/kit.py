"""A portable kit: everything needed to run the reports on another Mac, copied
into a folder (for example on a USB key), with a script to double-click.

The kit holds the `macdisk` package, the docs and a run script. It needs
nothing installed beyond the Python that macOS provides. Reports are written
into `reports/` inside the kit folder, so they come back on the key.
"""
from __future__ import annotations

import os
import shutil
import stat
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
KIT_DIR = "mac-disk"
RUN_SCRIPT = "Run Mac Report.command"
HOWTO = "HOW TO RUN.txt"
DOCS = ("README.md", "METHODOLOGY.md", "LICENSE", "apple-figures.example.json")

RUN_SCRIPT_TEXT = r'''#!/bin/bash
# Mac storage and memory report. Double-click this file in Finder (or run
# `bash "Run Mac Report.command"`). It only reads; it never deletes anything.
# Reports are written to the reports folder next to this file.
cd "$(dirname "$0")" || exit 1
export PYTHONDONTWRITEBYTECODE=1   # don't leave cache files on the key
DURATION="${DURATION:-90}"

finish() { echo; read -r -p "Press Return to close this window. " _; exit "${1:-0}"; }

if ! xcode-select -p >/dev/null 2>&1; then
  echo "This Mac doesn't have Python yet. macOS will offer to install the"
  echo "Command Line Developer Tools, which include it."
  xcode-select --install 2>/dev/null
  echo "When the install has finished, double-click this file again."
  finish 1
fi
PY="$(command -v python3 || echo /usr/bin/python3)"

cat <<'EOF'
Mac storage and memory report
-----------------------------
Before you start, in System Settings > Privacy & Security, give Terminal:
  - Full Disk Access (for complete disk numbers)
  - Accessibility (to read the Storage Settings figures)
then quit and reopen Terminal. Without them the report still runs, with gaps.

Your password is needed to include system folders and processes.
Press Ctrl+C at the password prompt to run without it.

EOF

if sudo -v; then SUDO=(sudo); else echo "Running without sudo."; SUDO=(); fi

echo
echo "Step 1 of 2: sampling memory for $DURATION seconds. Keep using the Mac as usual."
"${SUDO[@]}" "$PY" -m macdisk --memory --duration "$DURATION" --out reports || echo "The memory report failed."

echo
echo "Step 2 of 2: scanning the disk. This can take several minutes."
"${SUDO[@]}" "$PY" -m macdisk --read-settings --out reports || echo "The disk report failed."

echo
echo "Done. The reports, and a zip of each to share, are in the reports folder."
open reports 2>/dev/null
finish 0
'''

HOWTO_TEXT = """Mac storage and memory report
=============================

1. Plug this key into the Mac and open this folder in Finder.
2. Double-click "Run Mac Report.command".
   If macOS says it can't be opened, Control-click it, choose Open, then Open again.
   If Terminal asks to access files on a removable volume, allow it.
3. Follow the prompts. It samples memory for 90 seconds, then scans the disk
   (several minutes). Nothing is deleted or changed.
4. The reports are written to the "reports" folder on this key: one folder per
   run, each with a zip ready to share.

For complete numbers, first give Terminal Full Disk Access and Accessibility
in System Settings > Privacy & Security, then quit and reopen Terminal.

The first time Python runs on a new Mac, macOS offers to install the Command
Line Developer Tools. Accept, wait for it to finish, then double-click again.

See README.md for details and the privacy rules.
"""


def _ignore(_dir, names):
    return [n for n in names if n == "__pycache__" or n.endswith(".pyc")]


def make_kit(dest: Path) -> Path:
    """Copy the kit into dest/mac-disk and return that folder. dest must
    exist (so a mistyped /Volumes path doesn't create a folder on the
    startup disk). An existing kit is updated; its reports are kept."""
    dest = Path(dest)
    if not dest.is_dir():
        raise FileNotFoundError(f"destination folder not found: {dest}")
    folder = dest / KIT_DIR
    pkg = folder / "macdisk"
    pkg.mkdir(parents=True, exist_ok=True)
    sources = {p.name for p in (REPO / "macdisk").glob("*.py")}
    for old in pkg.glob("*.py"):
        if old.name not in sources:
            old.unlink()
    for name in sorted(sources):
        shutil.copyfile(REPO / "macdisk" / name, pkg / name)
    for d in DOCS:
        if (REPO / d).is_file():
            shutil.copyfile(REPO / d, folder / d)
    (folder / HOWTO).write_text(HOWTO_TEXT)
    script = folder / RUN_SCRIPT
    script.write_text(RUN_SCRIPT_TEXT)
    try:
        os.chmod(script, script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    except OSError:
        pass  # FAT/ExFAT keys mark every file executable anyway
    return folder
