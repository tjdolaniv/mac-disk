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
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

REPO = Path(__file__).resolve().parent.parent
KIT_DIR = "mac-disk"
RUN_SCRIPT = "Run Mac Report.command"
HOWTO = "HOW TO RUN.txt"
PY_ARCHIVE = "python.tar.gz"
DOCS = ("README.md", "METHODOLOGY.md", "LICENSE", "apple-figures.example.json")

RUN_SCRIPT_TEXT = r'''#!/bin/bash
# Mac storage and memory report. Double-click this file in Finder (or run
# `bash "Run Mac Report.command"`). It only reads; it never deletes anything.
# Reports are written to the reports folder next to this file.
cd "$(dirname "$0")" || exit 1
export PYTHONDONTWRITEBYTECODE=1   # don't leave cache files on the key
DURATION="${DURATION:-90}"

finish() { echo; read -r -p "Press Return to close this window. " _; exit "${1:-0}"; }

# Python: the portable one on this key if there is one (Apple Silicon only),
# otherwise the Mac's own, which comes with the Command Line Developer Tools.
# The portable one is unpacked into a temporary folder on this Mac and removed
# when the script ends.
PY=""
if [ -f python.tar.gz ]; then
  if [ "$(uname -m)" = arm64 ]; then
    PYTMP="$(mktemp -d "${TMPDIR:-/tmp}/mac-disk-python.XXXXXX")" || finish 1
    trap 'rm -rf "$PYTMP"' EXIT
    echo "Unpacking the portable Python..."
    if tar -xzf python.tar.gz -C "$PYTMP" && [ -x "$PYTMP/python/bin/python3" ]; then
      PY="$PYTMP/python/bin/python3"
    else
      echo "The portable Python couldn't be unpacked; trying this Mac's own."
    fi
  else
    echo "The Python on this key is for Apple Silicon Macs; this Mac has an Intel chip,"
    echo "so its own Python is used instead."
  fi
fi
if [ -z "$PY" ]; then
  if xcode-select -p >/dev/null 2>&1; then
    PY="$(command -v python3 || echo /usr/bin/python3)"
  else
    echo "This Mac doesn't have Python. Either:"
    echo "  - remake this key with a portable Python (macdisk --make-kit ... --python ...),"
    echo "    which works without internet on Apple Silicon Macs, or"
    echo "  - install the Command Line Developer Tools, which needs internet. macOS will"
    echo "    offer to install them now; when that has finished, double-click this again."
    xcode-select --install 2>/dev/null
    finish 1
  fi
fi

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
"${SUDO[@]}" "$PY" -B -m macdisk --memory --duration "$DURATION" --out reports || echo "The memory report failed."

echo
echo "Step 2 of 2: scanning the disk. This can take several minutes."
"${SUDO[@]}" "$PY" -B -m macdisk --read-settings --out reports || echo "The disk report failed."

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

If this folder has a "python.tar.gz", that Python is used on Apple Silicon
Macs, with no install and no internet needed. It is unpacked into a temporary
folder on the Mac while the report runs, and removed afterwards. Otherwise the Mac's own Python is
used; the first time it runs, macOS offers to install the Command Line
Developer Tools (this needs internet). Accept, wait for it to finish, then
double-click again.

See README.md for details and the privacy rules.
"""


def _safe_members(z: tarfile.TarFile, root: Path):
    """The archive's members, refusing any that would land outside root."""
    root = root.resolve()
    for m in z.getmembers():
        name = PurePosixPath(m.name)
        target = (root / m.name).resolve()
        if name.is_absolute() or ".." in name.parts or root not in (target, *target.parents):
            raise ValueError(f"unsafe path in archive: {m.name}")
        if m.issym() or m.islnk():
            base = (root / m.name).parent if m.issym() else root
            link = (base / m.linkname).resolve()
            if PurePosixPath(m.linkname).is_absolute() or root not in link.parents:
                raise ValueError(f"unsafe link in archive: {m.name}")
        elif not (m.isfile() or m.isdir()):
            raise ValueError(f"unsupported entry in archive: {m.name}")
        yield m


def _check_python_archive(archive: Path) -> None:
    """Refuse an archive that isn't a python-build-standalone build, or that
    would unpack anything outside its own folder."""
    try:
        with tarfile.open(archive, "r:*") as z:
            names = {m.name for m in _safe_members(z, Path(tempfile.gettempdir()) / "check")}
    except tarfile.TarError as err:
        raise ValueError(f"not a readable .tar.gz: {archive} ({err})") from None
    if "python/bin/python3" not in names or not any(n.startswith("python/lib/") for n in names):
        raise ValueError(f"not a portable Python build (no python/bin/python3): {archive}")


def _add_python(folder: Path, python: Path, say) -> None:
    """Put a python-build-standalone build on the key as one archive,
    python.tar.gz. A downloaded install_only .tar.gz is copied as it is; an
    unpacked `python` folder is packed first. The run script unpacks it on
    the Mac it runs on, so links survive and the key gets one file instead of
    some 1,700 small ones, which FAT and ExFAT keys write slowly. Extended
    attributes (such as the "downloaded from the internet" flag) are not
    copied."""
    src = Path(python)
    target = folder / PY_ARCHIVE
    partial = folder / (PY_ARCHIVE + ".partial")
    if src.is_file():
        _check_python_archive(src)
        say(f"Copying Python ({src.stat().st_size / 1e6:.0f} MB)")
        shutil.copyfile(src, partial)
    else:
        if not (src / "bin" / "python3").exists() or not (src / "lib").is_dir():
            raise ValueError(f"not a portable Python build (no bin/python3): {python}")
        say("Packing Python into one archive")
        with tarfile.open(partial, "w:gz") as z:
            z.add(src, arcname="python",
                  filter=lambda t: None if "__pycache__" in t.name.split("/") else t)
    os.replace(partial, target)
    old = folder / "python"
    if old.is_dir():
        say("Removing the unpacked Python an older kit left (this can take a minute)")
        shutil.rmtree(old)


def _ignore(_dir, names):
    return [n for n in names if n == "__pycache__" or n.endswith(".pyc")]


def make_kit(dest: Path, python: Path | None = None, say=None) -> Path:
    """Copy the kit into dest/mac-disk and return that folder. dest must
    exist (so a mistyped /Volumes path doesn't create a folder on the
    startup disk). An existing kit is updated; its reports are kept, and so is
    a Python bundled earlier unless `python` gives a new one. `say` gets a
    line of progress for each step."""
    say = say or (lambda _text: None)
    dest = Path(dest)
    if not dest.is_dir():
        raise FileNotFoundError(f"destination folder not found: {dest}")
    folder = dest / KIT_DIR
    pkg = folder / "macdisk"
    pkg.mkdir(parents=True, exist_ok=True)
    if python is not None:
        _add_python(folder, Path(python), say)
    say("Copying the macdisk code, docs and run script")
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
