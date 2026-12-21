"""Targeted cleanup of caches and generated content, run as your own user.

Unlike the report, this can delete, so it is deliberately narrow: a fixed list
of cache and build-output locations, measured live. Nothing is removed without
`--apply` and a per-item confirmation. Personal files are never candidates, and
every deletion is checked against an allowlist first.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .progress import Progress
from .report import fmt_bytes
from .walk import Walker

CARGO = "Cargo build output"
CACHES = "App caches"
XCODE = "Xcode generated"
TOOLS = "Tool caches"

# Folders whose cache is cleared with the owning tool's own command when it is installed.
TOOL_PATHS = {
    ".npm": ("npm", ["npm", "cache", "clean", "--force"]),
    "Library/Caches/Homebrew": ("brew", ["brew", "cleanup"]),
    "Library/Caches/pip": ("pip", ["pip", "cache", "purge"]),
}
SKIP_DIRS = {"target", "node_modules", ".git"}
_UNSET = object()
_SNAP_RE = re.compile(r"com\.apple\.TimeMachine\.(\d{4}-\d{2}-\d{2}-\d{6})\.local")


@dataclass
class Candidate:
    label: str
    group: str
    bytes: int
    path: Path | None = None
    command: list | None = None
    cwd: Path | None = None
    note: str = ""


def _label(path: Path, home: Path) -> str:
    try:
        return "~/" + path.relative_to(home).as_posix()
    except ValueError:
        return str(path)


def is_removable(path, home, github) -> bool:
    """True only for a real (non-symlink) folder in the cleanup allowlist."""
    path, home, github = Path(path), Path(home), Path(github)
    if ".." in path.parts or path.is_symlink() or not path.is_absolute():
        return False
    parent = path.parent.resolve()
    target = parent / path.name
    whole = [home / ".cache", home / ".npm", home / "Library/Developer/Xcode/DerivedData"]
    children_of = [home / "Library/Caches", home / "Library/Developer/Xcode/iOS DeviceSupport"]
    if any(target == w.parent.resolve() / w.name for w in whole):
        return True
    if any(parent == c.resolve() for c in children_of):
        return True
    gh = github.resolve()
    return (path.name == "target" and (parent / "Cargo.toml").is_file()
            and gh in parent.parents)


def remove_tree(path) -> None:
    shutil.rmtree(path)


def running_processes() -> list[str]:
    """Process paths and bundle identifiers of what is running now."""
    found: list[str] = []
    try:
        found += subprocess.run(["ps", "-axo", "comm="], capture_output=True, text=True,
                                timeout=10).stdout.splitlines()
        script = ('tell application "System Events" to get bundle identifier '
                  'of every application process')
        out = subprocess.run(["osascript", "-e", script], capture_output=True, text=True,
                             timeout=10).stdout
        found += [s.strip() for s in out.split(",")]
    except (OSError, subprocess.SubprocessError):
        pass
    return found


def _is_running(name: str, running) -> bool:
    n = name.lower()
    for proc in running:
        p = proc.lower().strip()
        if not p:
            continue
        if n == p or n.startswith(p + "."):
            return True
        parts = [c.removesuffix(".app") for c in p.split("/")]
        if n in parts:
            return True
    return False


def default_run(argv, cwd=None) -> int:
    return subprocess.run(argv, cwd=cwd).returncode


def _cargo_projects(github: Path):
    for dirpath, dirs, files in os.walk(github):
        if "Cargo.toml" in files and "target" in dirs:
            yield Path(dirpath)
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]


def find_candidates(home, github, run=default_run, running=None, have_tool=None, progress=None):
    home, github = Path(home), Path(github)
    running = running_processes() if running is None else running
    have_tool = have_tool or (lambda name: shutil.which(name) is not None)
    walker = Walker(on_progress=progress.tick if progress else None)
    found: list[Candidate] = []

    def add(path, group, command=None, cwd=None, note=""):
        path = Path(path)
        if path.is_symlink() or not path.is_dir():
            return
        if progress:
            progress.area(_label(path, home))
        size = walker.measure(path).bytes
        if size > 0:
            found.append(Candidate(_label(path, home), group, size, path, command, cwd, note))

    def tool_command(path):
        for rel, (tool, cmd) in TOOL_PATHS.items():
            if path == home / rel and have_tool(tool):
                return cmd
        return None

    caches = home / "Library/Caches"
    if caches.is_dir():
        for e in sorted(caches.iterdir()):
            if e.name.startswith("com.apple.") or e.is_symlink():
                continue
            cmd = tool_command(e)
            if cmd is None and _is_running(e.name, running):
                continue
            add(e, TOOLS if e == home / "Library/Caches/Homebrew" or cmd else CACHES, command=cmd)
    add(home / ".cache", CACHES)
    npm = home / ".npm"
    add(npm, TOOLS, command=tool_command(npm))

    xcode = home / "Library/Developer/Xcode"
    add(xcode / "DerivedData", XCODE)
    support = xcode / "iOS DeviceSupport"
    if support.is_dir():
        for e in sorted(support.iterdir()):
            add(e, XCODE)
    sims = home / "Library/Developer/CoreSimulator"
    if have_tool("xcrun"):
        add(sims, XCODE, command=["xcrun", "simctl", "delete", "unavailable"],
            note="size is the whole folder; the command frees only unavailable simulators")

    if github.is_dir():
        if progress:
            progress.area(_label(github, home) + " (looking for Cargo projects)")
        for proj in _cargo_projects(github):
            if run(["git", "check-ignore", "-q", "target"], cwd=proj) != 0:
                continue
            cmd = (["cargo", "clean", "--manifest-path", str(proj / "Cargo.toml")]
                   if have_tool("cargo") else None)
            add(proj / "target", CARGO, command=cmd)

    # a tool-managed folder is listed once, never also as a plain cache
    seen, unique = set(), []
    for c in sorted(found, key=lambda c: -c.bytes):
        if c.label not in seen:
            seen.add(c.label)
            unique.append(c)
    return unique


def list_local_snapshots() -> str:
    return subprocess.run(["tmutil", "listlocalsnapshots", "/"], capture_output=True,
                          text=True, timeout=30).stdout


def _print_snapshots(snapshots, out) -> None:
    """Read-only: local snapshots need root to delete, so only show the commands."""
    try:
        dates = sorted(_SNAP_RE.findall(snapshots()))
    except (OSError, subprocess.SubprocessError):
        return
    if not dates:
        return
    out.write(f"\n{len(dates)} local Time Machine snapshots (macOS removes these itself when it "
              "needs space).\nThis script never deletes them; to remove one, run it yourself:\n")
    for d in dates:
        out.write(f"  sudo tmutil deletelocalsnapshots {d}\n")


def _print_table(cands, out) -> None:
    out.write(f"{'Size':>10}  {'Group':<20} Location\n")
    for c in cands:
        how = f"  [{' '.join(c.command[:3])}]" if c.command else ""
        out.write(f"{fmt_bytes(c.bytes):>10}  {c.group:<20} {c.label}{how}\n")
        if c.note:
            out.write(f"{'':>10}  {'':<20}   note: {c.note}\n")
    out.write(f"{fmt_bytes(sum(c.bytes for c in cands)):>10}  total\n")


def _apply(cands, home, github, out, remove, run, ask, log) -> int:
    freed, accept_all = 0, False
    for c in cands:
        if not accept_all:
            answer = ask(f"Clear {c.label} ({fmt_bytes(c.bytes)})? [y/n/a=all/q=quit] ").strip().lower()
            if answer == "q":
                break
            if answer == "a":
                accept_all = True
            elif answer != "y":
                continue
        try:
            if c.command:
                if run(c.command, cwd=c.cwd) != 0:
                    raise RuntimeError(f"{c.command[0]} failed")
                action = "ran " + " ".join(c.command[:3])
            else:
                if not is_removable(c.path, home, github):
                    raise RuntimeError("outside the cleanup allowlist")
                remove(c.path)
                action = "removed"
        except Exception as e:  # keep going; report what failed
            out.write(f"  skipped {c.label}: {e}\n")
            continue
        freed += c.bytes
        out.write(f"  done: {c.label} ({fmt_bytes(c.bytes)})\n")
        if log:
            Path(log).parent.mkdir(parents=True, exist_ok=True)
            with open(log, "a") as f:
                f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}  {action}  {c.label}  {c.bytes} bytes\n")
    out.write(f"Cleared about {fmt_bytes(freed)}. Shared APFS blocks may free less than that.\n")
    return freed


def main(argv=None, out=None, remove=remove_tree, run=default_run, running=None,
         have_tool=None, ask=input, log=_UNSET, euid=None,
         snapshots=list_local_snapshots, progress_out=None) -> int:
    p = argparse.ArgumentParser(prog="macdisk.clean", description=__doc__.splitlines()[0])
    p.add_argument("--apply", action="store_true", help="choose items to clear (default: dry run)")
    p.add_argument("--home", default=None)
    p.add_argument("--github", default=None, help="where to look for Cargo projects (default ~/github)")
    p.add_argument("--log", default="reports/clean.log")
    p.add_argument("--quiet", action="store_true", help="no status output on stderr")
    args = p.parse_args(argv)
    out = out if out is not None else sys.stdout
    if (os.geteuid() if euid is None else euid) == 0:
        out.write("Run this as your own user, not with sudo: it only cleans your own folders.\n")
        return 1
    home = Path(args.home) if args.home else Path.home()
    github = Path(args.github) if args.github else home / "github"
    log = args.log if log is _UNSET else log

    prog = None if args.quiet else Progress(stream=progress_out)
    cands = find_candidates(home, github, run=run, running=running, have_tool=have_tool,
                            progress=prog)
    if prog:
        prog.finish("Measured")
    if not cands:
        out.write("Nothing to clean.\n")
        _print_snapshots(snapshots, out)
        return 0
    _print_table(cands, out)
    _print_snapshots(snapshots, out)
    if not args.apply:
        out.write("\nDry run: nothing was deleted. Re-run with --apply to choose what to clear.\n")
        return 0
    out.write("\nQuit apps whose caches you are clearing first.\n")
    _apply(cands, home, github, out, remove, run, ask, log)
    return 0


if __name__ == "__main__":
    sys.exit(main())
