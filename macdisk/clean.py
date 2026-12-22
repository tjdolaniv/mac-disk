"""Targeted cleanup of caches and generated content, run as your own user.

Unlike the report, this can delete, so it is deliberately narrow: a fixed list
of cache and build-output locations, measured live, in three tiers:

  1. safe anytime            regenerable; the app that owns the cache is not running
  2. safe when dev is idle   regenerable, but clearing it under a running build breaks it
  3. has implications        costs time or bandwidth to restore, or loses state

Nothing is removed without `--apply`. Tier 1 is confirmed once; tier 2 (`--dev`)
item by item, and skipped while a guarding tool runs; tier 3 (`--risky`) only by
typing a word. Personal files are never candidates (they are listed by size only),
and every deletion is checked against an allowlist first.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import time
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
TRASH = "Trash"
RUNTIME = "iOS simulator runtime"

TIER_INFO = {
    1: ("SAFE ANYTIME", "regenerable; apps that own these caches are not running"),
    2: ("SAFE WHEN DEV AND TEST ARE IDLE",
        "regenerable, but cost rebuild time and break builds that are running"),
    3: ("HAS IMPLICATIONS", "costs time or bandwidth to restore, or loses state"),
}

# Folders whose cache is cleared with the owning tool's own command when it is installed.
TOOL_PATHS = {
    ".npm": ("npm", ["npm", "cache", "clean", "--force"]),
    "Library/Caches/Homebrew": ("brew", ["brew", "cleanup"]),
    "Library/Caches/pip": ("pip", ["pip", "cache", "purge"]),
}
# Caches that also hold something else: only these subfolders may be removed, never the folder
# itself. Poetry keeps each project's real virtualenv in its cache folder by default.
CACHE_PARTS = {"pypoetry": ("cache", "artifacts")}
# Tier 2 is blocked while any of these executables is running (matched on the process's
# own name, so Xcode's bundled `git` does not count as Xcode).
XCODE_GUARDS = ("Xcode", "xcodebuild", "swift-build")
SWIFTPM_GUARDS = XCODE_GUARDS + ("swift-package",)
DEVICE_GUARDS = ("Xcode", "xcodebuild")
SIM_GUARDS = ("xcodebuild", "Simulator")
CARGO_GUARDS = ("cargo", "rustc")
CACHE_GUARDS = ("cargo", "rustc", "xcodebuild", "swift-build")
RECENT_SECONDS = 3600
SMALL_BYTES = 1_000_000     # tier 1 items below this are summarised in the listing
RUNTIME_DIR = "System/Library/AssetsV2/com_apple_MobileAsset_iOSSimulatorRuntime"
RUNTIME_HOW = "Xcode > Settings > Components, or: xcrun simctl runtime delete <id>"
SKIP_DIRS = {"target", "node_modules", ".git"}
_UNSET = object()
_SNAP_RE = re.compile(r"com\.apple\.TimeMachine\.(\d{4}-\d{2}-\d{2}-\d{6})\.local")


@dataclass
class Candidate:
    label: str
    group: str
    bytes: int
    tier: int = 1
    path: Path | None = None
    command: list | None = None
    cwd: Path | None = None
    note: str = ""
    consequence: str = ""
    blocked: str = ""      # why it can't be cleared right now
    manual: str = ""       # a command for the user to run; the script never does
    confirm: str = ""      # tier 3: the word to type
    empty: bool = False    # clear the contents, keep the folder


def _label(path: Path, home: Path) -> str:
    try:
        return "~/" + path.relative_to(home).as_posix()
    except ValueError:
        return str(path)


def is_removable(path, home, github) -> bool:
    """True only for a real (non-symlink) folder in the cleanup allowlist.

    The one exception is an entry directly inside ~/.Trash: removing a link there removes
    only the link."""
    path, home, github = Path(path), Path(home), Path(github)
    if ".." in path.parts or not path.is_absolute():
        return False
    parent = path.parent.resolve()
    trash = home / ".Trash"
    if not trash.is_symlink() and parent == trash.resolve() and path.name:
        return True
    if path.is_symlink():
        return False
    target = parent / path.name
    whole = [home / ".cache", home / ".npm", home / "Library/Developer/Xcode/DerivedData"]
    children_of = [home / "Library/Caches", home / "Library/Developer/Xcode/iOS DeviceSupport"]
    if any(target == w.parent.resolve() / w.name for w in whole):
        return True
    caches = (home / "Library/Caches").resolve()
    # Compared in lower case: macOS volumes usually ignore case.
    if parent == caches and path.name.lower() in CACHE_PARTS:
        return False
    if parent.parent == caches and path.name in CACHE_PARTS.get(parent.name.lower(), ()):
        return True
    if any(parent == c.resolve() for c in children_of):
        return True
    gh = github.resolve()
    return (path.name == "target" and (parent / "Cargo.toml").is_file()
            and gh in parent.parents)


def remove_tree(path) -> None:
    path = Path(path)
    if path.is_symlink() or not path.is_dir():
        path.unlink()
    else:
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


def blocked_by(guards, running) -> str:
    """The first guard whose executable is running, as a reason; "" if none."""
    names = {os.path.basename(p.strip()).lower() for p in running if p.strip()}
    for g in guards:
        if g.lower() in names:
            return f"{g} is running"
    return ""


def _recently_modified(path: Path, seconds: float = RECENT_SECONDS) -> bool:
    """True if the folder, its children or their sub-folders changed in the last `seconds`.

    Only folder timestamps are read (a build adds and removes files in them), so this stays
    cheap on a target/ with hundreds of thousands of files."""
    cutoff = time.time() - seconds

    def newer(p) -> bool:
        try:
            return os.lstat(p).st_mtime > cutoff
        except OSError:
            return False

    if newer(path):
        return True
    try:
        for child in os.scandir(path):
            if not child.is_dir(follow_symlinks=False):
                continue
            if newer(child.path):
                return True
            for sub in os.scandir(child.path):
                if sub.is_dir(follow_symlinks=False) and newer(sub.path):
                    return True
    except OSError:
        pass
    return False


def default_run(argv, cwd=None) -> int:
    return subprocess.run(argv, cwd=cwd).returncode


def _cargo_projects(github: Path, on_dir=None):
    count = 0
    for dirpath, dirs, files in os.walk(github):
        count += 1
        if on_dir:
            on_dir(count)
        if "Cargo.toml" in files and "target" in dirs:
            yield Path(dirpath)
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]


def find_candidates(home, github, run=default_run, running=None, have_tool=None, progress=None,
                    walker=None, root=Path("/"), get_running=running_processes):
    home, github, root = Path(home), Path(github), Path(root)
    if running is None:
        if progress:
            progress.area("checking running apps")
        running = get_running()
    have_tool = have_tool or (lambda name: shutil.which(name) is not None)
    walker = walker or Walker(on_progress=progress.tick if progress else None)
    found: list[Candidate] = []

    def measure(path, label):
        if progress:
            progress.area(label)
        return walker.measure(path)

    def add(path, group, tier, label=None, guards=(), blocked="", **fields):
        path = Path(path)
        if path.is_symlink() or not path.is_dir():
            return
        label = label or _label(path, home)
        size = measure(path, label).bytes
        if size > 0:
            found.append(Candidate(label, group, size, tier, path,
                                   blocked=blocked or blocked_by(guards, running), **fields))

    def tool_command(path):
        for rel, (tool, cmd) in TOOL_PATHS.items():
            if path == home / rel and have_tool(tool):
                return cmd
        return None

    # ---- tier 1: caches of apps that are not running, and package-manager caches
    caches = home / "Library/Caches"
    if caches.is_dir():
        for e in sorted(caches.iterdir()):
            if e.name.startswith("com.apple.") or e.is_symlink():
                continue
            if e.name == "org.swift.swiftpm":
                add(e, CACHES, 2, guards=SWIFTPM_GUARDS,
                    consequence="packages are downloaded again on the next resolve")
                continue
            if e.name.lower() in CACHE_PARTS:
                for part in CACHE_PARTS[e.name.lower()]:
                    add(e / part, CACHES, 1)
                continue
            cmd = tool_command(e)
            if cmd is None and _is_running(e.name, running):
                continue
            add(e, TOOLS if e == home / "Library/Caches/Homebrew" or cmd else CACHES, 1,
                command=cmd)
    npm = home / ".npm"
    add(npm, TOOLS, 1, command=tool_command(npm))

    # ---- tier 2: regenerable, but only while dev and test are idle
    add(home / ".cache", CACHES, 2, guards=CACHE_GUARDS,
        consequence="tools fetch again what they need; some packages and models are large")
    xcode = home / "Library/Developer/Xcode"
    add(xcode / "DerivedData", XCODE, 2, guards=XCODE_GUARDS,
        consequence="the next build recompiles from scratch")
    support = xcode / "iOS DeviceSupport"
    if support.is_dir():
        for e in sorted(support.iterdir()):
            add(e, XCODE, 2, guards=DEVICE_GUARDS,
                consequence="copied from the device again, a few minutes, when it next connects")
    sims = home / "Library/Developer/CoreSimulator"
    if have_tool("xcrun"):
        add(sims, XCODE, 2, command=["xcrun", "simctl", "delete", "unavailable"],
            guards=SIM_GUARDS, consequence="removes simulators whose runtime is gone",
            note="size is the whole folder; the command frees only unavailable simulators")

    if github.is_dir():
        label = _label(github, home) + " (looking for Cargo projects)"
        if progress:
            progress.area(label)

        def on_dir(n):
            if progress:
                progress.tick(walker.files_seen + n, walker.bytes_seen)

        for proj in _cargo_projects(github, on_dir):
            if run(["git", "check-ignore", "-q", "target"], cwd=proj) != 0:
                continue
            cmd = (["cargo", "clean", "--manifest-path", str(proj / "Cargo.toml")]
                   if have_tool("cargo") else None)
            target = proj / "target"
            blocked = blocked_by(CARGO_GUARDS, running)
            if not blocked and _recently_modified(target):
                blocked = "target/ changed in the last hour; a build may be running"
            add(target, CARGO, 2, command=cmd, blocked=blocked,
                consequence="the next cargo build recompiles everything")

    # ---- tier 3: has implications
    trash = home / ".Trash"
    if trash.is_dir() and not trash.is_symlink():
        m = measure(trash, "~/.Trash")
        if m.unreadable:
            found.append(Candidate("~/.Trash", TRASH, 0, 3, trash, confirm="trash", empty=True,
                                   blocked="can't read the Trash; give your terminal "
                                           "Full Disk Access"))
        elif m.files:
            found.append(Candidate("~/.Trash", TRASH, m.bytes, 3, trash, confirm="trash",
                                   empty=True,
                                   consequence="permanently deletes everything in the Trash"))
    if have_tool("xcrun"):
        add(sims / "Devices", XCODE, 3, command=["xcrun", "simctl", "erase", "all"],
            guards=SIM_GUARDS, confirm="erase",
            consequence="erases the data inside every simulator (test apps, settings); "
                        "the devices stay")
    add(root / RUNTIME_DIR, XCODE, 3, label=RUNTIME, manual=RUNTIME_HOW,
        consequence="downloaded again (several GB) when you next need that simulator")

    seen, unique = set(), []
    for c in sorted(found, key=lambda c: (c.tier, -c.bytes)):
        if c.label not in seen:
            seen.add(c.label)
            unique.append(c)
    return unique


def find_report_only(home, walker=None, progress=None, app_min_bytes=500_000_000, top=3):
    """Big personal and app-data folders, by size only. Never offered for deletion."""
    home = Path(home)
    walker = walker or Walker(on_progress=progress.tick if progress else None)
    out: list[Candidate] = []

    def add(path):
        if path.is_symlink() or not path.is_dir():
            return None
        label = _label(path, home)
        if progress:
            progress.area(label)
        m = walker.measure(path)
        if m.unreadable:
            return Candidate(label, "Personal data", m.bytes, 0, path,
                             note="can't read all of it; give your terminal Full Disk Access")
        return Candidate(label, "Personal data", m.bytes, 0, path) if m.bytes > 0 else None

    for rel in ("Downloads", "Library/Messages"):
        c = add(home / rel)
        if c:
            out.append(c)
    support = home / "Library/Application Support"
    apps = []
    if support.is_dir():
        for e in sorted(support.iterdir()):
            c = add(e)
            if c and c.bytes >= app_min_bytes:
                c.group = "App data"
                apps.append(c)
    out += sorted(apps, key=lambda c: -c.bytes)[:top]
    return out


def list_local_snapshots() -> str:
    return subprocess.run(["tmutil", "listlocalsnapshots", "/"], capture_output=True,
                          text=True, timeout=30).stdout


def _snapshot_dates(snapshots) -> list[str]:
    try:
        return sorted(_SNAP_RE.findall(snapshots()))
    except (OSError, subprocess.SubprocessError):
        return []


def _print_snapshots(dates, out) -> None:
    """Read-only: local snapshots need root to delete, so only show the commands."""
    out.write(f"\n{len(dates)} local Time Machine snapshots (macOS removes these itself when it "
              "needs space).\nThis script never deletes them; to remove one, run it yourself:\n")
    for d in dates:
        out.write(f"  sudo tmutil deletelocalsnapshots {d}\n")


def _cmd_text(cmd) -> str:
    """The command as shown to the user, without machine-specific manifest paths."""
    words, out, skip = list(cmd), [], False
    for w in words:
        if skip:
            skip = False
        elif w == "--manifest-path":
            skip = True
        else:
            out.append(w)
    return " ".join(out)


def _row(c, out) -> None:
    if c.command:
        how = f"  [{_cmd_text(c.command)}]"
    elif c.manual:
        how = f"  [run it yourself: {c.manual}]"
    elif c.empty:
        how = "  [empties it, keeps the folder]"
    else:
        how = ""
    out.write(f"{fmt_bytes(c.bytes):>10}  {c.group:<20} {c.label}{how}\n")
    pad = f"{'':>10}  {'':<20}   "
    if c.blocked:
        out.write(f"{pad}blocked: {c.blocked}\n")
    if c.consequence and c.tier > 1:
        out.write(f"{pad}cost: {c.consequence}\n")
    if c.note:
        out.write(f"{pad}note: {c.note}\n")


def _print_tiers(cands, dates, report, out) -> None:
    for tier in (1, 2, 3):
        items = [c for c in cands if c.tier == tier]
        if not items and not (tier == 3 and dates):
            continue
        name, why = TIER_INFO[tier]
        out.write(f"\n{name}  ({fmt_bytes(sum(c.bytes for c in items))}) — {why}\n")
        shown = [c for c in items if tier > 1 or c.bytes >= SMALL_BYTES]
        for c in shown:
            _row(c, out)
        small = [c for c in items if c not in shown]
        if small:
            out.write(f"{fmt_bytes(sum(c.bytes for c in small)):>10}  "
                      f"{len(small)} smaller items (cleared with the rest)\n")
        if tier == 3 and dates:
            _print_snapshots(dates, out)
    if report:
        out.write("\nREPORT ONLY — personal and app data, by size; never offered for deletion\n")
        for c in report:
            _row(c, out)


def _do(c, home, github, out, remove, run, log) -> int:
    """Clear one item. Returns the bytes cleared, or 0 if it was skipped."""
    try:
        if c.command:
            if run(c.command, cwd=c.cwd) != 0:
                raise RuntimeError(f"{c.command[0]} failed")
            action = "ran " + _cmd_text(c.command)
        else:
            targets = sorted(c.path.iterdir()) if c.empty else [c.path]
            if not all(is_removable(t, home, github) for t in targets):
                raise RuntimeError("outside the cleanup allowlist")
            for t in targets:
                remove(t)
            action = "emptied" if c.empty else "removed"
    except Exception as e:  # keep going; report what failed
        out.write(f"  skipped {c.label}: {e}\n")
        return 0
    out.write(f"  done: {c.label} ({fmt_bytes(c.bytes)})\n")
    if log:
        Path(log).parent.mkdir(parents=True, exist_ok=True)
        with open(log, "a") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}  {action}  {c.label}  {c.bytes} bytes\n")
    return c.bytes


def _apply(cands, tiers, home, github, out, remove, run, ask, log) -> int:
    freed = 0
    for tier in sorted(tiers):
        items = [c for c in cands if c.tier == tier and not c.manual]
        for c in items:
            if c.blocked:
                out.write(f"  skipped {c.label}: {c.blocked}\n")
        todo = [c for c in items if not c.blocked]
        if not todo:
            continue
        out.write(f"\n{TIER_INFO[tier][0]}\n")
        if tier == 1:
            total = fmt_bytes(sum(c.bytes for c in todo))
            if ask(f"Clear all {len(todo)} safe items ({total})? [y/n] ").strip().lower() == "y":
                for c in todo:
                    freed += _do(c, home, github, out, remove, run, log)
        elif tier == 2:
            accept_all = False
            for c in todo:
                if not accept_all:
                    answer = ask(f"Clear {c.label} ({fmt_bytes(c.bytes)})? Cost: {c.consequence}. "
                                 "[y/n/a=all/q=quit] ").strip().lower()
                    if answer == "q":
                        out.write("Stopped.\n")
                        return freed
                    if answer == "a":
                        accept_all = True
                    elif answer != "y":
                        continue
                freed += _do(c, home, github, out, remove, run, log)
        else:
            for c in todo:
                answer = ask(f"{c.label} ({fmt_bytes(c.bytes)}): {c.consequence}.\n"
                             f"  Type '{c.confirm}' to clear it, anything else skips: ")
                if answer.strip().lower() == c.confirm:
                    freed += _do(c, home, github, out, remove, run, log)
    out.write(f"Cleared about {fmt_bytes(freed)}. Shared APFS blocks may free less than that.\n")
    return freed


def main(argv=None, out=None, remove=remove_tree, run=default_run, running=None,
         have_tool=None, ask=input, log=_UNSET, euid=None,
         snapshots=list_local_snapshots, progress_out=None, root=None,
         get_running=running_processes) -> int:
    p = argparse.ArgumentParser(prog="macdisk.clean", description=__doc__.splitlines()[0])
    p.add_argument("--apply", action="store_true", help="choose items to clear (default: dry run)")
    p.add_argument("--dev", action="store_true",
                   help="with --apply, also offer tier 2 (safe while dev and test are idle)")
    p.add_argument("--risky", action="store_true",
                   help="with --apply, also offer tier 3 (typed confirmation each)")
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
    walker = Walker(on_progress=prog.tick if prog else None)
    cands = find_candidates(home, github, run=run, running=running, have_tool=have_tool,
                            progress=prog, walker=walker, root=root or Path("/"),
                            get_running=get_running)
    report = find_report_only(home, walker=walker, progress=prog)
    if prog:
        prog.area("listing local Time Machine snapshots")
    dates = _snapshot_dates(snapshots)
    if prog:
        prog.finish("Measured")
    if not cands:
        out.write("Nothing to clean.\n")
    _print_tiers(cands, dates, report, out)
    if not args.apply:
        if args.dev or args.risky:
            out.write("\n--dev and --risky only matter with --apply.\n")
        out.write("\nDry run: nothing was deleted. Re-run with --apply to clear the first group; "
                  "add --dev for the second, --risky for the third.\n")
        return 0
    if not cands:
        return 0
    tiers = {1} | ({2} if args.dev else set()) | ({3} if args.risky else set())
    out.write("\nQuit apps whose caches you are clearing first.\n")
    _apply(cands, tiers, home, github, out, remove, run, ask, log)
    return 0


if __name__ == "__main__":
    sys.exit(main())
